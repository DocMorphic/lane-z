"""Reconcile V18 archived action choices, overlapping forecasts and independent cash flows."""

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
from lane_z.tsla_v18 import (DAYS, DIGEST, GROUPS, LATE, MODEL, ORIGINAL, PAIRED, PINS, STRESSES,
                            TARDIS_CHECK, TRAIN, V17_SHA256, assess, grouped, shadow_stats)
from lane_z.tsla_v18_value import select


class ValueReports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = MODEL.parent / "replay"
        cls.report = json.loads((cls.folder / "summary.json").read_bytes())
        cls.daily = cls.report["daily"]
        cls.previous = frozen(ORIGINAL / "summary.json", V17_SHA256)
        cls.fitted = frozen(MODEL, DIGEST)

    def test_calendar_and_totals(self):
        r = self.report
        self.assertEqual(r["mode"], "paper_only_archive_replay")
        self.assertEqual((r["model_sha256"], r["v17_sha256"]), (DIGEST, V17_SHA256))
        self.assertEqual(r["inputs"], PINS)
        self.assertEqual(r["assumptions"], self.previous["assumptions"])
        self.assertEqual(tuple(self.daily), DAYS)
        self.assertEqual(tuple(self.fitted["days"]), TRAIN)
        self.assertLess(max(TRAIN), min(DAYS))
        self.assertEqual(len(set(DAYS)), 16)
        n = 0
        for day in self.fitted["days"].values():
            self.assertEqual(day["checks"], day["complete"] + day["omitted"])
            self.assertLessEqual(day["different"], day["complete"])
            n += day["complete"]
        self.assertEqual(n, self.fitted["model"]["pairs"])
        for group, dates in GROUPS.items():
            stored = r["groups"][group]
            self.assertEqual(stored, grouped(self.daily, dates))
            shared = sum(all(not self.daily[d]["intervals"][k][i]["failure"] for k in PAIRED)
                         for d in dates for i in range(7))
            for result in stored["paired_intervals_only"].values():
                self.assertEqual(result["intervals"], shared)
                self.assertTrue(result["scoreable"])
            for result in stored["summary"].values():
                if result["failures"]:
                    self.assertNotIn("net_usd", result)
                    self.assertNotIn("both_share", result)
        self.assertEqual(r["assessment"], assess(self.daily, r["groups"], r["shadow"]))

    def test_decisions_costs_and_controls(self):
        all_shadow = []
        for day, row in self.daily.items():
            _, start, stop, _ = window_bounds(day, "regular")
            ledger = read_ledger(self.folder / f"{day}.json.gz", row["ledger_sha256"])
            runs = ledger["runs"]
            if day not in LATE:
                prior = read_ledger(ORIGINAL / f"{day}.json.gz", self.previous["daily"][day]["ledger_sha256"])
                runs.update(v16_500=prior["runs"]["v16_500"], v17_500=prior["runs"]["warning_500"])
            self.assertEqual(set(runs), set(PAIRED))
            keys = set(PAIRED) | (set(STRESSES) if day in TARDIS_CHECK else set())
            self.assertEqual(set(row["summary"]), keys)
            for name in keys:
                parts = row["intervals"][name]
                self.assertEqual(row["summary"][name], totals(parts))
                self.assertEqual((parts[0]["start"], parts[-1]["stop"]), (start, stop))
                self.assertEqual(len(parts), 7)
                if name in PAIRED:
                    self.assertEqual([summarize(path) for path in runs[name]], parts)
                    for path, part in zip(runs[name], parts, strict=True):
                        if not part["failure"]:
                            self.check_interval(path, part)
            counts = Counter()
            for part in row["intervals"]["value_500"]:
                counts.update(part["counts"])
            cursor, choices = start-1, Counter()
            for t, inventory, *prices, side in ledger["decisions"]:
                self.assertTrue(cursor < t < stop and t % 1_000_000 == 0)
                self.assertLess(abs(inventory), 200)
                cursor = t
                selected = select(np.array(prices).reshape(2, 2))
                self.assertEqual(selected, (side,) if side else ())
                choices[side] += 1
            self.assertEqual(sum(choices.values()), counts["eligible_checks"])
            self.assertEqual((choices[1], choices[-1]), (counts["widen_bid"], counts["widen_ask"]))
            if day in TARDIS_CHECK:
                stats = shadow_stats(ledger["shadow"])
                self.assertTrue(stats.items() <= row["shadow"].items())
                all_shadow.extend(ledger["shadow"])
            else:
                self.assertNotIn("shadow", ledger)
        self.assertEqual(self.report["shadow"], shadow_stats(all_shadow))

    def check_interval(self, path, part):
        for key, value in coverage(path["orders"], path["start"], path["stop"]).items():
            self.assertEqual(path[key], value)
        self.assertLessEqual(path["peak_lots"], 300)
        pairs = pair_fills(path["fills"], self.report["assumptions"])
        net = part["gross_usd"] - .00008 * part["maker_usd"] - .00014 * part["taker_usd"]
        self.assertAlmostEqual(net, pairs["resting_net_usd"] + pairs["forced_net_usd"])
        self.assertAlmostEqual(totals([part])["net_usd"], net)

    def test_selection_diagnostic_uses_the_chosen_side_only(self):
        # The best realized choice could differ from the forecast. Never select by outcome.
        rows = [[1, -2, 1, 0, 1, 2, 1, 0, 40], [2, 0, 1, 0, 2, 0, 60, 0, 1],
                [3, 0, 0, 0, 0, 0, 70, 0, 80]]
        result = shadow_stats(rows)
        self.assertEqual(result["selected"], 2)
        self.assertEqual(result["actual_delta_usd"], 0)
        self.assertEqual(result["predicted_delta_usd"], 2.5)
        self.assertEqual((result["better"], result["worse"]), (1, 1))

    def test_wide_sensitivity_and_second_archive(self):
        from lane_z.tsla_v18_wide import PRIMARY, paired

        folder = MODEL.parent / "wide"
        report = json.loads((folder / "summary.json").read_bytes())
        self.assertTrue(report["exploratory"])
        self.assertEqual(report["replay_sha256"], PRIMARY)
        self.assertEqual(frozen(self.folder / "summary.json", PRIMARY), self.report)
        daily = report["daily"]
        self.assertEqual(tuple(daily), TARDIS_CHECK)
        expected = {"wide_500", "alternate_500", *STRESSES}
        for day, row in daily.items():
            runs = read_ledger(folder / f"{day}.json.gz", row["ledger_sha256"])
            self.assertEqual(set(runs), expected - {"wide_500"})
            self.assertEqual(row["intervals"]["wide_500"], self.daily[day]["intervals"]["wide_500"])
            for name, paths in runs.items():
                intervals = [summarize(path) for path in paths]
                self.assertEqual(intervals, row["intervals"][name])
                self.assertEqual(totals(intervals), row["summary"][name])
                for path, part in zip(paths, intervals, strict=True):
                    c = path["counts"]
                    self.assertEqual(c.get("eligible_checks"), c.get("widen_ask"))
                    self.assertEqual(c.get("eligible_checks"), c.get("widen_bid"))
                    if not path["failure"]:
                        self.check_interval(path, part)
        self.assertEqual(report["paired_intervals_only"], paired(daily))
        for key in expected:
            self.assertEqual(report["summary"][key], totals([p for r in daily.values() for p in r["intervals"][key]]))

    def test_one_second_later_dates_and_print_comparison(self):
        from lane_z.tsla_v18_confirmation import HASH, WIDE, evaluate

        folder = MODEL.parent / "confirmation"
        report = json.loads((folder / "summary.json").read_bytes())
        self.assertTrue(report["exploratory"])
        self.assertEqual(report["wide_sha256"], HASH)
        frozen(WIDE / "summary.json", HASH)
        daily = report["daily"]
        self.assertEqual(tuple(daily), DAYS)
        for day, row in daily.items():
            runs = read_ledger(folder / f"{day}.json.gz", row["ledger_sha256"])
            self.assertEqual(set(runs), {"wide_500", "wide_1000"} if day in TARDIS_CHECK else {"wide_1000"})
            audit = row["trade_comparison"]
            self.assertEqual(bool(audit), day in TARDIS_CHECK)
            if audit:
                self.assertLessEqual(audit["identical"], min(audit["original"], audit["alternate"]))
            for name, paths in runs.items():
                intervals = [summarize(path) for path in paths]
                self.assertEqual(intervals, row["intervals"][name])
                self.assertEqual(totals(intervals), row["summary"][name])
                for path, part in zip(paths, intervals, strict=True):
                    if not path["failure"]:
                        self.check_interval(path, part)
        for k, v in evaluate(daily).items():
            self.assertEqual(v, report[k])

    def test_review(self):
        from lane_z.tsla_v18_review import review

        result = review(self.folder)
        self.assertEqual(len(result["full_day_net_usdc"]) + len(result["incomplete"]), len(DAYS))
        self.assertEqual(result["primary_shadows"]["complete"], self.report["shadow"]["complete"])
        closed = result["primary_closes"]
        value = self.report["groups"]["comparison"]["summary"]["value_500"]
        self.assertAlmostEqual(closed["resting_net_usd"] + closed["forced_net_usd"], value["net_usd"])
