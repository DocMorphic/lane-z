"""Reconcile both sides of V4 against archived V1 controls without raw feeds."""

import hashlib
import json
import unittest
from collections import defaultdict
from unittest.mock import patch

import numpy as np

from lane_z.data import QUOTE_DTYPE
from lane_z.tsla_cryptohft import BN_SYMBOL, HL_SYMBOLS
from lane_z.tsla_depth_data import DepthState
from lane_z.tsla_events import Signals
from lane_z.tsla_execution import execution_summary
from lane_z.tsla_v2 import bounds
from lane_z.tsla_v4 import GROUPS, coverage, session_dates, study, summary
from test_tsla_v2_reports import REPORTS, reconstruct, report as original


def published(group):
    return json.loads((REPORTS / f"tsla-v4-{group}.json").read_text())


class ReportTests(unittest.TestCase):
    def test_strict_receipt_control_and_period_reconciliation(self):
        for group, days in GROUPS.items():
            previous = (json.loads((REPORTS / "tsla-touch-tardis.json").read_text())
                        if group == "tardis" else original(group))
            current = published(group)
            self.assertEqual(tuple(current["by_day"]), days)
            totals = defaultdict(list)
            for day, daily in current["by_day"].items():
                prior = previous["by_day"][day]
                self.assertLessEqual(daily["sha256"].items(), prior["sha256"].items())
                for key in ("v1", "v1_lag", "v1_priority", "v1_expiry", "v1_slow"):
                    window = "regular_lag" if key == "v1_lag" else "regular"
                    rule = {"v1_lag": "v1", "v1_slow": "v1_slower"}.get(key, key)
                    self.assertEqual(reconstruct(prior["scenarios"][window]["rules"][rule]),
                                     reconstruct(daily["runs"][key]))
                for key, row in daily["runs"].items():
                    with self.subTest(day=day, key=key):
                        result = reconstruct(row)
                        totals[key].append(result)
                        self.assertEqual(execution_summary([result]), {
                            k: v for k, v in row.items() if k not in ("trades", "predictions", "queue")})
                        if key.startswith("passive"):
                            self.check_passive(key, row)
            self.assertEqual(current["summary"], {k: summary(v) for k, v in totals.items()})

    def check_passive(self, key, row):
        delay = 750_000 if key.endswith("_slow") else 500_000
        audit = row["queue"]
        self.assertEqual(row["missed_entries"], audit["post_only_rejects"] + audit["expired"])
        self.assertEqual(audit["through_only"], key == "passive_through")
        available = 0
        for t, order in zip(row["trades"], audit["fills"], strict=True):
            self.assertGreaterEqual(t["decision"], available)
            self.assertEqual(order["arrival"], t["decision"] + delay)
            self.assertEqual(order["cancel_at"], t["decision"] + 3 * delay)
            self.assertTrue(order["arrival"] < t["entry_time"] == order["first_fill"]
                            <= order["last_fill"] < order["cancel_at"])
            self.assertGreaterEqual(t["exit_time"], t["entry_time"] + 5_000_000 + delay)
            self.assertAlmostEqual(t["size"] * 1000, order["at_price_lots"] + order["through_lots"])
            if audit["through_only"] or order["queue_ahead"] is None:
                self.assertEqual(order["at_price_lots"], 0)
            entry = t["entry_usd"]
            exit_usd = entry + t["side"] * t["gross_usd"]
            self.assertAlmostEqual(t["fees_usd"], 0.00003 * entry + 0.00009 * exit_usd)
            self.assertAlmostEqual(t["slippage_usd"], 0.00005 * (entry + exit_usd))
            available = t["exit_time"] + delay

    def test_forecasts_match_frozen_training_and_actual_submissions(self):
        digest = hashlib.sha256((REPORTS / "tsla-v4-development.json").read_bytes()).hexdigest()
        dev = published("development")
        gate = dev["gate"]
        ref = dev["summary"]["v1"]
        self.assertEqual(gate["attempts"], ref["attempts"])
        self.assertEqual(gate["fills"], ref["round_trips"])
        self.assertAlmostEqual(gate["minimum_expected_usd"], ref["net_usd"] / ref["attempts"])
        for group in ("recheck", "diagnostic", "half-day"):
            report = published(group)
            self.assertEqual(report["training_sha256"], digest)
            self.assertEqual(report["forecast_errors"]["closed"], report["summary"]["v1"]["round_trips"])
            for day, daily in report["by_day"].items():
                self.assertGreater(day, gate["train_dates"][-1])
                row = daily["runs"]["v4"]
                self.assertEqual(len(row["predictions"]), row["attempts"])
                self.assertEqual([p["decision"] for p in row["predictions"] if p["filled"]],
                                 [t["decision"] for t in row["trades"]])
                for pred in row["predictions"]:
                    expected = pred["fill_probability"] * pred["conditional_net_usd"]
                    self.assertAlmostEqual(pred["expected_net_usd"], expected)
                    self.assertGreater(expected, gate["minimum_expected_usd"])

    def test_week_requires_distinct_and_later_full_session_inputs(self):
        day = "2026-12-28"
        for dates in ([], [day, day], ["2026-12-24"], ["2026-12-26"], [day, "2027-01-04"]):
            with self.assertRaises(ValueError):
                session_dates("later", dates)
        _, start, stop, _ = bounds(day, "regular")
        t = np.arange(start, stop, 500_000)
        quotes = np.empty(len(t), dtype=QUOTE_DTYPE)
        quotes["venue"] = quotes["receive"] = t
        quotes["bid"], quotes["ask"], quotes["bid_size"], quotes["ask_size"] = 400, 400.01, 1, 1
        rows = {symbol: quotes for symbol in (*HL_SYMBOLS, BN_SYMBOL)}
        with self.assertRaisesRegex(ValueError, "insufficient"):
            coverage(day, {**rows, "TSLA": quotes[::10]})
        with self.assertRaisesRegex(ValueError, "insufficient"):
            coverage(day, {**rows, "AAPL": quotes[::10]})
        signals = Signals(np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int8), np.empty(0),
                          np.empty(0, dtype=bool), 0, 0)
        states = [DepthState(time, time, ((400, 1000),), ((400.01, 1000),)) for time in (start, stop)]
        train = (REPORTS / "tsla-v4-development.json").read_bytes()
        with patch("lane_z.tsla_v4.load_day", return_value=(rows, states, [], {}, {0: signals, 125: signals})):
            report = study(None, "later", train, days=[day])
        self.assertEqual(report["summary"]["v4"]["round_trips"], 0)
        self.assertAlmostEqual(report["excess_over_cash_7d_usd"]["v4"], -100 * (1.04 ** (7 / 365) - 1))


if __name__ == "__main__":
    unittest.main()
