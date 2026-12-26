"""Synthetic V14 convergence marks, including crossed targets and missing receipts."""

import json
import unittest
from dataclasses import dataclass, replace

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE
from lane_z.tsla_v14_attribution import marks, summarize


T = 100_000_000
FILL = T + 750_000
TIMER = FILL + 30_000_000


@dataclass(frozen=True)
class Signal:
    decision: int = T
    side: int = 1
    ratio: float = 2.
    hl_mid: float = 100.
    ref_mid: float = 202.


def feed(start, end, *, age=0, late=0):
    # The update just after the timer must never affect the mark.
    quotes = [(T, T, start), (TIMER - age, TIMER + late, end), (TIMER, TIMER + 1, 150.)]
    return Book.observed(np.array([(v, r, m - .01, m + .01, 1, 1) for v, r, m in quotes], dtype=QUOTE_DTYPE))


def record(h=100.6, r=201.8, *, side=1, **options):
    signal = Signal(side=side, ref_mid=200 + 2 * side)
    trade = dict(decision=T, first_fill=FILL, side=side, entry_price=100 + .2 * side)
    row, = marks([trade], [signal], feed(100, h, age=options.get("hl_age", 0)),
                 feed(signal.ref_mid, r, age=options.get("ref_age", 0), late=options.get("late", 0)))
    return row


class AttributionTests(unittest.TestCase):
    def test_move_identity_with_fixed_ratio_and_both_sides(self):
        for row in (record(), record(99.4, 198.2, side=-1)):
            self.assertEqual(row["timer"], TIMER)
            self.assertTrue(row["observed"] and row["narrowed"] and row["hl_led"])
            self.assertFalse(row["ref_led"])
            for field, value in (("start_gap", 100), ("end_gap", 30), ("hl", 60), ("ref", -10),
                                 ("entry_cost", 20), ("remaining_move", 40)):
                self.assertAlmostEqual(row[field + "_bps"], value)
            self.assertEqual(json.loads(json.dumps(row, allow_nan=False)), row)

    def test_reference_can_close_gap_while_hl_moves_against_position(self):
        row = record(99.9, 200.6)
        self.assertTrue(row["narrowed"] and row["ref_led"])
        self.assertFalse(row["hl_led"])
        self.assertAlmostEqual(row["hl_bps"], -10)
        self.assertAlmostEqual(row["ref_bps"], -70)
        self.assertAlmostEqual(row["remaining_move_bps"], -30)

    def test_overshoot_must_finish_closer_and_ties_are_distinct(self):
        small, equal, large = (record(h, 202) for h in (101.5, 102, 102.1))
        self.assertTrue(small["narrowed"])
        self.assertAlmostEqual(small["end_gap_bps"], -50)
        self.assertFalse(equal["narrowed"] or large["narrowed"])
        tied = record(100.2, 201.6)
        result = summarize([small, equal, large, tied, record(late=1)])
        self.assertEqual([result[k] for k in ("trades", "observed", "unknown", "narrowed",
                                              "hl_led", "ref_led", "ties")], [5, 4, 1, 2, 1, 0, 1])
        self.assertAlmostEqual(result["total_hl_bps"], 580)
        self.assertAlmostEqual(result["mean_hl_bps"], 145)

    def test_freshness_limits_and_missing_receipts(self):
        self.assertTrue(record(hl_age=1_500_000, ref_age=1_000_000)["observed"])
        for row in (record(hl_age=1_500_001), record(ref_age=1_000_001), record(late=1)):
            self.assertEqual(row["decision"], T)
            self.assertFalse(row["observed"])
            for key in ("narrowed", "ref_led", "hl_bps", "ref_bps"):
                self.assertIsNone(row[key])
            self.assertIsNone(summarize([row])["mean_hl_bps"])
        self.assertIsNone(summarize([])["total_ref_bps"])

    def test_mismatched_trades_and_execution_clocks_are_rejected(self):
        s = Signal()
        hl, ref = feed(100, 100.6, age=1), feed(202, 201.8)
        trades = [dict(decision=T, first_fill=FILL, side=1, entry_price=100.2)]
        for signals in ([], [s, s], [replace(s, side=-1)], [replace(s, hl_mid=101)], [replace(s, ratio=0)]):
            with self.assertRaises(ValueError):
                marks(trades, signals, hl, ref)
        with self.assertRaises(ValueError):
            marks(trades, [s], Book.executed(hl.rows), ref)
        self.assertEqual(marks([], [], hl, ref), [])
