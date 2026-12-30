"""Synthetic V23 venue-time price and displayed-lot targets."""

import unittest
from dataclasses import replace

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_depth_data import DepthState
from lane_z.tsla_events import MAX_AGE
from lane_z.tsla_v13_order import TimedBook
from lane_z.tsla_v23_labels import HORIZONS, outcomes
from test_tsla_v11_replay import T, U, state


A = T + U // 2
STOP = T + 240*U


def touch(t, bid, ask, buy, sell):
    return DepthState(t, t+10, ((bid, buy),), ((ask, sell),))


class OutcomeTests(unittest.TestCase):
    def test_exact_axes_signed_changes_and_log_ratios_from_actual_block(self):
        at = A + 250_000
        h30, h60, h120 = (at + seconds*U for seconds in HORIZONS)
        states = [state(A), state(at), touch(at, 249.99, 250.01, 100, 200), state(at+1),
                  state(A+30*U), touch(h30-1, 250.01, 250.04, 200, 100), state(h30+1),
                  touch(h60, 249.98, 250.01, 25, 400), touch(h120, 249.99, 250.00, 100, 200)]
        moves, valid = outcomes([T], states, [T, at], STOP)
        self.assertEqual(HORIZONS, (30, 60, 120))
        self.assertEqual(moves.shape, (1, 2, 3, 2))
        self.assertEqual(valid.dtype, bool)
        np.testing.assert_array_equal(valid, [[True, True, True]])
        np.testing.assert_allclose(moves[0, :, :, 0], [[.8, -.4, 0], [1.2, 0, -.4]])
        np.testing.assert_allclose(moves[0, :, :, 1], np.log([[2, .25, 1], [.5, 2, 1]]))

    def test_v13_wait_cap_and_unbracketed_blocks(self):
        grid = T + np.arange(6) * U
        blocks = [A+1, A+U, T+3*U, T+4*U+1, A+4*U]
        states = [state(t) for t in range(T, T+130*U, U)]
        tape = TimedBook(states, [], blocks, outbound_ms=500)
        moves, valid = outcomes(grid, states, blocks, STOP)
        known = [tape.arrival(t) is not None for t in grid]
        np.testing.assert_array_equal(valid, np.repeat([known], 3, axis=0).T)
        self.assertTrue(np.isnan(moves[~np.array(known)]).all())
        self.assertTrue((moves[known] == 0).all())

    def test_stale_or_missing_endpoints_are_independent_but_base_is_required(self):
        for extra in (0, 1):
            times = [A-MAX_AGE-extra, A+30*U-MAX_AGE, A+60*U-MAX_AGE-1, A+120*U-1]
            moves, valid = outcomes([T], [state(t) for t in times], [A], STOP)
            np.testing.assert_array_equal(valid, [[not extra, False, False]])
            self.assertTrue(np.isnan(moves[0, :, 1:]).all())
            self.assertEqual(np.isnan(moves[0, :, 0]).all(), bool(extra))

    def test_bad_top_invalidates_both_sides_without_falling_back(self):
        at = A + 60*U
        for bad in (state(at, lots=0), state(at, lots=1.5), state(at, ask=np.inf),
                    state(at, 250, 250), replace(state(at), bids=())):
            states = [state(A), state(A+30*U), state(at-1), bad, state(A+120*U)]
            moves, valid = outcomes([T], states, [A], STOP)
            np.testing.assert_array_equal(valid, [[True, False, True]])
            self.assertTrue(np.isnan(moves[0, :, 1]).all())

    def test_opening_and_closing_guards(self):
        hour = US_PER_HOUR
        for t, stop, count in ((30*U-1, hour, 0), (30*U, hour, 3), (T, A+120*U, 1),
                               (T, A+120*U+1, 2), (hour-180_500_000, 2*hour, 2),
                               (hour-180_500_001, 2*hour, 3), (hour-U, 2*hour, 0)):
            at = t + U//2
            states = [state(at+h*U) for h in (0, *HORIZONS)]
            moves, valid = outcomes([t], states, [at], stop)
            np.testing.assert_array_equal(valid[0], np.arange(3) < count)
            self.assertTrue(np.isnan(moves[0, :, count:]).all())

    def test_empty_tapes_and_malformed_clocks(self):
        for states, blocks in (([], [A]), ([state(A)], [])):
            moves, valid = outcomes([T], states, blocks, STOP)
            self.assertTrue(np.isnan(moves).all())
            self.assertFalse(valid.any())
        self.assertEqual(outcomes([], [], [], STOP)[0].shape, (0, 2, 3, 2))
        for states, blocks in (([state(A), state(T)], [A]), ([state(A)], [A, A]), ([], [float(A)])):
            with self.assertRaises(ValueError):
                outcomes([T], states, blocks, STOP)
