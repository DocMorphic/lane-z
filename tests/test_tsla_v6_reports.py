"""Reconcile paper ledgers, costs, predictions and source provenance without market data."""

import hashlib
import json
import unittest
from collections import defaultdict

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_execution import execution_summary
from lane_z.tsla_v2 import TSLA_MODEL_SHA256
from lane_z.tsla_v4 import summary
from lane_z.tsla_v6 import CASES, EARLY, SETTINGS, TARDIS_CHECK, TRAINING, frozen
from lane_z.tsla_v6_clock import _hours, _key
from test_tsla_v2_reports import REPORTS, reconstruct


def read(key):
    return json.loads((REPORTS / f"tsla-{key}.json").read_bytes())


class ArchivedV6Tests(unittest.TestCase):
    def test_training_is_locked_and_labels_reconcile(self):
        raw = TRAINING.read_bytes()
        model = frozen(raw)
        with self.assertRaises(ValueError):
            frozen(raw + b" ")
        check = read("v6-check")
        self.assertEqual(check["training_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(check["v1_sha256"], TSLA_MODEL_SHA256)
        self.assertLess(max(model["train_dates"]), min(check["by_day"]))
        train = json.loads(raw)
        cov = [v["coverage"] for v in train["by_day"].values()]
        self.assertEqual(model["net_labels"], sum(d["closed"] for d in cov))
        self.assertEqual(model["arrival_labels"], sum(d["examples"] - d["unknown_arrivals"] for d in cov))
        self.assertAlmostEqual(model["base_fill"], 1 - sum(d["misses"] for d in cov) / model["arrival_labels"])

    def test_same_price_tapes_and_independent_clock_evidence(self):
        earlier = read("v5-early")["by_day"]
        later = {**read("v5-tsla")["by_day"], **read("v5-tsla-check")["by_day"]}
        for group, dates, source in (("training", EARLY, earlier), ("check", TARDIS_CHECK, later)):
            report = read("v6-" + group)
            self.assertEqual(report["settings"], SETTINGS)
            self.assertEqual(tuple(report["by_day"]), dates)
            for day, obs in report["by_day"].items():
                for key in ("sha256", "clock_sha256"):
                    self.assertEqual(obs[key], source[day][key])
                if day == "2026-12-01":
                    for key in ("additional_execution_sha256", "block_evidence_sha256"):
                        self.assertEqual(obs[key], read("v5-tsla-check")[key])
                aws = obs["aws"]
                self.assertEqual(aws["day"], day)
                self.assertEqual([s["key"] for s in aws["sources"]], [_key(day, h) for h in _hours(day)])
                self.assertTrue(all(0 < s["column_bytes"] < s["object_bytes"] for s in aws["sources"]))
                self.assertLessEqual(obs["combined_gaps_over_500ms"], obs["old_gaps_over_500ms"])
                c = obs["coverage"]
                self.assertEqual(c["examples"], c["misses"] + c["unknown_arrivals"] +
                                 c["unresolved_fills"] + c["closed"])

    def test_sequential_trades_respect_risk_and_execution_clocks(self):
        check = read("v6-check")
        totals = defaultdict(list)
        for day in check["by_day"].values():
            self.assertEqual(set(day["runs"]), {"v1", "v6", "v6_gap"})
            for name, cases in day["runs"].items():
                self.assertEqual(cases.keys(), CASES.keys())
                for case, row in cases.items():
                    result = reconstruct({**row["stats"], "trades": row["trades"]})
                    self.assertEqual(execution_summary([result]), row["stats"])
                    totals[name, case].append(result)
                    delay = CASES[case][0] * 1000
                    available = 0
                    for t in result.trades:
                        self.assertGreaterEqual(t.decision, available)
                        self.assertTrue(0 <= t.entry_time - t.decision - delay <= 500_000)
                        self.assertGreaterEqual(t.exit_time - t.entry_time, 5_000_000 + delay)
                        self.assertEqual(t.entry_time // US_PER_HOUR, t.exit_time // US_PER_HOUR)
                        self.assertAlmostEqual(t.net_usd, t.gross_usd - .00014 * (2 * t.entry_usd + t.side * t.gross_usd))
                        available = t.exit_time + delay
        for (name, case), rows in totals.items():
            self.assertEqual(check["summary"][name][case], summary(rows))

    def test_reproduces_the_v5_reference_and_reconciles_forecast_bins(self):
        prior = {**read("v5-tsla")["by_day"], **read("v5-tsla-check")["by_day"]}
        report = read("v6-check")
        for day, obs in report["by_day"].items():
            for case, row in obs["runs"]["v1"].items():
                before = prior[day]["runs"]["v1"][case]
                self.assertEqual(row["stats"], before["stats"])
                self.assertEqual(row["trades"], [
                    {k: v for k, v in t.items() if k != "entry_wait_ms"} for t in before["trades"]
                ])
        for name, result in report["forecast_errors"].items():
            bins = result["by_conditional_net_ascending"]
            self.assertEqual(len(bins), 10 if name == "probes" else int(bool(result["examples"])))
            for key, count in (("decisions", "examples"), ("known", "known"), ("closed", "closed")):
                self.assertEqual(sum(r[key] for r in bins), result[count])
            self.assertAlmostEqual(sum(r["known"] * r["mean_probability"] for r in bins),
                                   result["predicted_fills"])
            self.assertAlmostEqual(sum(r["known"] * r["fill_rate"] for r in bins), result["observed_fills"])

    def test_every_submitted_primary_forecast_and_its_error(self):
        check = read("v6-check")
        for rule in ("v1", "v6", "v6_gap"):
            fills, values, closed = [], [], []
            for obs in check["by_day"].values():
                run = obs["runs"][rule]["block"]
                trades = {t["decision"]: t for t in run["trades"]}
                self.assertEqual(run["stats"]["attempts"], len(run["orders"]))
                self.assertAlmostEqual(sum(o["expected_net_usd"] for o in run["orders"]), run["predicted_net_usd"])
                for order in run["orders"]:
                    p, net = order["fill_probability"], order["conditional_net_usd"]
                    self.assertTrue(0 <= p <= 1)
                    self.assertAlmostEqual(order["expected_net_usd"], p * net)
                    if rule != "v1":
                        self.assertGreater(order["expected_net_usd"], 0)
                    if order["filled"] is None:
                        continue
                    fills.append((p - order["filled"])**2)
                    if order["filled"]:
                        if order["decision"] not in trades:
                            self.assertFalse(run["stats"]["scoreable"])
                            continue
                        pnl = trades[order["decision"]]["net_usd"]
                        closed.append((net - pnl)**2)
                    else:
                        self.assertNotIn(order["decision"], trades)
                        pnl = 0
                    values.append((p * net - pnl)**2)
            errors = check["forecast_errors"][rule]
            for key, vals in (("fill_brier", fills), ("closed_net_rmse_usd", closed),
                              ("expected_net_rmse_usd", values)):
                if not vals:
                    self.assertIsNone(errors[key])
                else:
                    self.assertAlmostEqual(errors[key], np.mean(vals) if key == "fill_brier" else np.sqrt(np.mean(vals)))


if __name__ == "__main__":
    unittest.main()
