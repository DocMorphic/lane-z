"""Verify order-level timing diagnostics and the offline published ledger review."""

import json
import unittest
from collections import Counter

from lane_z.tsla_v11 import frozen
from lane_z.tsla_v22 import DAYS, FOLDER
from lane_z.tsla_v22_review import review
from lane_z.tsla_v22_timing import REPLAY, first_move, timing
from test_tsla_v11_replay import T, U, state


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.placed = T + U//2
        self.order = dict(side=1, price=249.98, placed=self.placed, end=T+4*U, filled=1)

    def test_strictly_before_and_ties(self):
        states = [state(self.placed), state(T+2*U, 249.99, 250.)]
        self.assertEqual(first_move(states, self.order), ("moved", T + 2*U))
        for stamp, expected in ((T+U, "fill_before"), (T+2*U, "fill_tied"), (T+3*U, "fill_after")):
            path = dict(start=T, stop=T+10*U, failure=None, orders=[self.order],
                        fills=[dict(maker=True, side=1, time=stamp)])
            result = timing([path], [[T, 1]], states)
            self.assertEqual(result[expected], 1)
            self.assertEqual(result["moved_filled"], 1)
            self.assertEqual(result.get("lead_us_sum", 0), U if expected == "fill_before" else 0)

    def test_ask_arrival_duplicate_gap_and_missing_evidence(self):
        order = dict(self.order, price=250., side=-1)
        down = state(self.placed, 249.96, 249.97)
        self.assertEqual(first_move([down], order), ("already_past", None))
        tape = [down, state(self.placed), state(T+U, 249.97, 249.99)]
        self.assertEqual(first_move(tape, order), ("moved", T+U))
        self.assertEqual(first_move([state(T), state(T+3*U, 249., 249.9)], order), ("missing", None))
        self.assertEqual(first_move([state(T)], order), ("missing", None))
        tape = [state(self.placed + i*U) for i in range(6)]
        self.assertEqual(first_move(tape, order), ("no_move", None))
        tape[-1] = state(self.placed+5*U, 249.97, 249.99)
        self.assertEqual(first_move(tape, order), ("moved", self.placed + 5*U))


class ReviewTests(unittest.TestCase):
    def test_published_results_and_timing(self):
        self.assertEqual(review(FOLDER / "replay"), json.loads((FOLDER / "review.json").read_bytes()))
        reference = frozen(FOLDER / "replay/summary.json", REPLAY)
        diagnostics = json.loads((FOLDER / "timing.json").read_bytes())
        self.assertEqual(diagnostics["replay_sha256"], REPLAY)
        self.assertEqual(tuple(diagnostics["daily"]), DAYS)
        total = Counter()
        for row in diagnostics["daily"].values():
            total.update(row)
        self.assertEqual(dict(total), diagnostics["totals"])
        for field in ("rested", "filled"):
            self.assertEqual(total[field], reference["all_dates"]["joined"][field])
        self.assertEqual(total["rested"], sum(total[k] for k in ("already_past", "missing", "no_move", "moved")))
        self.assertEqual(total["moved_filled"], sum(total[k] for k in ("fill_before", "fill_after", "fill_tied")))
