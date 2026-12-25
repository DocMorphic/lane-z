"""Reconcile the public paper ledgers without network or local market tapes."""

import hashlib
import json
import unittest
from collections import Counter

from lane_z.data import US_PER_HOUR
from lane_z.tsla_cadence import TARDIS_CHECK
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v8 import aggregate
from lane_z.tsla_v10 import CASES, DELAYS, total
from lane_z.tsla_v10_days import DAYS
from lane_z.tsla_v10_gaps import FIRST
from lane_z.tsla_v10_selection import REGULAR_SHA256
from lane_z.tsla_v10_trace_clock import DAY, TRACE_SHA256


def read(name, digest=None):
    raw = (REPORTS / f"tsla-v10-{name}.json").read_bytes()
    if digest and hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"{name} changed")
    return json.loads(raw)


class ReportTests(unittest.TestCase):
    def reconcile(self, summary, days, variants):
        keys = {f"{v}_{delay}_{k}" for v in variants for delay in DELAYS for k in CASES}
        self.assertEqual(keys, set(summary))
        for key in keys:
            periods = [day["runs"][key] for day in days]
            stats = summary[key]
            self.assertEqual(stats["scoreable"], all(p["scoreable"] for p in periods))
            self.assertEqual(stats["counts"], dict(sum((Counter(p["counts"]) for p in periods), Counter())))
            self.assertEqual(stats["round_trips"], sum(p["round_trips"] for p in periods))
            if stats["scoreable"]:
                self.assertAlmostEqual(stats["net_usd"], sum(p["net_usd"] for p in periods))
                self.assertAlmostEqual(stats["net_usd"], stats["gross_usd"] - stats["fees_usd"] - stats["slippage_usd"])
            else:
                self.assertNotIn("net_usd", stats)
            if not key.endswith("_base"):
                continue
            original = []
            for p in periods:
                self.assertLessEqual(len(p["failures"]), 1)
                original.append({"counts": p["counts"], "trades": p["trades"],
                                 "failure": next(iter(p["failures"]), None)})
                self.assertEqual(p, {**total(original[-1:]), "trades": p["trades"]})
                free = 0
                for t in p["trades"]:
                    self.assertGreaterEqual(t["decision"], free)
                    self.assertLess(t["decision"], t["first_fill"])
                    self.assertLess(t["first_fill"], t["exit_time"])
                    self.assertEqual(t["decision"] // US_PER_HOUR, t["exit_time"] // US_PER_HOUR)
                    free = t["exit_time"] + 500_000
                    self.assertTrue(0 < t["entry_usd"] <= 100)
                    self.assertTrue(0 <= t["passive_exit_lots"] <= t["entry_lots"])
                    self.assertAlmostEqual(t["entry_usd"], t["entry_price"] * .001 * t["entry_lots"])
                    a, b, c = t["entry_usd"], t["maker_exit_usd"], t["taker_exit_usd"]
                    self.assertAlmostEqual(t["gross_usd"], t["side"] * (b + c - a))
                    self.assertAlmostEqual(t["fees_usd"], (.3 * (a + b) + .9 * c) / 10_000)
                    self.assertAlmostEqual(t["slippage_usd"], (a + b + c) * .5 / 10_000)
                    self.assertAlmostEqual(t["net_usd"], t["gross_usd"] - t["fees_usd"] - t["slippage_usd"])
            self.assertEqual(stats, total(original))

    def test_base_results_and_flat_windows(self):
        for group, digest in (("regular", REGULAR_SHA256), ("days", FIRST), ("windows", None)):
            report = read(group, digest)
            self.assertEqual(report["mode"], "paper_only_archive_replay")
            self.assertEqual(tuple(report["by_day"]), DAYS if group == "days" else TARDIS_CHECK)
            for name, summary in report["summary"].items():
                periods = [day[name] for day in report["by_day"].values()]
                self.reconcile(summary, periods, ["hl"] if group == "days" else ["hl", "v10"])

    def test_trace_counts_incomplete_replications(self):
        report = read("trace")
        days = {d: r["regular"] for d, r in report["by_day"].items()}
        summary = report["summary"]["regular"]
        self.assertEqual(summary, aggregate(days, summary))
        for stats in summary.values():
            if stats["scoreable"] != stats["paths"]:
                self.assertNotIn("net_usd", stats)

    def test_verified_october_timing_replay_keeps_other_dates_fixed(self):
        old = read("trace", TRACE_SHA256)
        updated = read("trace-clock")
        self.assertEqual(updated["trace_sha256"], TRACE_SHA256)
        self.assertEqual(updated["regular_sha256"], REGULAR_SHA256)
        self.assertTrue(updated["original_verified"])
        self.assertEqual(updated["day"], DAY)
        self.assertEqual(updated["median_delays_unchanged"], not updated["median_changes"])
        ticks = updated["clock"]
        self.assertEqual(len(ticks["gaps"]), 2)
        self.assertEqual(ticks["added_blocks"], sum(len(g["added"]) for g in ticks["gaps"]))
        for interval in ticks["gaps"]:
            last = interval["start_us"]
            for height, time in interval["added"]:
                self.assertLess(last, time)
                self.assertLess(time, interval["end_us"])
                self.assertTrue(any(s["first_height"] <= height <= s["last_height"] for s in ticks["shards"]))
                last = time
        periods = {day: w["regular"] for day, w in old["by_day"].items()}
        self.assertEqual(set(updated["runs"]), set(periods[DAY]["runs"]))
        periods[DAY] = {"runs": updated["runs"]}
        self.assertEqual(updated["summary"], aggregate(periods, updated["runs"]))

    def test_june_repair_uses_real_heights(self):
        prior = read("days", FIRST)
        report = read("gaps")
        self.assertEqual(tuple(report["by_day"]), DAYS)
        self.assertEqual(report["original_sha256"], FIRST)
        for day, period in report["by_day"].items():
            self.assertTrue(period["original_verified"])
            self.assertEqual(period["heights"]["clock_sha256"], prior["by_day"][day]["regular"]["inputs"]["aws"]["sha256"])
            ticks = {}
            for step in period["steps"]:
                for interval in step["brackets"]:
                    h0, t0 = interval["before"]
                    h1, t1 = interval["after"]
                    stamps = interval["added_us"]
                    self.assertEqual(len(stamps), h1 - h0 - 1)
                    self.assertEqual([t0, *stamps, t1], sorted(set([t0, *stamps, t1])))
                    for h, t in enumerate(stamps, start=h0 + 1):
                        self.assertTrue(any(s["first_height"] <= h <= s["last_height"] for s in period["shards"]))
                        self.assertNotIn(h, ticks)
                        ticks[h] = t
            self.assertEqual(len(ticks), period["added_blocks"])
        self.reconcile(report["summary"], report["by_day"].values(), ["hl"])


if __name__ == "__main__":
    unittest.main()
