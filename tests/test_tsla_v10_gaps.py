"""Only genuine intervening headers may restore a missing order clock."""

import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z.tsla_v10_gaps import GapBook, additions, load_interval
from lane_z.tsla_depth_data import DepthState
from lane_z.tsla_v10_trace_clock import DAY, supplement, window_bounds


class GapTests(unittest.TestCase):
    def test_wait_boundaries_and_extra_block(self):
        times = np.array([1_000, 4_000, 6_000, 9_000])
        numbers = times // 1_000
        cache = {100: (list(range(1_000, 101_000, 1000)), {})}
        base, intervals = additions(None, times, numbers, {"a": (2_000, 0), "b": (3_000, 0)}, cache, False)
        self.assertEqual(len(intervals), 1)
        self.assertEqual(base, {2: 2_000, 3: 3_000})
        more, _ = additions(None, times, numbers, {"a": (2_000, 1)}, cache, False)
        self.assertEqual(more, {**base, 5: 5_000})
        with self.assertRaises(ValueError):
            additions(None, times, numbers, {"a": (8_000, 1)}, cache, False)

    def test_headers_must_fit_both_edges(self):
        cache = {100: (list(range(1_000, 101_000, 1000)), {})}
        for left, right in (((1, 999), (4, 4000)), ((1, 1000), (4, 4001)), ((1, 1000), (4, 999))):
            with self.assertRaises(ValueError):
                load_interval(None, left, right, cache, False)
        cache[100][0][2] = 1555
        with self.assertRaises(ValueError):
            load_interval(None, (1, 1000), (4, 4000), cache, False)
        self.assertEqual(load_interval(None, (1, 1000), (2, 2000), {}, False), {})

    @patch("lane_z.tsla_v10_gaps.shard")
    def test_shard_transition(self, shard):
        shard.side_effect = [(list(range(1, 101)), {}), (list(range(101, 201)), {})]
        self.assertEqual(load_interval(None, (99, 99), (102, 102), {}, False), {100: 100, 101: 101})

    @patch("lane_z.tsla_v10_trace_clock._hour")
    def test_observed_gap_between_adjacent_heights_keeps_exact_clock(self, hour):
        start = window_bounds(DAY, "regular")[1]
        clock = start + np.array([0, 100_000, 700_000, 1_300_000])
        hour.return_value = (np.column_stack((clock, np.arange(4) + 10)), {})
        sources = [{"first_us": start, "last_us": start + 1_300_000, "file": "clock"}]
        observed, audit = supplement(Path("data"), clock, sources, False)
        self.assertEqual(audit["added_blocks"], 0)
        self.assertEqual(audit["shards"], [])
        self.assertEqual(observed.dtype, clock.dtype)
        self.assertTrue(np.array_equal(clock, observed))
        self.assertIsNone(GapBook([], [], observed, outbound_ms=250).arrival(start - 125_000))

    def test_rejected_post_never_requests_a_cancel_block(self):
        state = DepthState(250_000, 250_000, ((300.0, 100),), ((300.1, 20),))
        book = GapBook([state], [], np.array([250_000, 400_000]), outbound_ms=250)
        order = book.post(0, 1, 300.1, 100, rest_ms=500)
        self.assertEqual(order.status, "post_only_reject")
        self.assertIsNone(book.failed)
        self.assertEqual(book.post(0, 1, 300, 100, rest_ms=500).status, "unknown_book")
        self.assertEqual(book.failed, (1_500_000, 0))


if __name__ == "__main__":
    unittest.main()
