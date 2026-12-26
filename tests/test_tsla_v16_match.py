"""Incremental TSLA queue state and equivalence with the single-order replay."""

import unittest
from itertools import permutations

from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_events import MAX_AGE
from lane_z.tsla_passive import RestingOrder, _match
from lane_z.tsla_v16_match import UnknownBook, consume, post


T = 30_000_000


def book(offset=0, bids=((249.98, 30), (249.96, 40)), asks=((250.02, 20), (250.04, 10))):
    return DepthState(T + offset, T + offset + 10, bids, asks)


def trade(offset, lots, price=249.98, side=-1):
    return AggressiveTrade(T + offset, T + offset + 10, side, price, lots)


class PlacementTests(unittest.TestCase):
    def test_arrival_state_queue_and_rejections(self):
        states = [book(), book(100, bids=((249.98, 15),)), book(200)]
        self.assertEqual(post(states, T+99, 1, 249.98, 5).ahead, 30)
        self.assertEqual(post(states, T+100, 1, 249.98, 5).ahead, 15)
        self.assertEqual(post(states, T, -1, 250.04, 5).ahead, 10)
        self.assertEqual(post(states, T, -1, 250.03, 5).ahead, 0)
        self.assertEqual(post(states, T, 1, 250, 5).ahead, 0)
        self.assertIsNone(post(states, T, 1, 249.95, 5).ahead)
        self.assertIsNone(post(states, T, -1, 250.05, 5).ahead)
        self.assertIsNone(post(states, T, 1, 250.02, 5))
        self.assertIsNone(post(states, T, -1, 249.95, 5))

    def test_missing_stale_or_invalid_depth_is_unknown(self):
        self.assertIsNotNone(post([book(), book(MAX_AGE+2)], T+MAX_AGE, 1, 250, 10))
        for states, offset in (([], 0), ([book(1)], 0), ([book()], 1),
                               ([book(), book(MAX_AGE+2)], MAX_AGE+1),
                               ([book(bids=())], 0), ([book(asks=((249.95, 30),))], 0),
                               ([book(asks=((250.03, 0),))], 0),
                               ([book(bids=((249.97, 30), (249.97, 15)))], 0)):
            with self.assertRaises(UnknownBook):
                post(states, T+offset, 1, 250, 10)

    def test_invalid_args(self):
        for side, px, lots in ((1, 250, 0), (-1, 250, 1.5), (True, 250, 1), (1, 250.001, 50)):
            with self.assertRaises(ValueError):
                post([book()], T, side, px, lots)


class QueueTests(unittest.TestCase):
    def test_queue_survives_adjacent_calls_and_replenishment_loses_priority(self):
        states = [book(), book(10, bids=((249.98, 100),))]
        prints = [trade(0, 100), trade(9, 20), trade(10, 15), trade(15, 3), trade(16, 20)]
        q = post(states, T, 1, 249.98, 10)
        self.assertEqual(consume(q, prints, T-1, T+9), [])
        self.assertEqual((q.ahead, q.remaining), (10, 10))
        self.assertEqual(consume(q, prints, T+9, T+10), [(T+10, 5)])
        self.assertEqual((q.ahead, q.remaining), (0, 5))
        self.assertEqual(post(states, T+10, 1, 249.98, 5).ahead, 100)
        self.assertEqual(consume(q, prints, T+10, T+16), [(T+15, 3), (T+16, 2)])
        self.assertEqual(q.remaining, 0)
        self.assertEqual(consume(q, prints, T+16, T+20), [])

    def test_unknown_queue_never_grants_exact_price_fills(self):
        q = post([book()], T, -1, 250.05, 10)
        prints = [trade(1, 20, 250.05, 1), trade(2, 4, 250.06, 1), trade(3, 10, 250.05, 1)]
        self.assertEqual(consume(q, prints, T, T+3), [(T+2, 4)])
        self.assertEqual(q.remaining, 6)
        self.assertIsNone(q.ahead)

    def test_ties_exact_print_first_and_aggregate_same_block(self):
        tied = [trade(1, 25), trade(1, 4, 249.97), trade(1, 7, 249.96)]
        for sequence in permutations(tied):
            q = post([book()], T, 1, 249.98, 20)
            rows = list(sequence) + [trade(2, 3)]
            self.assertEqual(consume(q, rows, T, T+2), [(T+1, 11), (T+2, 3)])
            self.assertEqual((q.ahead, q.remaining), (0, 6))

    def test_two_sides_consume_only_their_own_opposing_volume(self):
        bid = post([book()], T, 1, 249.98, 10)
        ask = post([book()], T, -1, 250.02, 10)
        rows = [trade(1, 60, 249.99), trade(2, 5, 249.97), trade(3, 22, 250.02, 1)]
        self.assertEqual(consume(bid, rows, T, T+3), [(T+2, 5)])
        self.assertEqual(consume(ask, rows, T, T+3), [(T+3, 2)])

    def test_parity_with_single_interval_matcher_for_both_sides(self):
        for side, limit in ((1, 249.98), (-1, 250.02)):
            rows = [trade(i, n, round(limit - side * diff, 2), -side) for i, n, diff in (
                (0, 60, .01), (1, 8, 0), (2, 16, 0), (3, 8, .01), (3, 5, 0),
                (4, 8, 0), (5, 17, -.01), (6, 8, .01), (7, 100, .01))]
            for strict in (False, True):
                old = RestingOrder(T, side, limit, 40, T, T+7)
                _match(old, [book()], rows, MAX_AGE, strict)
                new = post([book()], T, side, limit, 40)
                fills = []
                for i in range(6):
                    fills.extend(consume(new, rows, T+i, T+i+1, through_only=strict))
                self.assertEqual(sum(n for _, n in fills), old.filled)
                self.assertEqual((fills[0][0], fills[-1][0]), (old.first_fill, old.last_fill))
                self.assertEqual(new.remaining, 40 - old.filled)
