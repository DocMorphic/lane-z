"""Reconcile the frozen experiments from their public aggregate and trade records."""

import hashlib
import json
import unittest

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_cadence import TARDIS_CHECK
from lane_z.tsla_v2 import bounds
from lane_z.tsla_v4 import EXEC, summary
from lane_z.tsla_v5_data import EARLY
from lane_z.tsla_v8 import aggregate
from lane_z.tsla_v9 import CONTROLS, MEDIAN, TRAINING, TRAINING_SHA256, frozen
from lane_z.tsla_v9_audit import CHECK, CHECK_SHA256, describe, probes
from lane_z.tsla_v9_model import COST_BPS, DELAYS, TIMERS
from test_tsla_events import candidates
from test_tsla_v2_reports import REPORTS, reconstruct
from test_tsla_v9_exit import simulator
from test_tsla_v9_model import state


def read(key):
    return json.loads((REPORTS / f"tsla-v9-{key}.json").read_bytes())


class PublicTests(unittest.TestCase):
    def test_training_fingerprints_and_later_tapes(self):
        raw = TRAINING.read_bytes()
        model = frozen(raw)
        with self.assertRaises(ValueError):
            frozen(raw + b" ")
        report = json.loads(raw)
        self.assertEqual(tuple(report["by_day"]), EARLY)
        for delay, models in model["models"].items():
            for timer, fit in models.items():
                counts = [rec["labels"][delay]["known_prices"][timer] for rec in report["by_day"].values()]
                self.assertEqual(fit["examples"], sum(counts))
        for group in ("check", "windows", "mu", "trace"):
            result = read(group)
            self.assertEqual(result["training_sha256"], TRAINING_SHA256)
            self.assertEqual(result["mode"], "paper_only_archive_replay")
            self.assertEqual(result["recordings"][MEDIAN], report["median_source"])
            self.assertEqual(tuple(result["by_day"]), TARDIS_CHECK[:2] if group == "windows" else TARDIS_CHECK)
            for day, obs in result["by_day"].items():
                self.assertGreater(day, max(model["days"]))
                tape = obs["binance_trades"]
                self.assertEqual(tape["day"]["prints"], tape["binance"]["matched"])
                self.assertIn("MUUSDT" if group == "mu" else "TSLAUSDT", tape["file"])

    def test_sequential_trades_and_predictions_match_published_totals(self):
        for group in ("check", "windows", "mu"):
            result = read(group)
            for win, total in result["summary"].items():
                for case, stats in total.items():
                    speed = 250 if "_250" in case else 500
                    lag = speed * 1000
                    days = []
                    for day, record in result["by_day"].items():
                        window = record["windows"][win]
                        row = window["runs"][case]
                        if "trades" not in row:
                            if row["scoreable"]:
                                self.assertAlmostEqual(row["net_usd"], row["gross_before_fees_usd"]
                                                       - row["fees_usd"] - row["slippage_reserve_usd"])
                            continue
                        rebuilt = reconstruct({**row["stats"], "trades": row["trades"]})
                        days.append(rebuilt)
                        _, start, stop, flat_by = bounds(day, win)
                        if case.startswith("v9_"):
                            orders = row["orders"]
                            self.assertEqual(len(orders), rebuilt.attempts)
                            self.assertLessEqual(len(orders), window["forecast"][str(speed)]["selected"]["v9"])
                            submitted = {o["decision"]: o["side"] for o in orders}
                            for o in orders:
                                self.assertTrue(start <= o["decision"] < stop)
                                self.assertGreater(o["forecast_5s_bps"], 0)
                                self.assertGreater(o["forecast_30s_bps"], COST_BPS)
                        available = start
                        for t in rebuilt.trades:
                            if case.startswith("v9_"):
                                self.assertEqual(submitted[t.decision], t.side)
                            self.assertTrue(available <= t.decision < stop)
                            self.assertTrue(lag <= t.entry_time - t.decision <= lag + 500_000)
                            self.assertGreaterEqual(t.exit_time - t.entry_time, 5_000_000 + lag)
                            self.assertEqual(t.exit_time // US_PER_HOUR, t.decision // US_PER_HOUR)
                            if flat_by:
                                self.assertLess(t.exit_time, flat_by)
                            turnover = 2 * t.entry_usd + t.side * t.gross_usd
                            self.assertAlmostEqual(t.fees_usd, turnover * EXEC.fee_bps / 10_000)
                            self.assertAlmostEqual(t.slippage_usd, turnover * EXEC.slippage_bps / 10_000)
                            available = t.exit_time + 500_000
                    if days:
                        rebuilt = summary(days)
                        self.assertEqual(stats.keys(), rebuilt.keys())
                        for key, value in stats.items():
                            if isinstance(value, float):
                                self.assertAlmostEqual(value, rebuilt[key], places=11)
                            else:
                                self.assertEqual(value, rebuilt[key])

    def test_trace_retains_v8_control_and_all_phase_denominators(self):
        v8 = json.loads((REPORTS / "tsla-v8-feeds.json").read_bytes())
        v9 = read("trace")
        daily = {day: x["windows"]["regular"] for day, x in v9["by_day"].items()}
        keys = {f"{date}_{name}_{ms}" for date in v9["recordings"] for name in (*CONTROLS, "v9") for ms in DELAYS}
        totals = v9["summary"]["regular"]
        self.assertEqual(set(totals), keys)
        self.assertEqual(aggregate(daily, totals), totals)
        for day, record in daily.items():
            prior = v8["by_day"][day]
            self.assertEqual(record["inputs"], prior["inputs"])
            for date in v9["recordings"]:
                before = prior["runs"][date + "_trace_fixed_500"]
                after = record["runs"][date + "_v1_500"]
                for old, new in zip(before, after, strict=True):
                    self.assertEqual(old["scoreable"], new["scoreable"])
                    if old["scoreable"]:
                        for key in ("attempts", "round_trips", "net_usd", "fees_usd", "net_at_1bp_slippage_usd"):
                            self.assertAlmostEqual(old[key], new[key], places=11)
        for name, row in totals.items():
            if row["scoreable"] < row["paths"]:
                self.assertNotIn("net_usd", row)

    def test_missed_price_is_not_counted_as_a_fill(self):
        tape = candidates([0])
        sim = simulator(tape, extra=[state(250_000, 251., 251.01)])
        row = describe(probes(sim, tape, np.array([True])))
        self.assertEqual(row["outside_at_send"], 0)
        self.assertEqual(row["outside_at_match"], 1)
        self.assertEqual(row["fills"], 0)
        self.assertEqual(row["hit_vwap_5s"]["known"], 0)
        self.assertEqual(row["miss_screen_5s"]["known"], 1)

    def test_independent_probe_counts_match_the_diagnostics(self):
        self.assertEqual(hashlib.sha256(CHECK.read_bytes()).hexdigest(), CHECK_SHA256)
        base = read("check")
        audit = read("audit")
        self.assertEqual(audit["v9_sha256"], CHECK_SHA256)
        for ms in map(str, DELAYS):
            for d, section in audit["by_day"].items():
                window = base["by_day"][d]["windows"]["regular"]
                labels = window["forecast"][ms]["diagnostics"]
                probes_day = section["probes"][ms]
                self.assertEqual(probes_day["events"], labels["eligible"])
                self.assertEqual(probes_day["fills"], labels["fills"])
                self.assertEqual(probes_day["events"], sum(probes_day[k] for k in ("fills", "no_size", "outside_at_match")))
                for t in map(str, TIMERS):
                    self.assertAlmostEqual(probes_day[f"hit_vwap_{t}s"]["mean_bps"], labels[t]["mean_actual_bps"])
                self.assertEqual([o["decision"] for o in section["submitted"][ms]],
                                 [o["decision"] for o in window["runs"]["v9_" + ms]["orders"]])


if __name__ == "__main__":
    unittest.main()
