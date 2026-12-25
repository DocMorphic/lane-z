"""Observed Hyperliquid execution-clock boundaries, order timing and accounting."""

import unittest
from dataclasses import replace

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.replay import run_interleaved
from lane_z.tsla_blocks import BlockReplay, observed_blocks
from lane_z.tsla_depth import top_quote
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_execution import execution_summary
from test_replay import START, STEP, quote
from test_tsla_depth import depth
from test_tsla_events import EXEC, FIRST, candidates, make_book, paper


def replay(tape, *, offsets=None, extra=(), prints=(), leader=None, first=FIRST,
           execution=EXEC, flat_by=None, cls=BlockReplay, **kwargs):
    states = [depth(int(t - START), [(250, 500)], [(250.01, 500)])
              for t in first + np.arange(330) * STEP]
    states = sorted(states + list(extra), key=lambda s: s.venue)
    target = make_book([top_quote(s) for s in states])
    books = {"TSLA": target, "TSLAUSDT": leader or target}
    if offsets is None:
        offsets = np.arange(330) * STEP
    return cls("2026-12-03", books, tape, first + 35_000_000, flat_by, execution,
               states, prints, blocks=first + np.asarray(offsets), **kwargs)


def run(sim, tape):
    return run_interleaved([sim.policy(tape, guarded=False)])


class BlockTests(unittest.TestCase):
    def test_clock_uses_venue_times_and_excludes_other_exchanges(self):
        rows = {k: make_book([quote(i, 100 + i)]).rows
                for i, k in enumerate(("TSLAUSDT", "TSLA", "BTC", "ETH", "MSFT", "bybit"), 1)}
        trades = [AggressiveTrade(t, 200, 1, 100.1, 1) for t in (2, 8)]
        np.testing.assert_array_equal(observed_blocks(rows, trades), [2, 3, 4, 5, 8])
        for bad in ([], [20, 10], [10, 10], [12.5]):
            with self.assertRaises(ValueError):
                replay(candidates([0]), offsets=bad)
        with self.assertRaises(ValueError):
            replay(candidates([0]), max_wait_ms=-1)

    def test_exact_timestamp_matches_v1_when_transport_ends_on_block(self):
        for delay in (500, 750):
            order = replace(EXEC, delay_ms=delay)
            tape = candidates([0, 250_000])
            sim = replay(tape, execution=order)
            self.assertEqual(run(sim, tape), run(paper(tape, execution=order), tape))
            self.assertEqual(sim.wait_ms[sim.entries[0]], 0)

    def test_post_block_repricing_and_missed_entry_wait_for_ack(self):
        tape = candidates([0, 1_119_999, 1_120_000])
        changed = depth(FIRST - START + 620_000, [(250, 500)], [(251, 500)])
        blocks = np.r_[0, 620_000, 1_620_000, 32_120_000]
        sim = replay(tape, offsets=blocks, extra=[changed])
        result = run(sim, tape)
        self.assertEqual((result.attempts, result.missed_entries), (2, 1))
        self.assertEqual(result.trades[0].decision, FIRST + 1_120_000)
        self.assertEqual(sim.wait_ms[sim.entries[0]], 120)

        class Wide(BlockReplay):
            def entry_limit(self, index, side, reference):
                return 251.0

        wide = replay(candidates([0]), offsets=[0, 620_000, 6_120_000, 31_120_000], extra=[changed], cls=Wide)
        self.assertAlmostEqual(run(wide, candidates([0])).trades[0].entry_usd, 251 * .399)

    def test_timers_start_at_match_and_reversal_waits_for_receipt(self):
        tape = candidates([0])
        entry = FIRST + 550_000
        check = entry + 5_000_000
        blocks = [0, 550_000, 6_111_000, 31_157_000]
        for lag, fixed, expected in ((0, False, 6_111_000), (1, False, 31_157_000), (1, True, 6_111_000)):
            leader = make_book([quote(entry, entry), quote(check, check + lag, 99.49, 99.51)])
            sim = replay(tape, offsets=blocks, leader=leader, fixed_exit=fixed)
            trade = run(sim, tape).trades[0]
            self.assertEqual(trade.entry_time, entry)
            self.assertEqual(trade.exit_time, FIRST + expected)

    def test_partial_exit_retries_after_delayed_block_and_ack(self):
        tape = candidates([0])
        due = FIRST + 31_164_000
        consume = AggressiveTrade(due, due + 10, -1, 250.0, 450)
        sim = replay(tape, offsets=[0, 550_000, 31_164_000, 32_250_000], prints=[consume])
        result = run(sim, tape)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(result.trades[0].exit_time, FIRST + 32_250_000)
        index = sim.exit_send_index(sim.entries[0], 1)
        attempts = list(sim.exit_attempts(index))
        self.assertEqual(sim.session.grid[attempts[1]], due + 500_000)
        self.assertLessEqual(sim.session.grid[attempts[-1]] - sim.session.grid[index], 10_000_000)

    def test_missing_local_quote_rechecks_without_sending_or_waiting_for_a_block(self):
        tape = candidates([0])
        # The local quote is invalid at +30.55s. The clock has no block at
        # +31.05s, so treating the suppressed exit as an order would fail.
        gap = depth(FIRST - START + 30_550_000, [], [])
        sim = replay(tape, offsets=[0, 550_000, 32_080_000], extra=[gap])
        result = run(sim, tape)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(result.trades[0].exit_time, FIRST + 32_080_000)
        initial = sim.exit_send_index(sim.entries[0], 1)
        first, retry, *_ = sim.exit_attempts(initial)
        self.assertFalse(sim.block_known[first])
        self.assertEqual(sim.session.grid[retry] - sim.session.grid[first], 1_000_000)

    def test_unknown_clock_disqualifies_entry_and_exit(self):
        tape = candidates([0])
        for offsets in ([0], [0, 1_000_001], [700_000, 31_200_000]):
            sim = replay(tape, offsets=offsets)
            result = run(sim, tape)
            self.assertEqual(result.unknown_entries, 1)
            self.assertFalse(execution_summary([result])["scoreable"])
            self.assertTrue(np.isnan(sim.wait_ms[sim.entries[0]]))
        sim = replay(tape, offsets=[0, 1_000_000, 32_000_001])
        result = run(sim, tape)
        self.assertEqual(result.unknown_entries, 0)
        self.assertEqual(result.unresolved_positions, 1)
        self.assertFalse(execution_summary([result])["scoreable"])

    def test_headroom_counts_both_block_waits_and_empty_signals(self):
        tape = candidates([0, 1])
        np.testing.assert_array_equal(replay(tape, flat_by=FIRST + 42_000_001).selection, [True, False])
        boundary = 3 * US_PER_HOUR - 42_000_000
        tape = replace(tape, times=np.array([boundary - 1, boundary]))
        np.testing.assert_array_equal(replay(tape, first=boundary - 1).selection, [True, False])
        empty = candidates([])
        self.assertEqual(run(replay(empty), empty).attempts, 0)


if __name__ == "__main__":
    unittest.main()
