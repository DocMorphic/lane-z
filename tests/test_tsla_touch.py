import unittest

import numpy as np

from lane_z.data import QUOTE_DTYPE
from lane_z.tsla_depth import DepthReplay, top_quote
from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_execution import EXECUTION
from lane_z.tsla_touch import touch_states
from test_replay import START, STEP, make_session


def snapshot(offset):
    time = START + offset
    return DepthState(time, time, ((249.99, 500), (249.98, 200)), ((250, 400), (250.01, 800)))


def bbo(offset, bid=249.99, ask=250, bid_size=.5, ask_size=.4, delay=1):
    return START + offset, START + offset + delay, bid, ask, bid_size, ask_size


def merge(states, *rows):
    return touch_states(states, np.array(list(rows), dtype=QUOTE_DTYPE))


class TouchTests(unittest.TestCase):
    def setUp(self):
        self.depth = [snapshot(0), snapshot(1_000_000)]

    def test_newer_bbo_replaces_both_sides_and_matching_snapshot_restores_depth(self):
        tape = merge(self.depth, bbo(-1), bbo(0), bbo(123, bid_size=.33, ask_size=.09), bbo(1_000_000))
        self.assertEqual([s.venue - START for s in tape], [-1, 0, 123, 1_000_000])
        self.assertEqual(tape[1], self.depth[0])
        self.assertEqual(tape[2].bids, ((249.99, 330),))
        self.assertEqual(tape[2].asks, ((250, 90),))
        self.assertEqual(tape[-1], self.depth[-1])

    def test_bbo_at_arrival_beats_old_quote_even_if_its_receipt_is_later(self):
        session = make_session([top_quote(state) for state in self.depth], START + np.arange(21) * STEP)
        for offset, expected in ((499_999, 0), (500_000, 0), (500_001, 400)):
            tape = merge(self.depth, bbo(offset, ask=250.06, delay=100_000))
            sim = DepthReplay(session, EXECUTION, tape)
            self.assertEqual(sim.enter(0, 1)[1], expected)
        self.assertEqual(session.features.quote[0]["ask"], 250)

    def test_bbo_partial_size_and_only_subsequent_prints_are_debited(self):
        session = make_session([top_quote(state) for state in self.depth], START + np.arange(21) * STEP)
        tape = merge(self.depth, bbo(450_000, ask_size=.150))
        prints = [AggressiveTrade(START + t, START + t + 1, 1, 250, 50)
                  for t in (449_999, 450_000, 450_001)]
        sim = DepthReplay(session, EXECUTION, tape, prints)
        self.assertEqual(sim.enter(0, 1), (400, 100, 250))

    def test_conflicting_ties_or_invalid_quotes_suspend_trading(self):
        for row in (bbo(0, ask_size=.399), bbo(0, bid=249.98), bbo(1, ask_size=0),
                    bbo(1, bid_size=np.inf), bbo(1, ask=np.nan), bbo(1, bid=251)):
            tape = merge(self.depth, row)
            self.assertEqual((tape[-2].bids, tape[-2].asks), ((), ()))
            self.assertEqual(tape[-1], self.depth[-1])
        tape = merge(self.depth, bbo(500), bbo(500, ask_size=.3), bbo(500))
        self.assertFalse(tape[1].asks)

    def test_quotes_alone_never_imply_deeper_levels(self):
        tape = merge([], bbo(12, bid_size=.33), bbo(30, ask_size=.09))
        self.assertEqual(tape, [
            DepthState(START + 12, START + 13, ((249.99, 330),), ((250, 400),)),
            DepthState(START + 30, START + 31, ((249.99, 500),), ((250, 90),)),
        ])
        with self.assertRaises(ValueError):
            merge([])

    def test_reverse_clocks_off_grid_prices_and_fractional_lots_are_rejected(self):
        for rows in ([bbo(4), bbo(3)], [bbo(0, delay=-1)], [bbo(1, ask_size=.0005)],
                     [bbo(1, ask=250.001)], [bbo(1, bid=99.1234)], []):
            with self.assertRaises(ValueError):
                merge(self.depth, *rows)
        for states in (self.depth[::-1],
                       [DepthState(START, START, ((249.99, 1.2),), ((250, 500),))],
                       [DepthState(START, START, ((249.99, 10), (250, 15)), ((251, 10),))]):
            with self.assertRaises(ValueError):
                merge(states, bbo(0))


if __name__ == "__main__":
    unittest.main()
