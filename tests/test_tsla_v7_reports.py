"""Reconcile the timing comparison from public ledgers without downloading market data."""

from collections import defaultdict
import json
import unittest

from lane_z.data import US_PER_HOUR
from lane_z.replay import ENTRY_LIMIT_BPS
from lane_z.tsla_cadence import TARDIS_CHECK
from lane_z.tsla_execution import execution_summary
from lane_z.tsla_v2 import TSLA_MODEL_SHA256
from lane_z.tsla_v4 import summary
from lane_z.tsla_v5_data import EARLY
from lane_z.tsla_v7_matched import DELAYS, describe, fill
from lane_z.tsla_v7_windows import WINDOWS
from test_tsla_v2_reports import REPORTS, reconstruct


def read(key):
    return json.loads((REPORTS / f"tsla-{key}.json").read_bytes())


class ArchivedSweepTests(unittest.TestCase):
    def check_summary(self, recomputed, recorded):
        # The in-memory midpoint is a NumPy scalar. Rebuilding the same sum
        # from JSON floats can differ in the last decimal place.
        self.assertEqual(recomputed.keys(), recorded.keys())
        for key, value in recomputed.items():
            if isinstance(value, dict):
                self.check_summary(value, recorded[key])
            elif key == "midpoint_move_usd":
                self.assertAlmostEqual(value, recorded[key], delta=1e-12)
            else:
                self.assertEqual(value, recorded[key])

    def test_exact_v6_orders_and_prices_at_existing_delays(self):
        prior = read("v6-check")
        main = read("v7-check")
        self.assertEqual(main["v1_sha256"], TSLA_MODEL_SHA256)
        self.assertEqual(tuple(main["by_day"]), TARDIS_CHECK)
        self.assertEqual(main["baseline_execution"], prior["settings"]["execution"])
        for day, obs in main["by_day"].items():
            old = prior["by_day"][day]
            for k, v in obs["inputs"].items():
                self.assertEqual(v, old[k])
            for rule, delay, compare in (("v1", "500", "block"), ("v1", "750", "slow"),
                                         ("v1_lag", "500", "lag")):
                before = old["runs"]["v1"][compare]
                after = obs["runs"][rule][delay]
                for key in ("stats", "trades"):
                    self.assertEqual(after[key], before[key])
            orders = old["runs"]["v1"]["block"]["orders"]
            self.assertEqual([(o["decision"], o["side"], o["filled"]) for o in orders],
                             [(o["decision"], o["side"], fill(o, 500)) for o in obs["fixed_orders"]])

    def test_counterfactual_fill_comparison_keeps_misses_and_missing_books_separate(self):
        for group in ("check", "windows"):
            report = read("v7-" + group)
            fixed = [o for d in report["by_day"].values() for o in d["fixed_orders"]]
            self.assertEqual(report["fixed_entries"], describe(fixed))
            self.assertEqual(len(fixed), report["summary"]["v1"]["500"]["attempts"])
            for row in fixed:
                self.assertEqual(set(row["delays"]), set(map(str, DELAYS)))
                last = 0
                for ms in DELAYS:
                    c = row["delays"][str(ms)]
                    if c["outcome"] in ("unknown", "ineligible"):
                        self.assertNotIn("filled_lots", c)
                        continue
                    self.assertTrue(0 <= c["wait_ms"] <= report["max_block_wait_ms"])
                    self.assertGreaterEqual(ms + c["wait_ms"], last)
                    last = ms + c["wait_ms"]
                    self.assertEqual(fill(row, ms), c["filled_lots"] > 0)
                    if c["outcome"] == "outside_limit":
                        self.assertGreater(c["touch_move_bps"], ENTRY_LIMIT_BPS - 1e-8)
                    elif fill(row, ms):
                        self.assertLessEqual(c["touch_move_bps"], ENTRY_LIMIT_BPS + 1e-8)

    def test_all_ledgers_cover_both_legs_and_rebuild_totals(self):
        for group in ("check", "early", "windows"):
            report = read("v7-" + group)
            self.assertEqual(report["mode"], "paper_only_archive_replay")
            self.assertEqual(tuple(report["transport_ms"]), DELAYS)
            totals = defaultdict(list)
            for day in report["by_day"].values():
                for rule, runs in day["runs"].items():
                    expected = {"500", "750", "lag"} if rule in ("pressure", "stable") else set(map(str, DELAYS))
                    self.assertEqual(set(runs), expected)
                    for case, row in runs.items():
                        lag = (500 if case == "lag" else int(case)) * 1000
                        result = reconstruct({**row["stats"], "trades": row["trades"]})
                        self.check_summary(execution_summary([result]), row["stats"])
                        totals[rule, case].append(result)
                        ready = 0
                        for t in result.trades:
                            self.assertGreaterEqual(t.decision, ready)
                            self.assertTrue(0 <= t.entry_time - t.decision - lag <= 500_000)
                            hold = t.exit_time - t.entry_time - lag
                            self.assertTrue(any(0 <= hold - s * 1_000_000 <= 10_500_000 for s in (5, 30)))
                            self.assertEqual(t.entry_time // US_PER_HOUR, t.exit_time // US_PER_HOUR)
                            turnover = 2 * t.entry_usd + t.side * t.gross_usd
                            self.assertAlmostEqual(t.net_usd, t.gross_usd - .00014 * turnover)
                            ready = t.exit_time + lag
            for (name, case), rows in totals.items():
                period = summary(rows)
                self.check_summary(period, report["summary"][name][case])
                self.assertEqual("net_usd" in period, period["scoreable"])

    def test_pressure_history_and_november_coverage_are_separate(self):
        early, windows = read("v7-early"), read("v7-windows")
        self.assertIsNone(early["v1_sha256"])
        self.assertEqual(set(early["summary"]), {"pressure"})
        self.assertEqual(tuple(early["by_day"]), EARLY)
        self.assertEqual(tuple(windows["by_day"]), tuple(WINDOWS))
        for day in windows["by_day"].values():
            inputs = day["inputs"]
            self.assertEqual(inputs["execution_book"], "bbo_only")
            self.assertGreater(inputs["unique_trade_prints"], 0)
            self.assertEqual(len(inputs["quote_sha256"]), 5)
            self.assertGreaterEqual(inputs["utc_us"]["flat_by"] - inputs["utc_us"]["stop"], 42_500_000)
        for r in (early, windows, read("v7-check")):
            for day in r["by_day"].values():
                moves = day["subsequent_binance_move"]
                self.assertEqual(moves["signals"], day["signals"]["0"]["pressure"])
                self.assertEqual(moves["signals"], sum(moves[k] for k in (
                    "same_direction", "opposite", "unchanged", "unknown")))


if __name__ == "__main__":
    unittest.main()
