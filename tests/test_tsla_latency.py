import unittest
from dataclasses import replace

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.replay import run_interleaved
from lane_z.tsla_depth import top_quote
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_latency import LatencyReplay, order_delays_us
from test_replay import START, STEP, quote
from test_tsla_depth import depth
from test_tsla_events import EXEC, FIRST, candidates, make_book


def replay(tape, *, seed=22, prints=(), leader=None, first=FIRST, flat_by=None, execution=EXEC):
    states = [depth(int(t - START), [(250, 500)], [(250.01, 500)])
              for t in first + np.arange(330) * STEP]
    local = make_book([top_quote(state) for state in states])
    books = {"TSLA": local, "TSLAUSDT": leader or local}
    return LatencyReplay("2026-12-03", books, tape, first + 35_000_000, flat_by,
                         execution, states, prints, seed=seed)


class LatencyTests(unittest.TestCase):
    def test_seeded_delays_are_keyed_to_send_time_across_policies(self):
        times = FIRST + np.array([0, 30_625_000, 30_625_000, 0])
        np.testing.assert_array_equal(order_delays_us(times, 22), [625_000, 750_000, 750_000, 625_000])
        one = replay(candidates([0]))
        many = replay(candidates([-771, 0, 89_000]))
        self.assertEqual(one.arrival[one.entries[0]], many.arrival[many.entries[1]])
        self.assertEqual(one.arrival[one.entries[0]], FIRST + 625_000)
        self.assertEqual(replay(candidates([0]), seed=4).arrival[0], FIRST + 750_000)
        for seed in (-1, 0.5):
            with self.assertRaises(ValueError):
                replay(candidates([]), seed=seed)
        with self.assertRaises(ValueError):
            replay(candidates([0]), execution=replace(EXEC, delay_ms=750))

    def test_entry_delay_changes_print_debits_and_miss_acknowledgment(self):
        tape = candidates([0, 1_124_999, 1_125_000])
        sweep = AggressiveTrade(FIRST + 620_000, FIRST + 660_000, 1, 251.0, 500)
        early = replay(tape, prints=[sweep], seed=0)
        self.assertEqual(run_interleaved([early.policy(tape)]).trades[0].decision, FIRST)
        late = replay(tape, prints=[sweep])
        result = run_interleaved([late.policy(tape)])
        self.assertEqual((result.attempts, result.missed_entries), (2, 1))
        self.assertEqual(result.trades[0].decision, FIRST + 1_125_000)

    def test_deadline_close_and_next_entry_wait_for_their_actual_legs(self):
        tape = candidates([0, 31_874_999, 31_875_000])
        result = run_interleaved([replay(tape).policy(tape)])
        self.assertEqual(result.attempts, 2)
        first, second = result.trades
        self.assertEqual(first.entry_time, FIRST + 625_000)
        self.assertEqual(first.exit_time, first.entry_time + 30_750_000)
        self.assertEqual(second.decision, first.exit_time + 500_000)
        self.assertAlmostEqual(first.net_usd, first.gross_usd - (2 * first.entry_usd + first.gross_usd) * .00014)

    def test_reversal_clock_starts_at_actual_entry(self):
        tape = candidates([0])
        fill = FIRST + 750_000
        check = fill + 5_000_000
        for lag, expected in ((0, 5_750_000), (1, 30_500_000)):
            leader = make_book([quote(fill, fill), quote(check, check + lag, 99.49, 99.51)])
            sim = replay(tape, seed=8, leader=leader)
            trade = run_interleaved([sim.policy(tape)]).trades[0]
            self.assertEqual(trade.exit_time - fill, expected)

    def test_exit_retry_uses_the_previous_arrival_then_ack_and_has_a_bounded_budget(self):
        tape = candidates([0])
        due = FIRST + 31_375_000
        spent = AggressiveTrade(due - 1, due + 10, -1, 249.99, 500)
        sim = replay(tape, prints=[spent])
        result = run_interleaved([sim.policy(tape)])
        self.assertEqual(result.delayed_exits, 1)
        retry = due + 500_000
        self.assertEqual(result.trades[0].exit_time, retry + order_delays_us([retry], 22)[0])
        first = sim.exit_send_index(sim.entries[0], 1)
        indices = list(sim.exit_attempts(first))
        sends = sim.session.grid[indices]
        np.testing.assert_array_equal(sends[1:], sim.arrival[indices[:-1]] + 500_000)
        self.assertLessEqual(sends[-1] - sends[0], 10_000_000)
        self.assertGreater(sim.arrival[indices[-1]] + 500_000 - sends[0], 10_000_000)

    def test_missing_local_quote_never_uses_an_unsent_orders_latency(self):
        tape = candidates([0])
        sim = replay(tape)
        first = sim.exit_send_index(sim.entries[0], 1)
        sim.session.features.mid[first] = np.nan
        indices = list(sim.exit_attempts(first))
        self.assertEqual(sim.session.grid[indices[1]] - sim.session.grid[first], 1_000_000)

    def test_worst_case_guard_is_identical_across_seeds(self):
        tape = candidates([0, 1])
        boundary = 3 * US_PER_HOUR - 41_500_000
        funding = replace(tape, times=np.array([boundary - 1, boundary]))
        for seed in (0, 4, 22):
            flat = replay(tape, seed=seed, flat_by=FIRST + 41_500_001)
            np.testing.assert_array_equal(flat.selection, [True, False])
            hourly = replay(funding, seed=seed, first=boundary - 1)
            np.testing.assert_array_equal(hourly.selection, [True, False])
            empty = candidates([])
            self.assertEqual(run_interleaved([replay(empty, seed=seed).policy(empty)]).attempts, 0)


if __name__ == "__main__":
    unittest.main()
