"""Reconcile the archived opening comparisons without access to raw data."""

import json
import unittest
from collections import defaultdict

from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_execution import execution_summary
from lane_z.tsla_open import EXEC, GROUPS, SEEDS
from lane_z.tsla_robustness import summarize_period
from test_tsla_v2_reports import REPORTS, reconstruct, report as prior_report


def published(group):
    return json.loads((REPORTS / f"tsla-open-{group}.json").read_text())


class OpeningReportsTests(unittest.TestCase):
    def test_control_reproduces_original_openings_before_quote_correction(self):
        for group in ("development", "recheck", "half-day", "tardis"):
            old = prior_report(group)["by_day"]
            new = published(group)["by_day"]
            for day, daily in new.items():
                with self.subTest(group=group, day=day):
                    self.assertLessEqual(daily["sha256"].items(), old[day]["sha256"].items())
                    original = old[day]["scenarios"]["open"]["rules"]["v2_bybit"]
                    rules = daily["rules"]["v2_bybit"]
                    control = rules["runs"]["depth_only" if group == "tardis" else "500ms"]
                    self.assertEqual(reconstruct(original), reconstruct(control))
                    if group == "tardis":
                        self.assertEqual(len(rules["depth_only_bbo_audit"]), len(original["trades"]))

    def test_touch_replay_keeps_inputs_and_signal_coverage(self):
        for group in ("tardis", "nvda"):
            original = prior_report(group)
            report = json.loads((REPORTS / f"tsla-touch-{group}.json").read_text())
            self.assertEqual(report["execution_book"], "depth_plus_best_quotes")
            self.assertEqual(report["model_sha256"], original["model_sha256"])
            self.assertEqual(report["by_day"].keys(), original["by_day"].keys())
            aggregate = defaultdict(list)
            for day, daily in report["by_day"].items():
                prior = original["by_day"][day]
                self.assertEqual(daily["sha256"], prior["sha256"])
                for window, section in daily["scenarios"].items():
                    self.assertEqual(section["coverage"], prior["scenarios"][window]["coverage"])
                    for rule, row in section["rules"].items():
                        replay = reconstruct(row)
                        self.assertEqual(execution_summary([replay]), {k: v for k, v in row.items() if k != "trades"})
                        aggregate[window, rule].append(replay)
                if group == "tardis":
                    new = daily["scenarios"]["open"]["rules"]
                    runs = published(group)["by_day"][day]["rules"]["v2_bybit"]["runs"]
                    for suffix, key in (("", "500ms"), ("_slower", "750ms"),
                                        ("_expiry", "expiry"), ("_priority", "priority")):
                        self.assertEqual(reconstruct(new["v2_bybit" + suffix]), reconstruct(runs[key]))
            for (window, rule), days in aggregate.items():
                self.assertEqual(report["summary"][window][rule], summarize_period(days, EXEC))

    def test_same_signal_comparison_reproduces_earlier_orders(self):
        comparison = json.loads((REPORTS / "tsla-overlap.json").read_text())
        day = comparison["day"]
        control = prior_report("development")["by_day"][day]
        opening = published("development")["by_day"][day]["rules"]
        independent = prior_report("tardis")["by_day"][day]
        self.assertEqual(comparison["sha256"]["cryptohft"], control["sha256"])
        self.assertLessEqual(comparison["sha256"]["tardis"].items(), independent["sha256"].items())
        for window, rules in comparison["windows"].items():
            for rule, record in rules.items():
                with self.subTest(window=window, rule=rule):
                    original = record["cryptohft"]
                    prior = (opening[rule]["runs"]["500ms"] if rule == "v3"
                             else control["scenarios"][window]["rules"][rule])
                    self.assertEqual(reconstruct(original), reconstruct(prior))
                    other = record["tardis"]
                    self.assertEqual(execution_summary([reconstruct(other)]),
                                     {k: v for k, v in other.items() if k != "trades"})
                    for trade, check in zip(original["trades"], record["original_bbo_audit"], strict=True):
                        self.assertEqual(trade["decision"], check["decision"])
                        self.assertLessEqual(check["venue"], trade["entry_time"])
                        self.assertEqual(check["within_limit"],
                                         trade["side"] * (check["touch"] - trade["entry_limit"]) <= 0)

    def test_scenarios_reconcile_individually_without_pooling_seeds(self):
        for group, (source, days) in GROUPS.items():
            report = published(group)
            self.assertEqual(report["mode"], "paper_only_archive_replay")
            self.assertEqual(report["source"], source)
            self.assertEqual(tuple(report["by_day"]), days)
            aggregate = defaultdict(list)
            for day, daily in report["by_day"].items():
                _, start, stop, _ = window_bounds(day, "open")
                for rule, item in daily["rules"].items():
                    if rule.startswith("v3"):
                        self.assertLessEqual(item["signals"], 2)
                    for scenario, row in item["runs"].items():
                        with self.subTest(group=group, day=day, rule=rule, scenario=scenario):
                            replay = reconstruct(row)
                            aggregate[rule, scenario].append(replay)
                            self.assertEqual(execution_summary([replay]), {k: v for k, v in row.items() if k != "trades"})
                            delay = 750_000 if scenario == "750ms" else 500_000
                            available = start
                            for t in row["trades"]:
                                self.assertTrue(available <= t["decision"] < t["exit_time"] < stop)
                                self.assertEqual(t["entry_time"], t["decision"] + delay)
                                avg_entry = t["entry_usd"] / t["size"]
                                self.assertLessEqual(t["side"] * (avg_entry - t["entry_limit"]), 1e-8)
                                if rule.startswith("v3"):
                                    self.assertGreaterEqual(t["decision"], start + 65_000_000)
                                    retry = t["exit_time"] - t["entry_time"] - delay - 5_000_000
                                    self.assertTrue(0 <= retry <= 10_000_000 and retry % (2 * delay) == 0)
                                turnover = 2 * t["entry_usd"] + t["side"] * t["gross_usd"]
                                self.assertAlmostEqual(t["net_usd"], t["gross_usd"] - 0.00014 * turnover)
                                available = t["exit_time"] + delay
            for (name, scenario), results in aggregate.items():
                expected = summarize_period(results, EXEC)
                expected.pop("early_closes", None)
                self.assertEqual(report["summary"][name][scenario], expected)
            for summary in report["delay_sensitivity"].values():
                self.assertEqual([x["seed"] for x in summary["paths"]], list(SEEDS))
                self.assertEqual(summary["scoreable"], all(x["scoreable"] for x in summary["paths"]))
                for path in summary["paths"]:
                    self.assertEqual(path["scoreable"], path["net_usd"] is not None)


if __name__ == "__main__":
    unittest.main()
