"""Synthetic V22 arrival clocks, retrospective prices and label coverage."""

import unittest
from dataclasses import replace

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_events import MAX_AGE
from lane_z.tsla_v13_order import TimedBook
from lane_z.tsla_v22_labels import outcomes
from test_tsla_v11_replay import T, U, state


A = T + U // 2
H = A + 5*U
STOP = T + 120*U


class OutcomeTests(unittest.TestCase):
    def test_arrival_matches_v13_including_wait_cap_and_unbracketed_blocks(self):
        grid = T + np.arange(6) * U
        blocks = [A+1, A+U, T+3*U, T+4*U+1, A+4*U]
        states = [state(t) for t in range(T, T+11*U, U)]
        expected = TimedBook(states, [], blocks, outbound_ms=500)
        arrival, prices, valid = outcomes(grid, states, blocks, STOP)
        self.assertEqual((arrival.dtype, prices.dtype, valid.dtype), (np.int64, float, bool))
        self.assertEqual(prices.shape, (6, 2, 2))
        np.testing.assert_array_equal(arrival, [expected.arrival(t) or 0 for t in grid])
        np.testing.assert_array_equal(valid, [False, True, True, False, True, False])
        self.assertTrue(np.isnan(prices[~valid]).all())

    def test_label_horizon_tracks_actual_block_and_never_uses_later_updates(self):
        at = A + 250_000
        end = at + 5*U
        final = replace(state(at, 250, 251), receipt=at+10)
        states = [state(A), state(at), final, state(at+11), state(H), state(end-1, 252, 253),
                  state(end+1, 254, 255)]
        arrival, prices, valid = outcomes([T], states, [T, at, end+1], STOP)
        self.assertEqual(arrival[0], at)
        self.assertTrue(valid[0])
        np.testing.assert_array_equal(prices[0], [[250, 251], [252, 253]])

    def test_age_cap_and_tape_coverage_on_each_endpoint(self):
        for endpoint in (0, 1):
            for extra in (0, 1):
                times = [A, H]
                times[endpoint] -= MAX_AGE + extra
                states = [state(t) for t in (*times, H+1)]
                _, prices, valid = outcomes([T], states, [A, H], STOP)
                self.assertEqual(valid[0], not extra)
                self.assertEqual(np.isnan(prices[0, endpoint]).all(), bool(extra))
                self.assertTrue(np.isfinite(prices[0, 1-endpoint]).all())
        for missing, states in enumerate(([state(A+1), state(H)], [state(A), state(H-1)])):
            _, prices, valid = outcomes([T], states, [A, H], STOP)
            self.assertFalse(valid[0])
            self.assertTrue(np.isnan(prices[0, missing]).all())

    def test_invalid_book_does_not_fall_back_to_an_older_quote(self):
        for bad in (state(H, 250, 250), state(H, 251, 250), state(H, lots=0),
                    replace(state(H), asks=()), state(H, ask=np.inf), state(H, bid=np.nan)):
            _, prices, valid = outcomes([T], [state(A), state(H-1), bad], [A, H], STOP)
            self.assertFalse(valid[0])
            self.assertTrue(np.isnan(prices[0, 1]).all())

    def test_guards_apply_to_start_and_full_horizon(self):
        hour = US_PER_HOUR
        for t, stop, expected in ((30*U-1, hour, False), (30*U, hour, True),
                                  (T, H+60*U, False), (T, H+60*U+1, True),
                                  (hour-65_500_001, 2*hour, True),
                                  (hour-65_500_000, 2*hour, False), (hour-U, 2*hour, False)):
            times = [t+U//2, t+U//2+5*U]
            _, _, valid = outcomes([t], [state(s) for s in times], times, stop)
            self.assertEqual(valid[0], expected, (t, stop))

    def test_missing_tapes_and_bad_clocks(self):
        for states, blocks, at in (([], [A], A), ([state(A)], [], 0)):
            arrival, prices, valid = outcomes([T], states, blocks, STOP)
            self.assertEqual(arrival[0], at)
            self.assertTrue(np.isnan(prices).all())
            self.assertFalse(valid[0])
        self.assertEqual(outcomes([], [], [], STOP)[1].shape, (0, 2, 2))
        for states, blocks in (([state(H), state(A)], [A]), ([state(A)], [A, A]),
                               ([state(A)], [float(A)])):
            with self.assertRaises(ValueError):
                outcomes([T], states, blocks, STOP)
