"""Reconcile matched V1 orders, timing shifts and cash totals without market downloads."""

import json
import unittest

from lane_z.tsla_cadence import TARDIS_CHECK
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v8_overlap import DAY
from lane_z.tsla_v11 import DELAYS, frozen, summary
from lane_z.tsla_v11_fills import REFERENCES
from lane_z.tsla_v11_v1 import PHASES, trace_summary
from lane_z.tsla_v12 import cash
from lane_z.tsla_v12_feeds import REFERENCE
from lane_z.tsla_v12_windows import CLOCK_SHA256, DAYS, bounds, windows


def read(group):
    return json.loads((REPORTS / f"tsla-v12-{group}.json").read_bytes())


def path(run):
    return {"trades": run["trades"], "counts": run["counts"], "failure": next(iter(run["failures"]), None)}


class ResultsTests(unittest.TestCase):
    def assert_run(self, run, speed):
        self.assertEqual({**summary([path(run)]), "trades": run["trades"]}, run)
        if run["scoreable"]:
            self.assertEqual(run["counts"]["entry_orders"] - run["counts"]["entry_misses"], len(run["trades"]))
        for t in run["trades"]:
            self.assertGreaterEqual(t["first_fill"] - t["decision"], speed * 1_000)
            self.assertGreaterEqual(t["exit_time"] - t["first_fill"], 5_000_000 + speed * 1_000)
            self.assertAlmostEqual(t["net_usd"], t["side"] * (t["exit_usd"] - t["entry_usd"])
                                   - (t["entry_usd"] + t["exit_usd"]) * .00014)

    def assert_pair(self, comparison, baseline):
        self.assertEqual(sum(comparison["outcomes"].values()), comparison["attempts"])
        self.assertEqual(comparison["attempts"], baseline["counts"]["entry_orders"])
        trades = {t["decision"]: t for t in baseline["trades"]}
        for row in comparison["fills_and_changes"]:
            before, after = row["snapshot_match"], row["finer_match"]
            if before[0]:
                trade = trades.pop(row["decision"])
                self.assertEqual(before, [trade["entry_lots"], trade["entry_price"]])
                self.assertEqual(trade["net_usd"], row["original_net_usd"])
                self.assertEqual(trade["first_fill"], row["match"])
            else:
                self.assertIsNone(row["original_net_usd"])
            if after is not None:
                self.assertLessEqual(row["finer_book_time"], row["match"])
                self.assertLessEqual(after[0], row["requested_lots"])
                if after[0]:
                    self.assertLessEqual(row["side"] * (after[1] - row["limit"]), 1e-8)
        self.assertFalse(trades)

    def test_overlap_baseline_and_all_receipt_rotations(self):
        r = read("overlap")
        old = frozen(REPORTS / "tsla-v11-v1-nov30.json", REFERENCES["nov30"])
        prior = old["by_day"][DAY]
        self.assertEqual(r["day"], DAY)
        self.assertEqual(r["inputs"], prior["inputs"])
        self.assertEqual(r["recording"], old["recording"])
        self.assertEqual(r["cash_usd"], cash(1))
        self.assertGreater(r["book_audit"]["finer"]["updates"], r["book_audit"]["snapshots"]["updates"])
        self.assertGreaterEqual(r["clock_counts"]["wide"], r["clock_counts"]["original"])
        self.assertEqual(tuple(map(int, r["paired_trace"])), PHASES)
        for speed in DELAYS:
            name = f"original_{speed}"
            self.assertEqual(r["runs"]["snapshots_" + name], prior["runs"][name])
            self.assertEqual(r["trace"]["snapshots_" + name], prior["trace"][name])
            for clock in ("original", "wide"):
                key = f"{clock}_{speed}"
                self.assert_pair(r["paired"][key], r["runs"]["snapshots_" + key])
                for book in ("snapshots", "finer"):
                    k = f"{book}_{key}"
                    self.assert_run(r["runs"][k], speed)
                    self.assertEqual(trace_summary([r["trace"][k]], cash(1)), r["timing"][k])

    def assert_totals(self, group, dates):
        days = group["by_day"]
        self.assertEqual(tuple(days), dates)
        self.assertEqual(group["cash_usd"], cash(len(dates)))
        for key, stats in group["summary"].items():
            ledgers = [d["runs"][key] for d in days.values()]
            for r in ledgers:
                self.assert_run(r, int(key.split("_")[-1]))
            self.assertEqual(summary([path(r) for r in ledgers]), stats)
        for key, stats in group["timing"].items():
            phases = [d["trace"][key] for d in days.values()]
            self.assertEqual(trace_summary(phases, group["cash_usd"]), stats)

    def test_all_extra_windows_clock_bounds_and_signals(self):
        report = read("windows")
        self.assertEqual(set(report["windows"]), {"pre", "post", "weekend"})
        for name, group in report["windows"].items():
            self.assert_totals(group, tuple(d for d in DAYS if name in windows(d)))
            for d, r in group["by_day"].items():
                self.assertEqual(r["inputs"]["aws"]["sha256"], CLOCK_SHA256[d, name])
                _, start, stop, flat = bounds(d, name)
                self.assertEqual(set(r["signals"]), {"median", *map(str, PHASES)})
                for q in r["signals"].values():
                    self.assertEqual(q["polls"], (stop - start) // 50_000)
                    self.assertLessEqual(q["signals"], q["usable"])
                    self.assertLessEqual(q["usable"], q["polls"])
                for run in r["runs"].values():
                    self.assertLessEqual(run["counts"]["entry_orders"], r["signals"]["median"]["signals"])
                    for trade in run["trades"]:
                        self.assertGreaterEqual(trade["decision"], start)
                        self.assertLess(trade["exit_time"], flat)

    def test_three_day_arms_and_unchanged_fine_baseline(self):
        r = read("feeds")
        old = frozen(REPORTS / "tsla-v11-v1-regular.json", REFERENCE)
        self.assertEqual(r["recording"], old["recording"])
        self.assertEqual(r["v11_reference_sha256"], REFERENCE)
        self.assert_totals(r, TARDIS_CHECK)
        self.assertEqual(len(r["summary"]), 8)
        for day, period in r["by_day"].items():
            for speed in DELAYS:
                key = f"finer_finer_{speed}"
                for section in ("runs", "trace"):
                    self.assertEqual(period[section][key], old["by_day"][day][section][f"original_{speed}"])
                for feed in ("snapshots", "finer"):
                    base = period["runs"][f"{feed}_snapshots_{speed}"]
                    if base["scoreable"]:
                        self.assert_pair(period["paired"][feed][f"fixed_{speed}"], base)
