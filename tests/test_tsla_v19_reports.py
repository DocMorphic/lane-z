"""Reconcile the archived TSLA withdrawal paths and paired comparisons without raw market data."""

import json
import unittest
from collections import Counter

import numpy as np

from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_v10_replay import ACK
from lane_z.tsla_v11 import frozen
from lane_z.tsla_v11_clock import _digest
from lane_z.tsla_v15 import read_ledger
from lane_z.tsla_v16 import summarize, totals
from lane_z.tsla_v16_replay import coverage
from lane_z.tsla_v16_review import pair_fills
from lane_z.tsla_v19 import (CONTROLS, DAYS, DELAY_MS, DIGEST, FOLDER as PREVIOUS, GROUPS, MAIN, MODEL, PRIMARY,
                            PRIOR, STRESS, TARDIS_CHECK, assess, grouped, paired, verified_clock)
from lane_z.tsla_v19_review import FOLDER, activity, in_flight, position_time, returns_to_book, review


class ComparisonTests(unittest.TestCase):
    def test_prior_repairs_require_valid_digest_chain(self):
        blocks = np.array([10, 30], dtype=np.int64)
        repaired = np.array([10, 20, 30], dtype=np.int64)
        step = dict(before_sha256=_digest(blocks), after_sha256=_digest(repaired),
                    added_blocks=1, brackets=[{"added": [[100, 20]]}])
        np.testing.assert_array_equal(verified_clock(blocks, [step]), repaired)
        for wrong in (dict(step, before_sha256="changed"), dict(step, after_sha256="changed"),
                      dict(step, added_blocks=2)):
            with self.assertRaises(ValueError):
                verified_clock(blocks, [wrong])

    def test_flat_and_idle_is_valid_and_no_third_control_required(self):
        idle = dict(start=10, stop=20, failure=None, counts={}, peak_lots=0, both_us=0, bid_us=0,
                    ask_us=0, idle_us=10, maker_usd=0, taker_usd=0, gross_usd=0, filled_orders=0)
        failed = dict(idle, failure="unknown_order")
        daily = {"d": {"intervals": {MAIN: [idle], "x": [idle], "y": [failed]}}}
        match = paired(daily, ("d",), "x")
        self.assertEqual(match["complete_days"], ["d"])
        self.assertEqual(match["matched_intervals"][MAIN]["net_usd"], 0)
        self.assertIsNone(match["matched_intervals"][MAIN]["net_bps"])
        self.assertFalse(paired(daily, ("d",), "y")["matched_intervals"])
        daily["d"]["intervals"]["x"] = [dict(idle, stop=21)]
        with self.assertRaises(ValueError):
            paired(daily, ("d",), "x")

    def test_time_in_position_counts_only_the_side_that_reduces_it(self):
        path = dict(start=0, failure=None, fills=[dict(time=1, side=1, lots=10), dict(time=9, side=-1, lots=10)],
                    orders=[dict(placed=0, end=3, side=1), dict(placed=6, end=9, side=-1)])
        self.assertEqual(position_time(path), dict(held_us=8, no_exit_quote_us=5, held_without_quotes_us=3))

    def test_return_requires_a_new_resting_order_on_the_same_side_before_boundary(self):
        paths = [dict(start=0, stop=10, orders=[dict(side=1, placed=1), dict(side=-1, placed=1),
                                              dict(side=1, placed=7)]),
                 dict(start=10, stop=20, orders=[dict(side=-1, placed=11)])]
        decisions = [[2, 0, 3, -1, -1, -1, -1], [4, 0, 0, -1, -1, -1, -1],
                     [12, 0, 2, -1, -1, -1, 0]]
        self.assertEqual(returns_to_book(paths, decisions), (2, [5]))

    def test_in_flight_fill_can_close_then_reopen_in_reverse(self):
        paths = [dict(counts={"pull_late_lots": 3}, fills=[
            dict(side=-1, time=100_000, lots=2, maker=True, usd=10),
            dict(side=1, time=1_200_000, lots=3, maker=True, usd=12),
            dict(side=-1, time=2_400_000, lots=1, maker=False, usd=3)])]
        costs = dict(slippage_bps=0, maker_fee_bps=0, taker_fee_bps=0)
        decision = [1_000_000, -2, 1, -2, -1, 0, 0]
        self.assertEqual(in_flight(paths, [decision], costs),
                         dict(late_entry_lots=1, other_entry_lots=2, late_exit_lots=2,
                              late_entry_net_usd=-1, other_entry_net_usd=2))
        with self.assertRaises(ValueError):
            in_flight(paths, [], costs)


class PublishedResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((FOLDER / "summary.json").read_bytes())
        cls.daily = cls.report["daily"]
        cls.previous = frozen(PREVIOUS / "summary.json", PRIMARY)

    def test_dates_stresses_and_missing_data(self):
        model = frozen(MODEL, DIGEST)
        self.assertLess(max(model["days"]), min(DAYS))
        self.assertEqual(self.report["mode"], "paper_only_archive_replay")
        self.assertEqual(self.report["v18_sha256"], PRIMARY)
        self.assertEqual(self.report["model_sha256"], DIGEST)
        self.assertEqual(self.report["assumptions"], dict(self.previous["assumptions"], delays_ms=[500]))
        self.assertEqual(DELAY_MS, 500)
        self.assertEqual(tuple(self.daily), DAYS)
        for group, days in GROUPS.items():
            record = self.report["groups"][group]
            self.assertEqual(grouped(self.daily, days), record)
            for k, pair in record["comparisons"].items():
                shared = sum(not (a["failure"] or b["failure"]) for d in days
                             for a, b in zip(self.daily[d]["intervals"][MAIN], self.daily[d]["intervals"][k],
                                             strict=True))
                for result in pair["matched_intervals"].values():
                    self.assertTrue(result["scoreable"])
                    self.assertEqual(result["intervals"], shared)
        self.assertEqual(assess(self.daily, self.report["groups"]), self.report["assessment"])

    def test_orders_cash_and_clocks(self):
        for day, row in self.daily.items():
            old = self.previous["daily"][day]
            book = read_ledger(FOLDER / f"{day}.json.gz", row["ledger_sha256"])
            runs = book["runs"]
            prev = read_ledger(PREVIOUS / f"{day}.json.gz", old["ledger_sha256"])
            self.assertTrue(set(row["reused"]) <= set(PRIOR))
            for k in row["reused"]:
                self.assertNotIn(k, runs)
                runs[k] = prev["runs"][k]
            chain = old["clock_checks"] + row["clock_checks"]
            for a, b in zip(chain, chain[1:]):
                self.assertEqual(a["after_sha256"], b["before_sha256"])
            if chain:
                self.assertEqual(chain[-1]["after_sha256"], row["clock_sha256"])
            if not any(r["added_blocks"] for r in row["clock_checks"]):
                self.assertEqual(tuple(row["reused"]), PRIOR)
            expected = {MAIN, *CONTROLS} | (set(STRESS) if day in TARDIS_CHECK else set())
            self.assertEqual(set(runs), expected)
            _, start, stop, _ = window_bounds(day, "regular")
            decisions = book["decisions"]
            self.assertTrue(all(start <= d[0] < stop and abs(d[1]) < 200 and 0 <= d[2] <= 3 for d in decisions))
            self.assertTrue(all(x[0] < y[0] for x, y in zip(decisions, decisions[1:])))
            for name, paths in runs.items():
                intervals = [summarize(path) for path in paths]
                self.assertEqual(intervals, row["intervals"][name])
                self.assertEqual(row["summary"][name], totals(intervals))
                self.assertEqual((len(paths), paths[0]["start"], paths[-1]["stop"]), (7, start, stop))
                for path, part in zip(paths, intervals, strict=True):
                    if name == MAIN:
                        subset = [r for r in decisions if path["start"] <= r[0] < path["stop"]]
                        self.check_decisions(path, subset)
                    if path["failure"]:
                        self.assertNotIn("net_usd", row["summary"][name])
                        self.assertNotIn("both_share", row["summary"][name])
                        continue
                    self.assertLessEqual(part["peak_lots"], 300)
                    for key, value in coverage(path["orders"], part["start"], part["stop"]).items():
                        self.assertEqual(value, part[key])
                    cash = pair_fills(path["fills"], self.report["assumptions"])
                    self.assertAlmostEqual(part["gross_usd"] - .00008*part["maker_usd"] - .00014*part["taker_usd"],
                                           cash["forced_net_usd"] + cash["resting_net_usd"])

    def check_decisions(self, path, decisions):
        counts = Counter(path["counts"])
        recomputed = activity(decisions)
        for key in ("eligible_checks", "pull_bid", "pull_ask", "pull_both", "pull_requests",
                    "widen_bid", "widen_ask"):
            self.assertEqual(counts[key], recomputed[key])
        self.assertLessEqual(counts["pull_late_lots"], counts["late_fill_lots"])
        if path["failure"]:
            return
        # The model can see only orders and fills acknowledged by its decision timestamp.
        events = [(o["placed"], 0, 1 if o["side"] == 1 else 2) for o in path["orders"]]
        events += [(o["end"], 0, -1 if o["side"] == 1 else -2) for o in path["orders"]]
        events += [(f["time"], f["side"] * f["lots"], 0) for f in path["fills"]]
        events.sort()
        pos = live = cursor = 0
        for t, inventory, mask, *values in decisions:
            while cursor < len(events) and events[cursor][0] <= t - ACK:
                _, delta, change = events[cursor]
                pos += delta
                live += change
                cursor += 1
            self.assertEqual((inventory, mask), (pos, live))
        self.assertEqual(counts["pull_bid"], sum(max(d[3:5]) < 0 for d in decisions))
        self.assertEqual(counts["pull_ask"], sum(max(d[5:7]) < 0 for d in decisions))

    def test_offline_review(self):
        result = review()
        self.assertEqual(len(result["complete_day_net_usdc"]) + len(result["incomplete"]), len(DAYS))
        closed = result["comparison_closes"]
        if closed is not None:
            self.assertAlmostEqual(closed["resting_net_usd"] + closed["forced_net_usd"],
                                   self.report["groups"]["comparison"]["summary"][MAIN]["net_usd"])
