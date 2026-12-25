"""Synthetic V9 checks. A local outage and a missing match have different consequences."""

import unittest
from dataclasses import replace

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_v7 import sequential
from lane_z.tsla_v7_jitter import VariableReplay
from lane_z.tsla_v9_exit import HEADROOM_MS, V9Replay
from test_replay import START, STEP, quote
from test_tsla_blocks import replay, run
from test_tsla_depth import depth
from test_tsla_events import EXEC, FIRST, candidates, make_book


def simulator(tape, *, outbound_ms=250, **kwargs):
    return replay(tape, cls=V9Replay, outbound_ms=outbound_ms, **kwargs)


def outage(tape, updates, *, recovery=True, prints=(), blocks=None):
    """The venue can keep trading while our local quote stream has a gap."""
    timeline = FIRST + np.arange(400) * STEP
    states = [depth(int(t - START), [(250., 500)], [(250.01, 500)]) for t in timeline]
    local = make_book([quote(FIRST + v, FIRST + r, 250., ask) for v, r, ask in updates])
    books = {"TSLA": local, "TSLAUSDT": make_book([quote(t, t) for t in timeline])}
    return V9Replay("2026-12-03", books, tape, FIRST + 35_000_000, None, EXEC, states, prints,
                    blocks=timeline if blocks is None else FIRST + np.array(blocks),
                    outbound_ms=250, recovery=recovery)


