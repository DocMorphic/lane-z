"""Reconcile V11 published ledgers, signal gates, cash and every timing phase offline."""

import json
import unittest

from lane_z.data import US_PER_HOUR
from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v11 import CASES, DELAYS, GROUPS, passed, summary, trace_summary
from lane_z.tsla_v11_signal import Shock, entries


def read(group):
    return json.loads((REPORTS / f"tsla-v11-{group}.json").read_bytes())


class ArchivedV11Tests(unittest.TestCase):
    def test_population_costs_and_positions(self):
        for group, dates in GROUPS.items():
            report = read(group)
            self.assertEqual(report["mode"], "paper_only_archive_replay")
            self.assertEqual(report["group"], group)
            self.assertEqual(tuple(report["by_day"]), dates)
            self.assertEqual(report["paper_balance_usd"], 200)
            self.assertEqual(report["calendar_days"], 3 if group == "regular" else 7)
            self.assertAlmostEqual(report["cash_usd"], 200 * (1.04 ** (report["calendar_days"] / 365) - 1))
            for day, period in report["by_day"].items():
                orders = entries([Shock(**r) for r in period["shocks"]])
                for name, signals in orders.items():
                    self.assertEqual(len(signals), period["signals"][name])
                _, start, stop, _ = window_bounds(day, "regular")
                for key, path in period["runs"].items():
                    name, delay = key.rsplit("_", 1)
                    source, hold, _ = CASES[name]
                    free = start
                    counts = path["counts"]
                    for t in path["trades"]:
                        decision = t["decision"]
                        self.assertGreaterEqual(decision, free)
                        self.assertGreaterEqual(t["first_fill"], decision + int(delay) * 1_000)
                        self.assertGreaterEqual(t["exit_time"], t["first_fill"] + hold * 1_000_000 + int(delay) * 1_000)
                        self.assertLess(t["exit_time"], stop)
                        self.assertEqual(decision // US_PER_HOUR, t["exit_time"] // US_PER_HOUR)
                        free = t["exit_time"] + 500_000
                        if source != "v1":
                            self.assertIn((decision, t["side"]), orders[source])
                        else:
                            self.assertEqual(group, "regular")
                        volume = t["entry_lots"] * .001
                        self.assertGreater(volume, 0)
                        a, b = t["entry_usd"], t["exit_usd"]
                        self.assertLessEqual(a, 100.02 + 1e-8)
                        self.assertAlmostEqual(a, t["entry_price"] * volume)
                        self.assertAlmostEqual(b, t["exit_price"] * volume)
                        self.assertAlmostEqual(t["gross_usd"], (b - a) * t["side"])
                        self.assertAlmostEqual(t["fees_usd"], (a + b) * .9 / 10_000)
                        self.assertAlmostEqual(t["slippage_usd"], (a + b) * .5 / 10_000)
                        self.assertAlmostEqual(t["net_usd"], t["gross_usd"] - t["fees_usd"] - t["slippage_usd"])
                    if path["scoreable"]:
                        self.assertEqual(counts["entry_orders"] - counts["entry_misses"], path["round_trips"])
                        self.assertEqual(counts["entry_partial"] + counts["entry_filled"], path["round_trips"])
                        self.assertAlmostEqual(path["net_usd"], sum(t["net_usd"] for t in path["trades"]))
                    else:
                        self.assertNotIn("net_usd", path)

    def test_portfolio_aggregates_and_benchmarks(self):
        for group in GROUPS:
            report = read(group)
            keys = {f"{name}_{delay}" for name in CASES for delay in DELAYS
                    if group == "regular" or name != "v1_long"}
            self.assertEqual(keys, set(report["summary"]))
            for key, stats in report["summary"].items():
                paths = []
                for record in report["by_day"].values():
                    path = record["runs"][key]
                    paths.append({"failure": next(iter(path["failures"]), None),
                                  "counts": path["counts"], "trades": path["trades"]})
                self.assertEqual(summary(paths), stats)
            for delay in map(str, DELAYS):
                phases = [p["trace"][delay] for p in report["by_day"].values()]
                timing = trace_summary(phases, report["cash_usd"])
                self.assertEqual(timing, report["timing"][delay])
                if group.startswith("may"):
                    expected = passed(report["summary"]["v11_" + delay], report["summary"]["extra_" + delay],
                                      timing, report["cash_usd"])
                    self.assertEqual(report["weekly_checks"][delay], expected)

    def test_only_verified_missing_blocks_added(self):
        for group in GROUPS:
            for period in read(group)["by_day"].values():
                previous, prior = None, set()
                for audit in period["clock_checks"]:
                    if previous is not None:
                        self.assertEqual(previous, audit["before_sha256"])
                    previous = audit["after_sha256"]
                    additions = 0
                    for segment in audit["brackets"]:
                        last = segment["start_us"]
                        for h, t in segment["added"]:
                            self.assertLess(last, t)
                            self.assertLess(t, segment["end_us"])
                            self.assertNotIn(t, prior)
                            self.assertTrue(any(r["first_height"] <= h <= r["last_height"] for r in audit["shards"]))
                            prior.add(t)
                            last = t
                            additions += 1
                    self.assertEqual(additions, audit["added_blocks"])


if __name__ == "__main__":
    unittest.main()
