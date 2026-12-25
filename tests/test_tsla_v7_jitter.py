"""Variable delivery times must not leak future actions or shorten acknowledgment."""

import unittest
from unittest.mock import patch

import numpy as np

from lane_z.tsla_v7_jitter import VariableReplay, distribution
from test_tsla_blocks import replay, run
from test_tsla_events import FIRST, candidates


class VariableTests(unittest.TestCase):
    def test_seed_depends_on_clock_bin_and_repeats_across_order_sets(self):
        one = replay(candidates([0]), cls=VariableReplay, seed=7, skip_blocks=0)
        two = replay(candidates([0, 100_000, 2_000_000]), cls=VariableReplay, seed=7, skip_blocks=1)
        times = FIRST + np.arange(60) * 50_000
        delays = one.transport_us(times)
        np.testing.assert_array_equal(delays, two.transport_us(times))
        np.testing.assert_array_equal(delays[::2], two.transport_us(times[::2]))
        self.assertTrue(set(delays) <= {100_000, 250_000, 500_000})
        self.assertEqual(one.delay, 500_000)

    def test_extra_block_applies_to_entry_and_close_and_respects_wait_cap(self):
        tape = candidates([0])
        with patch("lane_z.tsla_v7_jitter.PERCENT", (100, 0, 0)):
            sim = replay(tape, cls=VariableReplay, seed=0, skip_blocks=1,
                         offsets=[0, 100_000, 210_000, 30_311_000, 30_417_000])
            result = run(sim, tape)
            self.assertEqual(result.trades[0].entry_time, FIRST + 210_000)
            self.assertEqual(result.trades[0].exit_time, FIRST + 30_417_000)
            self.assertEqual(sim.wait_ms[sim.entries[0]], 110)
            bad = replay(tape, cls=VariableReplay, seed=0, skip_blocks=1, offsets=[0, 100_000, 601_000])
            self.assertEqual(run(bad, tape).unknown_entries, 1)

    def test_incomplete_latency_paths_exclude_aggregate_scores(self):
        self.assertEqual(distribution([{"scoreable": True}, {"scoreable": False}]), {"paths": 2, "scoreable": 1})


if __name__ == "__main__":
    unittest.main()
