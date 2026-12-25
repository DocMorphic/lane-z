"""Symmetric latency sweep and parity with the archived 500/750 ms rules."""

import unittest
from dataclasses import replace

import numpy as np

from lane_z.data import US_PER_MS
from lane_z.tsla_blocks import BlockReplay, SweepReplay
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_v6_model import DecisionReplay
from test_tsla_blocks import replay, run
from test_tsla_depth import depth
from test_tsla_events import EXEC, FIRST, START, candidates


def sweep(tape, delay_ms, **kwargs):
    return replay(tape, execution=replace(EXEC, delay_ms=delay_ms), cls=SweepReplay, **kwargs)


class SweepTests(unittest.TestCase):
    def test_sweep_is_opt_in_and_old_clocks_match(self):
        tape = candidates([0, 100_000, 32_000_000])
        self.assertEqual(SweepReplay.transport_ms, (50, 100, 250, 500, 750))
        for cls in (BlockReplay, DecisionReplay):
            for delay in (50, 100, 250):
                with self.assertRaises(ValueError):
                    replay(tape, cls=cls, execution=replace(EXEC, delay_ms=delay))
            for delay in (500, 750):
                control = replay(tape, cls=cls, execution=replace(EXEC, delay_ms=delay))
                self.assertEqual(run(control, tape), run(sweep(tape, delay), tape))
        for bad in (0, 49, 50.5, 125, 1_000):
            with self.assertRaises(ValueError):
                sweep(tape, bad)
        with self.assertRaises(ValueError):
            replay(tape, cls=SweepReplay, execution=replace(EXEC, hold_ms=5000))

    def test_delay_plus_each_block_wait_and_ack_govern_next_order(self):
        for delay in SweepReplay.transport_ms:
            with self.subTest(delay_ms=delay):
                leg = delay * US_PER_MS
                entry = leg + 33_000
                exit_time = entry + 30_000_000 + leg + 42_000
                available = exit_time + leg
                tape = candidates([0, available - 1, available])
                blocks = [0, entry, exit_time, available + entry, available + exit_time]
                sim = sweep(tape, delay, offsets=blocks)
                result = run(sim, tape)
                self.assertEqual(result.attempts, 2)
                self.assertEqual([t.decision for t in result.trades], [FIRST, FIRST + available])
                self.assertEqual(result.trades[0].entry_time, FIRST + entry)
                self.assertEqual(result.trades[0].exit_time, FIRST + exit_time)
                self.assertEqual(sim.wait_ms[sim.entries[0]], 33)
                self.assertEqual(sim.wait_ms[sim.exit_send_index(sim.entries[0], 1)], 42)

    def test_fast_miss_waits_for_ack_before_resubmission(self):
        # The price moves outside the first limit. A new send 1 us before the
        # reply must be skipped even though the next price would be executable.
        tape = candidates([0, 111_999, 112_000])
        moved = depth(FIRST - START + 62_000, [(251, 500)], [(251.01, 500)])
        sim = sweep(tape, 50, offsets=[0, 62_000, 174_000, 5_225_000], extra=[moved], fixed_exit=True)
        result = run(sim, tape)
        self.assertEqual((result.attempts, result.missed_entries), (2, 1))
        self.assertEqual(result.trades[0].decision, FIRST + 112_000)

    def test_partial_exit_retries_at_ack_then_waits_for_next_block(self):
        tape = candidates([0])
        partial = AggressiveTrade(FIRST + 30_130_000, FIRST + 30_130_001, -1, 250., 450)
        sim = sweep(tape, 50, offsets=[0, 67_000, 30_130_000, 30_260_000], prints=[partial])
        result = run(sim, tape)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(result.trades[0].exit_time, FIRST + 30_260_000)
        attempts = sim.exit_attempts(sim.exit_send_index(sim.entries[0], 1))
        first, retry = next(attempts), next(attempts)
        self.assertEqual(sim.session.grid[first], FIRST + 30_067_000)
        self.assertEqual(sim.session.grid[retry], FIRST + 30_180_000)

    def test_deadline_uses_both_transport_legs_and_maximum_block_waits(self):
        tape = candidates([0, 1])
        for delay in SweepReplay.transport_ms:
            deadline = FIRST + (30_000 + 10_000 + 2 * (delay + 500)) * US_PER_MS
            sim = sweep(tape, delay, flat_by=deadline + 1)
            np.testing.assert_array_equal(sim.selection, [True, False])


if __name__ == "__main__":
    unittest.main()
