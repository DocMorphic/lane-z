"""Signal timing and evaluation gates independent of the historical tapes."""

import unittest
from dataclasses import replace

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_v7_jitter import SEEDS
from lane_z.tsla_v11 import passed, summary, trace_summary
from lane_z.tsla_v11_signal import MINUTE, Shock, entries, receipt_order, shocks


S = 2 * MINUTE
END = S + MINUTE


def print_at(venue, side, lots, delay=0):
    return AggressiveTrade(venue, venue + delay, side, 100, lots)


def observed(*quotes):
    return Book.observed(np.asarray([(t, t + delay, mid - w, mid + w, 1, 1)
                                    for t, mid, w, delay in quotes], dtype=QUOTE_DTYPE))


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.book = observed((S, 250, .02, 0), (END, 250.5, .02, 0), (END + MINUTE, 249, .02, 0))
        self.prints = [print_at(END - i, 1, 1) for i in range(3)] + [
            print_at(S + 1, 1, 4), print_at(S + 2, -1, 3)]

    def test_receipt_not_venue_controls_availability(self):
        tape = receipt_order(self.prints + [
            print_at(S, 1, 200), print_at(END - 10, -1, 200, delay=11), print_at(END + 1, -1, 7)])
        self.assertTrue(np.all(np.diff(tape["receive"]) >= 0))
        up, down = shocks(self.book, tape, S, END + 2 * MINUTE)
        self.assertEqual(up, Shock(END, 1, 20, 5, .7))
        self.assertTrue(up.qualified)
        self.assertEqual(down.prints, 1)
        self.assertEqual(down.aligned_share, 1)
        self.assertFalse(down.qualified)
        self.assertEqual(entries([up, down]), {"reversal": [(END, -1)], "follow": [(END, 1)],
                                               "price_only": [(END, -1), (END + MINUTE, 1)]})

    def test_down_move_inverts_pressure_and_direction(self):
        tape = receipt_order([print_at(END + 1, -1, 10)] + [print_at(END + i, 1, 1) for i in range(1, 5)])
        up, down = shocks(self.book, tape, S, END + 2 * MINUTE)
        self.assertIsNone(up.aligned_share)
        self.assertEqual(entries([up, down])["reversal"], [(END + MINUTE, 1)])
        self.assertFalse(replace(down, aligned_share=.6999999).qualified)

    def test_late_quote_cannot_change_earlier_signal(self):
        for move, width, delay in ((.49, .01, 0), (1, .07, 0), (1, .01, 1)):
            book = observed((S, 250, .02, 0), (END, 250 + move, width, delay))
            self.assertEqual(shocks(book, receipt_order(self.prints), S, END + MINUTE), [])
        book = observed((S - 2_000_001, 250, .01, 0), (END, 251, .01, 0))
        self.assertEqual(shocks(book, receipt_order(self.prints), S, END + MINUTE), [])

    def test_reject_bad_prints(self):
        for p in (print_at(S, 1, 1, -1), print_at(S, 1, 0), print_at(S, 0, 1)):
            with self.assertRaises(ValueError):
                receipt_order([p])

    def test_finite_coverage_and_no_dropped_timing_path(self):
        good = {"scoreable": True, "net_usd": 1}
        bad = {"scoreable": False}
        trace = trace_summary([[good] * SEEDS, [bad] + [good] * (SEEDS - 1)], 0.1)
        self.assertEqual(trace, {"paths": SEEDS, "scoreable": SEEDS - 1})
        self.assertFalse(passed(dict(good, round_trips=20), good, trace, .1))
        self.assertNotIn("net_usd", summary([{"counts": {}, "failure": "unknown_entry", "trades": []}]))

    def test_pass_requires_surviving_all_checks(self):
        base = dict(scoreable=True, net_usd=1, net_at_1bp_slippage_usd=.6, net_without_best_day_usd=.4,
                    round_trips=20)
        trace = trace_summary([[base] * SEEDS], .2)
        self.assertTrue(passed(base, base, trace, .2))
        for change in ({"round_trips": 19}, {"net_at_1bp_slippage_usd": .2}, {"net_without_best_day_usd": -.1}):
            self.assertFalse(passed({**base, **change}, base, trace, .2))
        self.assertFalse(passed(base, {"scoreable": False}, trace, .2))


if __name__ == "__main__":
    unittest.main()
