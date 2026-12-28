"""Reconcile V20 paper ledgers without market archives or network access."""

import json
import unittest
from bisect import bisect_left, bisect_right
from collections import Counter
from math import fsum, isfinite

from lane_z.data import US_PER_HOUR
from lane_z.tsla_cadence import TARDIS_CHECK, window_bounds
from lane_z.tsla_v10_replay import ACK
from lane_z.tsla_v11 import frozen
from lane_z.tsla_v15 import read_ledger
from lane_z.tsla_v15_schedule import SECOND
from lane_z.tsla_v16 import summarize, totals
from lane_z.tsla_v16_replay import coverage
from lane_z.tsla_v18_data import TRAIN
from lane_z.tsla_v20 import (BASE, CONTROLS, DAYS, DIGEST, EXTRA, FOLDER, GROUPS, MAIN, MODEL, PREVIOUS,
                            PRIOR_DIGEST, STRESS, assess, grouped)


class PublishedResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((FOLDER / "summary.json").read_bytes())
        cls.daily = cls.report["daily"]
        cls.previous = frozen(PREVIOUS / "summary.json", PRIOR_DIGEST)

    def test_training_dates_and_paper_assumptions(self):
        fit = frozen(MODEL, DIGEST)
        self.assertEqual(tuple(fit["days"]), TRAIN)
        self.assertLess(max(TRAIN), min(DAYS))
        self.assertEqual(fit["teacher_sha256"], self.previous["model_sha256"])
        self.assertEqual(fit["delay_ms"], 500)
        self.assertEqual(fit["model"]["pairs"], sum(d["complete"] for d in fit["days"].values()))
        for d in fit["days"].values():
            self.assertEqual(d["checks"], d["complete"] + d["omitted"])
            self.assertEqual(2 * d["complete"], sum(s["rows"] for s in d["states"].values()))
            self.assertTrue(all(0 <= s["informative"] <= s["rows"] for s in d["states"].values()))
        self.assertEqual(self.report["mode"], "paper_only_archive_replay")
        self.assertEqual(self.report["v19_sha256"], PRIOR_DIGEST)
        self.assertEqual(self.report["model_sha256"], DIGEST)
        for k, expected in self.previous["assumptions"].items():
            self.assertEqual(self.report["assumptions"][k], expected)
        self.assertEqual((self.report["assumptions"]["delays_ms"], ACK), ([500], 500_000))
        self.assertEqual(tuple(self.daily), DAYS)
        self.assertEqual(set(EXTRA), {"2026-11-30", "2026-12-02", "2026-12-03", "2026-12-04"})
        self.assertEqual(set(self.daily), set(self.previous["daily"]) | set(EXTRA))
        self.assertCountEqual([day for dates in GROUPS.values() for day in dates], DAYS)

    def test_paired_periods_and_assessment(self):
        for group, dates in GROUPS.items():
            record = self.report["groups"][group]
            self.assertEqual(grouped(self.daily, dates), record)
            self.assertEqual(set(record["comparisons"]), set(CONTROLS))
            for control, pair in record["comparisons"].items():
                shared, days = [], []
                for d in dates:
                    intervals = self.daily[d]["intervals"]
                    valid = [(a, b) for a, b in zip(intervals[MAIN], intervals[control], strict=True)
                             if not a["failure"] and not b["failure"]]
                    if len(valid) == 7:
                        days.append(d)
                    shared.extend(valid)
                self.assertEqual(pair["complete_days"], days)
                expected = {key: totals([p[i] for p in shared]) for i, key in enumerate((MAIN, control))} if shared else {}
                self.assertEqual(pair["matched_intervals"], expected)
        self.assertEqual(assess(self.daily, self.report["groups"]), self.report["assessment"])
        if any(not row["summary"][MAIN]["scoreable"] for row in self.daily.values()):
            self.assertEqual(self.report["assessment"]["decision"], "failed")

    def load_runs(self, day, row):
        book = read_ledger(FOLDER / f"{day}.json.gz", row["ledger_sha256"])
        runs = book["runs"]
        old = self.previous["daily"].get(day)
        checks = row["clock_checks"]
        clock = row["initial_clock_sha256"]
        if old:
            self.assertEqual(clock, old["clock_sha256"])
        for check in checks:
            self.assertEqual(clock, check["before_sha256"])
            self.assertEqual(check["added_blocks"], sum(len(b["added"]) for b in check["brackets"]))
            clock = check["after_sha256"]
        self.assertEqual(clock, row["clock_sha256"])
        if day in EXTRA:
            self.assertEqual(row["reused"], [])
        else:
            prior = read_ledger(PREVIOUS / f"{day}.json.gz", old["ledger_sha256"])["runs"][BASE]
            if not any(step["added_blocks"] for step in checks):
                self.assertEqual(row["reused"], [BASE])
            if row["reused"]:
                self.assertEqual(row["reused"], [BASE])
                self.assertNotIn(BASE, runs)
                runs[BASE] = prior
            else:
                self.assertNotEqual(runs[BASE], prior)
        self.assertEqual(set(runs), {MAIN, *CONTROLS} | (set(STRESS) if day in TARDIS_CHECK else set()))
        return runs, book["decisions"]

    def test_clocks_positions_quotes_and_after_cost_cash(self):
        for day, row in self.daily.items():
            runs, decisions = self.load_runs(day, row)
            _, start, stop, _ = window_bounds(day, "regular")
            cuts = [start, *range((start // US_PER_HOUR + 1) * US_PER_HOUR, stop, US_PER_HOUR), stop]
            self.assertTrue(all(start <= d[0] < stop and d[0] % SECOND == 0 for d in decisions))
            self.assertTrue(all(a[0] < b[0] for a, b in zip(decisions, decisions[1:])))
            for name, paths in runs.items():
                with self.subTest(day=day, case=name):
                    self.assertEqual([(p["start"], p["stop"]) for p in paths], list(zip(cuts, cuts[1:])))
                    parts = [summarize(path) for path in paths]
                    self.assertEqual(row["intervals"][name], parts)
                    summary = row["summary"][name]
                    self.assertEqual(summary, totals(parts))
                    for path in paths:
                        if name == MAIN:
                            self.check_decisions(path, [d for d in decisions if path["start"] <= d[0] < path["stop"]])
                        if path["failure"]:
                            self.assertNotIn("net_usd", summary)
                            self.assertNotIn("both_share", summary)
                        else:
                            self.check_fills(path)
                    if summary["scoreable"]:
                        net = fsum(f["usd"] * (-f["side"] - (.00008 if f["maker"] else .00014))
                                   for path in paths for f in path["fills"])
                        self.assertAlmostEqual(summary["net_usd"], net)

    def check_fills(self, path):
        for k, value in coverage(path["orders"], path["start"], path["stop"]).items():
            self.assertEqual(value, path[k])
        # A fill can occur on the block retiring an old order, never on a new order's posting block.
        orders = {side: [o for o in path["orders"] if o["side"] == side] for side in (1, -1)}
        stamps = {side: [o["placed"] for o in items] for side, items in orders.items()}
        filled = Counter()
        position = peak = 0
        for f in path["fills"]:
            side = f["side"]
            position += side * f["lots"]
            peak = max(peak, abs(position))
            if f["maker"]:
                idx = bisect_left(stamps[side], f["time"]) - 1
                self.assertGreaterEqual(idx, 0)
                order = orders[side][idx]
                self.assertLessEqual(f["time"], order["end"])
                self.assertAlmostEqual(f["usd"], f["lots"] * order["price"] * .001)
                filled[side, idx] += f["lots"]
        self.assertEqual((position, peak), (0, path["peak_lots"]))
        self.assertLessEqual(peak, 300)
        for side, items in orders.items():
            for idx, order in enumerate(items):
                size = order.get("size", 50)
                self.assertTrue(0 <= order["filled"] <= size <= 50)
                self.assertEqual(filled[side, idx], order["filled"])
                self.assertGreaterEqual(order["price"] * size * .001, 10)

    def check_decisions(self, path, decisions):
        counts, expected = Counter(path["counts"]), Counter()
        events = [(o["placed"], 0, 1 if o["side"] == 1 else 2) for o in path["orders"]]
        events += [(o["end"], 0, -1 if o["side"] == 1 else -2) for o in path["orders"]]
        events += [(f["time"], f["side"] * f["lots"], 0) for f in path["fills"]]
        events.sort()
        cursor = inventory = mask = 0
        absent, proposed = {}, {}
        for t, pos, bits, bid_age, ask_age, bn, bw, an, aw in decisions:
            while cursor < len(events) and events[cursor][0] <= t - ACK:
                _, delta, change = events[cursor]
                inventory += delta
                mask += change
                cursor += 1
            if not path["failure"]:  # Failed paths can omit orders still on the book.
                self.assertEqual((pos, bits), (inventory, mask))
            self.assertTrue(abs(pos) < 200 and 0 <= bits <= 3)
            self.assertTrue(all(map(isfinite, (bn, bw, an, aw))))
            expected["eligible_checks"] += 1
            expected["protected_checks"] += int(bool(pos))
            expected["pull_both"] += int(not pos and max(bn, bw, an, aw) < 0)
            for side, bit, age, normal, wide, name in ((1, 1, bid_age, bn, bw, "bid"),
                                                        (-1, 2, ask_age, an, aw, "ask")):
                if bits & bit:
                    absent.pop(side, None)
                self.assertEqual(age, min(30, (t - absent.get(side, t)) / SECOND))
                if not bits & bit:
                    absent.setdefault(side, t)
                pull = side * pos > 0 if pos else max(normal, wide) < 0
                expected["pull_" + name] += int(pull)
                expected["pull_requests"] += int(pull and bool(bits & bit))
                expected["widen_" + name] += int(not pull and wide > normal)
                if not pull:
                    proposed[t, side] = pos
        for key, value in expected.items():
            self.assertEqual(counts[key], value, key)
        # Primary requests travel 500 ms and wait at most 500 ms for the matching block.
        fills = [f["time"] for f in path["fills"]]
        endpoint = [0]
        for f in path["fills"]:
            endpoint.append(endpoint[-1] + f["side"] * f["lots"])
        for order in path["orders"]:
            sent = (order["placed"] - 500_000) // SECOND * SECOND
            confirmed = proposed[sent, order["side"]]
            size = order.get("size", 50)
            self.assertEqual(size, min(50, abs(confirmed)) if confirmed else 50)
            if confirmed:
                # Fills in transit can leave less exposure than was known at submission.
                actual = endpoint[bisect_right(fills, order["placed"])]
                self.assertLessEqual(size, -order["side"] * actual)
