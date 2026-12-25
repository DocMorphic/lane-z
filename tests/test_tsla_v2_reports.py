"""Audit the published ledgers without downloading any licensed raw tapes."""

import hashlib
import json
import unittest
from pathlib import Path

from lane_z.data import US_PER_HOUR
from lane_z.replay import ReplayResult, Trade
from lane_z.tsla_execution import EXECUTION, execution_summary
from lane_z.tsla_robustness import summarize_period
from lane_z.tsla_v2 import V1_COMMIT, bounds


RESULTS = Path(__file__).resolve().parents[1] / "results"
REPORTS = RESULTS / "follow-up"
GROUPS = ("development", "recheck", "diagnostic", "premarket", "half-day", "tardis", "nvda")


def report(group):
    return json.loads((REPORTS / f"tsla-v2-{group}.json").read_text())


def reconstruct(row):
    trades = [Trade(**{k: t[k] for k in Trade.__dataclass_fields__}) for t in row["trades"]]
    return ReplayResult(trades, row["attempts"], row["missed_entries"], row["partial_entries"],
                        row["delayed_exits"], row["unresolved_positions"], row["funding_crossings"],
                        row["unknown_entry_attempts"])


class PublishedResultsTests(unittest.TestCase):
    def test_control_reproduces_the_original_frozen_trades(self):
        for group in ("development", "recheck", "diagnostic", "tardis"):
            old = json.loads((REPORTS / f"tsla-cadence-{group}.json").read_text())
            new = report(group)
            self.assertEqual(new["baseline_commit"], V1_COMMIT)
            self.assertEqual(new["by_day"].keys(), old["by_day"].keys())
            for day, earlier in old["by_day"].items():
                current = new["by_day"][day]
                self.assertLessEqual(earlier["sha256"].items(), current["sha256"].items())
                for key, scenario, label in (
                    ("regular", "regular", "v1"), ("open", "open", "v1"),
                    ("feed_lag", "regular_lag", "v1"), ("open_feed_lag", "open_lag", "v1"),
                    ("slower_orders", "regular", "v1_slower"), ("open_slower_orders", "open", "v1_slower"),
                ):
                    if key in earlier["scenarios"]:
                        with self.subTest(group=group, day=day, scenario=key):
                            self.assertEqual(earlier["scenarios"][key]["50ms"],
                                             current["scenarios"][scenario]["rules"][label])

    def test_costs_timers_and_scoreability_reconcile_to_ledgers(self):
        for group in GROUPS:
            result = report(group)
            self.assertEqual(result["mode"], "paper_only_archive_replay")
            model = "binance.json" if group == "nvda" else "tsla-execution-500ms.json"
            self.assertEqual(hashlib.sha256((RESULTS / model).read_bytes()).hexdigest(), result["model_sha256"])
            totals = {}
            for day, item in result["by_day"].items():
                for scenario, data in item["scenarios"].items():
                    _, start, stop, flat_by = bounds(day, scenario.removesuffix("_lag"))
                    for rule, daily in data["rules"].items():
                        with self.subTest(group=group, day=day, scenario=scenario, rule=rule):
                            self.check_trades(rule, daily["trades"], start, stop, flat_by)
                            reconstructed = reconstruct(daily)
                            self.assertEqual(execution_summary([reconstructed]),
                                             {k: v for k, v in daily.items() if k != "trades"})
                            section = scenario if rule.startswith(("v1", "v2")) else "development_only"
                            totals.setdefault(section, {}).setdefault(rule, []).append(reconstructed)
            recomputed = {name: {rule: summarize_period(days, EXECUTION) for rule, days in variants.items()}
                          for name, variants in totals.items()}
            self.assertEqual(result["summary"], recomputed)

    def check_trades(self, rule, trades, start, stop, flat_by):
        delay = 750_000 if rule.endswith("_slower") else 500_000
        checks = range(5, 31, 5) if "adaptive" in rule else (5, 30)
        available = start
        for trade in trades:
            decision, entry, exit_time = trade["decision"], trade["entry_time"], trade["exit_time"]
            self.assertTrue(available <= decision < stop)
            self.assertEqual(entry - decision, delay)
            self.assertEqual(decision // US_PER_HOUR, exit_time // US_PER_HOUR)
            if flat_by is not None:
                self.assertLess(exit_time, flat_by)
            if rule.endswith("_expiry"):
                self.assertLessEqual(trade["book_age_at_entry_ms"], 250)
            retries = [exit_time - entry - delay - check * 1_000_000 for check in checks]
            self.assertTrue(any(0 <= r <= 10_000_000 and r % (2 * delay) == 0 for r in retries))
            turnover = 2 * trade["entry_usd"] + trade["side"] * trade["gross_usd"]
            self.assertAlmostEqual(trade["fees_usd"], turnover * 0.00009)
            self.assertAlmostEqual(trade["slippage_usd"], turnover * 0.00005)
            self.assertAlmostEqual(trade["net_usd"], trade["gross_usd"] - turnover * 0.00014)
            available = exit_time + delay


if __name__ == "__main__":
    unittest.main()