class ExitTests(unittest.TestCase):
    def test_control_reproduces_original_retry_and_ack_at_both_speeds(self):
        tape = candidates([0, 100_000, 7_000_000, 31_001_000])
        for ms in (250, 500):
            for extra in (0, 1):
                prior = replay(tape, cls=VariableReplay, seed=2, skip_blocks=extra, outbound=[ms])
                sim = simulator(tape, outbound_ms=ms, skip_blocks=extra, exit_rule="v1", recovery=False)
                self.assertEqual(sequential(sim, tape), sequential(prior, tape))
                self.assertEqual(sim.delay, 500_000)
                self.assertEqual(sim.exit_retry_ms, 10_000)
        for kwargs in ({"outbound_ms": 100}, {"skip_blocks": 2}, {"exit_rule": "other"},
                       {"recovery": "no"}, {"execution": replace(EXEC, delay_ms=250)}):
            with self.assertRaises(ValueError):
                simulator(tape, **kwargs)

    def test_momentum_compares_with_the_prior_checkpoint_on_both_sides(self):
        fill = FIRST + STEP
        for sign in (-1, 1):
            tape = replace(candidates([0]), direction=np.array([sign]))
            for moves, expected in (([0, 0], 5), ([0, 2, 1], 10), ([0, 2, 3, 3], 15),
                                    ([0, 1, 2, 3, 4, 5], 30)):
                prices = [100 + sign * m for m in moves]
                times = fill + np.arange(len(prices)) * 5_000_000
                leader = make_book([quote(t, t, p - .01, p + .01) for p, t in zip(prices, times)])
                sim = simulator(tape, leader=leader)
                trade = run(sim, tape).trades[0]
                self.assertEqual(trade.exit_time, fill + expected * 1_000_000 + STEP)

    def test_missing_stale_or_late_binance_data_cannot_extend_hold(self):
        tape = candidates([0])
        entry = FIRST + STEP
        due = entry + 5_000_000
        for lag, age, expected in ((0, 2_000_000, 10), (1, 2_000_000, 5), (0, 2_000_001, 5)):
            leader = make_book([quote(entry, entry), quote(due - age, due + lag, 100.99, 101.01)])
            trade = run(simulator(tape, leader=leader), tape).trades[0]
            self.assertEqual(trade.exit_time, entry + expected * 1_000_000 + STEP)
        leader = make_book([quote(entry, entry + 1), quote(due, due, 101, 102)])
        self.assertEqual(run(simulator(tape, leader=leader), tape).trades[0].exit_time, due + STEP)

    def test_outage_waits_for_first_fresh_receipt_then_closes_before_next_entry(self):
        tape = candidates([0, 20_250_000, 20_999_999, 21_000_000])
        # Ignore a stale late arrival and a valid-looking intermediate quote
        # overwritten by an invalid final update at the same local timestamp.
        updates = [(0, 0, 250.01), (3_000_000, 17_000_000, 250.01),
                   (18_000_000, 19_000_000, 250.01), (18_500_000, 19_000_000, 0.),
                   (20_000_000, 20_123_456, 250.01), (26_000_000, 26_000_000, 250.01)]
        sim = outage(tape, updates)
        first = sim.exit_send_index(sim.entries[0], 1)
        _, resumed, *_ = sim.exit_attempts(first)
        self.assertEqual(sim.session.grid[resumed], FIRST + 20_123_456)
        result, submitted = sequential(sim, tape)
        self.assertEqual(result.trades[0].exit_time, FIRST + 20_500_000)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(submitted, [(FIRST, 1), (FIRST + 21_000_000, 1)])
        self.assertEqual(len(result.trades), 2)
        old, attempted = sequential(outage(tape, updates, recovery=False), tape)
        self.assertEqual((old.unresolved_positions, len(old.trades), len(attempted)), (1, 0, 1))

    def test_partial_fill_waits_for_ack_and_does_not_reuse_consumed_lots(self):
        tape = candidates([0])
        first = FIRST + 5_500_000
        # After 100 of 399 lots trade, a refresh to 300 lots at the same
        # price has only 200 unused lots. A third close must be sent.
        extra = [depth(first - START, [(250., 100)], [(250.01, 500)]),
                 depth(first - START + 750_000, [(250., 300)], [(250.01, 500)])]
        sim = simulator(tape, extra=extra)
        due = sim.exit_send_index(sim.entries[0], 1)
        _, second, third, *_ = sim.exit_attempts(due)
        self.assertEqual(sim.session.grid[second], first + 500_000)
        result = run(sim, tape)
        self.assertEqual(result.trades[0].exit_time, first + 1_500_000)
        self.assertEqual(result.trades[0].exit_time, sim.arrival[third])

    def test_extra_block_applies_to_fast_entries_and_closes(self):
        tape = candidates([0])
        sim = simulator(tape, skip_blocks=1)
        trade = run(sim, tape).trades[0]
        self.assertEqual(trade.entry_time, FIRST + 500_000)
        self.assertEqual(trade.exit_time, FIRST + 6_000_000)
        self.assertEqual(sim.delay, 500_000)

    def test_ambiguous_sent_exit_stops_portfolio_even_if_later_quotes_are_fresh(self):
        tape = candidates([0, 8_000_000])
        updates = [(0, 0, 250.01), (5_000_000, 5_000_000, 250.01), (8_000_000, 8_000_000, 250.01)]
        sim = outage(tape, updates, blocks=[0, STEP, 6_000_001, 6_750_000, 8_250_000])
        result, orders = sequential(sim, tape)
        self.assertEqual((result.unresolved_positions, len(orders), len(result.trades)), (1, 1, 0))

    def test_recovery_deadline_is_inclusive_and_never_extends_on_a_late_update(self):
        tape = candidates([0])
        due = 5_250_000
        deadline = due + 30_000_000
        for delay, unresolved in ((0, 0), (1, 1)):
            sim = outage(tape, [(0, 0, 250.01), (deadline, deadline + delay, 250.01)])
            result = run(sim, tape)
            self.assertEqual(result.unresolved_positions, unresolved)
        no_update = outage(tape, [(0, 0, 250.01)])
        self.assertEqual(run(no_update, tape).unresolved_positions, 1)

    def test_recovery_guard_is_shared_across_policies_and_uses_worst_case_horizon(self):
        margin = HEADROOM_MS * 1000
        self.assertEqual(margin, 62_000_000)
        for rule in ("v1", "fade"):
            tape = candidates([0, 1])
            sim = simulator(tape, exit_rule=rule, flat_by=FIRST + margin + 1)
            self.assertEqual(sim.selection.tolist(), [True, False])
            before = 3 * US_PER_HOUR - margin - 1
            near = replace(tape, times=np.array([before, before + 1]))
            sim = simulator(near, first=before, exit_rule=rule)
            self.assertEqual(sim.selection.tolist(), [True, False])
            self.assertEqual(len(sim.entries), 1)
        # 330 synthetic venue states end at 82.25 s.
        sim = simulator(candidates([20_250_000, 20_250_001]))
        self.assertEqual(sim.selection.tolist(), [True, False])


if __name__ == "__main__":
    unittest.main()
