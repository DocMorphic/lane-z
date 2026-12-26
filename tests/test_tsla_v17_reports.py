"""Reconcile signal timing, comparison paths and historical TSLA costs without raw tapes."""

import json
import unittest
from collections import Counter

import numpy as np

from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_v11 import frozen
from lane_z.tsla_v15 import read_ledger
from lane_z.tsla_v16 import summarize, totals
from lane_z.tsla_v16_replay import coverage
from lane_z.tsla_v16_review import pair_fills
from lane_z.tsla_v17 import (DAYS, DIGEST, GROUPS, MODEL, PAIRED, PRIMARY, REPORTS, STRESSES, TARDIS_CHECK,
                            assess, grouped)
from lane_z.tsla_v17_signal import audit, warnings


class WarningReports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = MODEL.parent / "replay"
        cls.report = json.loads((cls.folder / "summary.json").read_bytes())
        cls.daily = cls.report["daily"]
        cls.fitted = frozen(MODEL, DIGEST)

    def test_calendar_and_failures(self):
        r = self.report
        self.assertEqual(r["mode"], "paper_only_archive_replay")
        self.assertEqual((r["model_sha256"], r["v16_sha256"]), (DIGEST, PRIMARY))
        self.assertEqual(tuple(self.daily), DAYS)
        self.assertLess(max(self.fitted["days"]), min(DAYS))
        self.assertEqual(self.fitted["model"]["known_seconds"],
                         sum(day["seconds"] - day["unknown"] for day in self.fitted["days"].values()))
        self.assertEqual(r["assessment"], assess(self.daily, r["groups"]))
        for name, days in GROUPS.items():
            group = r["groups"][name]
            self.assertEqual(group, grouped(self.daily, days))
            shared = sum(all(not self.daily[d]["intervals"][case][i]["failure"] for case in PAIRED)
                         for d in days for i in range(7))
            for path in group["paired_intervals_only"].values():
                self.assertEqual(path["intervals"], shared)
                self.assertTrue(path["scoreable"])
            for result in group["summary"].values():
                if result["failures"]:
                    self.assertNotIn("net_usd", result)
                    self.assertNotIn("both_share", result)

    def test_ledger_and_control_comparisons(self):
        earlier = REPORTS / "tsla-v16"
        original = frozen(earlier / "summary.json", PRIMARY)
        self.assertEqual(original["assumptions"], self.report["assumptions"])
        for d, row in self.daily.items():
            _, start, stop, _ = window_bounds(d, "regular")
            ledger = read_ledger(self.folder / f"{d}.json.gz", row["ledger_sha256"])
            ticks, scores, y = (np.array(ledger[k]) for k in ("seconds_us", "probabilities", "labels"))
            self.assertTrue(np.all(np.diff(ticks) > 0) and start <= ticks[0] < ticks[-1] < stop)
            self.assertTrue(np.all(ticks % 1_000_000 == 0))
            self.assertEqual(scores.shape, (len(ticks), 2))
            self.assertEqual(y.shape, scores.shape)
            self.assertTrue(np.all((scores >= 0) & (scores <= 1)))
            self.assertTrue(np.all(np.isin(y, (-1, 0, 1))) and np.all(y.sum(axis=1) <= 1))
            self.assertTrue(np.array_equal(y[:, 0] == -1, y[:, 1] == -1))
            alerts = warnings(ticks, scores, self.fitted["model"]["threshold"])
            self.assertEqual(row["signal"], audit(ticks, alerts, y))
            self.assertEqual(set(row["summary"]), set(PAIRED) | (set(STRESSES) if d in TARDIS_CHECK else set()))
            if d in TARDIS_CHECK:
                digest = original["daily"][d]["ledger_sha256"]
                self.assertEqual(ledger["runs"]["v16_500"], read_ledger(earlier / f"{d}.json.gz", digest))
            for name, intervals in row["intervals"].items():
                result = row["summary"][name]
                self.assertEqual(result, totals(intervals))
                if name in PAIRED:
                    paths = ledger["runs"][name]
                    self.assertEqual([summarize(p) for p in paths], intervals)
                    self.check_profit(paths, result)
                if result["scoreable"]:
                    self.assertEqual(sum(p["stop"] - p["start"] for p in intervals), stop - start)
                    c = result["counts"]
                    self.assertLessEqual(c.get("widen_bid", 0) + c.get("widen_ask", 0), len(alerts))

    def check_profit(self, paths, result):
        paired = Counter()
        for p in paths:
            if p["failure"]:
                self.assertFalse(result["scoreable"])
                continue
            for k, v in coverage(p["orders"], p["start"], p["stop"]).items():
                self.assertEqual(p[k], v)
            self.assertLessEqual(p["peak_lots"], 300)
            paired.update(pair_fills(p["fills"], self.report["assumptions"]))
        if result["scoreable"]:
            for key in ("gross_usd", "net_usd"):
                self.assertAlmostEqual(result[key], paired["resting_" + key] + paired["forced_" + key])
            self.assertAlmostEqual(result["net_double_usd"], result["net_usd"] - .00005 * result["turnover_usd"])

    def test_inventory_diagnostic(self):
        from lane_z.tsla_v17_inventory import ORIGINAL, SHA256, grouped as inventory_groups

        self.assertEqual(frozen(ORIGINAL / "summary.json", SHA256), self.report)
        folder = MODEL.parent / "inventory"
        diagnostic = json.loads((folder / "summary.json").read_bytes())
        self.assertTrue(diagnostic["exploratory"])
        self.assertEqual(diagnostic["replay_sha256"], SHA256)
        daily = diagnostic["daily"]
        self.assertEqual(tuple(daily), DAYS)
        for day, row in daily.items():
            paths = read_ledger(folder / f"{day}.json.gz", row["ledger_sha256"])
            self.assertEqual(row["summary"], totals([summarize(path) for path in paths]))
            self.check_profit(paths, row["summary"])
            reference = self.daily[day]["intervals"]["warning_500"]
            for prior, count, new in zip(reference, row["reducing"], paths, strict=True):
                c = prior["counts"]
                self.assertTrue(0 <= count <= c.get("widen_ask", 0) + c.get("widen_bid", 0))
                if not count:
                    self.assertEqual(summarize(new), prior)
            row["paths"] = paths
        for key, days in GROUPS.items():
            group = diagnostic["groups"][key]
            self.assertEqual(inventory_groups(self.report, daily, days), group)
            for record in group["paired_intervals_only"].values():
                paired = record["paired"]
                self.assertAlmostEqual(record["totals"]["net_usd"], paired["resting_net_usd"] +
                                       paired["forced_net_usd"])
