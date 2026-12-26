"""Slow travel, delayed book refresh and block gap checks on synthetic tapes."""

import unittest

import numpy as np

from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_v11 import summary
from lane_z.tsla_v13_order import DELAYS, TimedBook
from test_tsla_v11_replay import T, U, simulate, state, tape


def book(offsets, blocks, *, delay=500, refresh=True, skip=0, prints=()):
    return TimedBook([state(T + offset) for offset in offsets], prints, T + np.array(blocks),
                     outbound_ms=delay, refresh=refresh, skip_blocks=skip)


class TimedBookTests(unittest.TestCase):
    def test_exact_arrivals_and_total_wait_with_skipped_block(self):
        for delay in DELAYS:
            dt = delay * 1000
            for refresh in (False, True):
                sim = book([0, dt, dt + U], [0, dt, dt + U], delay=delay, refresh=refresh)
                self.assertEqual(sim.arrival(np.int64(T)), T + dt)
            for extra in (0, 1):
                sim = book([0], [0, dt + 100_000, dt + 500_000 + extra],
                           delay=delay, refresh=False, skip=1)
                if extra:
                    self.assertIsNone(sim.arrival(T))
                    self.assertEqual(sim.failed, (T + dt, 1))
                else:
                    self.assertEqual(sim.arrival(T), T + dt + 500_000)

    def test_refresh_wait_and_second_block_have_independent_caps(self):
        # First opportunity at 1 s, first update at 2 s, next block at 2.5 s.
        sim = book([0, 999_999, 2*U, 3*U], [0, 500_000, U, 2_500_000, 3*U], skip=1)
        self.assertEqual(sim.arrival(T), T + 2_500_000)
        self.assertIsNone(sim.failed)
        self.assertFalse(sim.missing_refresh)
        # Second block search starts at the update, without another skip.
        sim = book([0, 2*U, 3*U], [0, 500_000, U, 2_500_001, 3*U], skip=1)
        self.assertIsNone(sim.arrival(T))
        self.assertEqual(sim.failed, (T + 2*U, 0))
        self.assertFalse(sim.missing_refresh)
        for offsets in ([0], [0, 2_000_001, 3*U]):
            sim = book(offsets, [0, U, 2_000_001, 3*U])
            self.assertIsNone(sim.arrival(T))
            self.assertIsNone(sim.failed)
            self.assertTrue(sim.missing_refresh)

    def test_unbracketed_block_is_unknown_and_never_repaired(self):
        sim = book([0, 3*U], [500_001, 2*U])
        self.assertIsNone(sim.arrival(T))
        self.assertIsNone(sim.failed)
        self.assertIsNone(sim.arrival(T + 2*U))
        self.assertIsNone(sim.failed)
        self.assertFalse(sim.missing_refresh)

    def test_refresh_moves_both_matches_without_moving_order_limits(self):
        # The 500 ms order must wait for the 600 ms update and the 750 ms
        # block. The 30-second hold starts there, and the exit waits again.
        feed = tape()[1]
        sim = book([0, 600_000, 31_100_000, 31_300_000, 99*U],
                   [0, 500_000, 750_000, 31_250_000, 31_500_000, 99*U])
        result = simulate(sim, feed)
        trade, = result["trades"]
        self.assertEqual(trade["first_fill"], T + 750_000)
        self.assertEqual(trade["exit_time"], T + 31_500_000)
        sim.states[1] = state(T + 600_000, ask=251)
        self.assertEqual(simulate(sim, feed)["counts"]["entry_misses"], 1)
        sim.refresh = False
        self.assertEqual(simulate(sim, feed)["trades"][0]["entry_price"], 250)

    def test_prints_between_refresh_and_match_reduce_available_lots(self):
        raw, feed = tape()
        states = [state(T), state(T + 600_000), *raw.states[4:]]
        prints = [AggressiveTrade(T + 700_000, T + 900_000, 1, 250, 350)]
        sim = TimedBook(states, prints, raw.blocks, outbound_ms=500, refresh=True)
        trade, = simulate(sim, feed)["trades"]
        self.assertEqual(trade["entry_lots"], 150)

    def test_missing_refresh_stops_entry_or_exit_and_invalidates_totals(self):
        raw, feed = tape()
        for when, failure in ((2, "unknown_entry"), (124, "unresolved_position")):
            states = raw.states[:when] + raw.states[when+5:]
            sim = TimedBook(states, [], raw.blocks, outbound_ms=500, refresh=True)
            result = simulate(sim, feed)
            self.assertEqual(result["failure"], failure)
            self.assertTrue(sim.missing_refresh)
            self.assertIsNone(sim.failed)
            self.assertNotIn("net_usd", summary([result]))

    def test_reject_invalid_venue_times_and_configuration(self):
        for overrides in ({"delay": 250}, {"delay": 500.0}, {"skip": True}, {"skip": 2}, {"refresh": 1}):
            with self.assertRaises(ValueError):
                book([0], [0], **overrides)
        for states, blocks in (([], [0]), ([0], []), ([1, 0], [0]), ([0], [0, 0]),
                               ([0.1], [0]), ([0], [0.1]), ([0], [2, 1])):
            with self.assertRaises(ValueError):
                book(states, blocks)
        with self.assertRaises(ValueError):
            book([0], [0], prints=[state(T + U), state(T)])
        sim = book([0], [0])
        for bad in (-1, 1.1, True):
            with self.assertRaises(ValueError):
                sim.arrival(bad)
