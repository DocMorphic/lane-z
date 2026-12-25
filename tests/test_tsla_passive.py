"""Boundary, adverse fill, occupancy and accounting tests for passive V1 entries."""

import json
import unittest
from dataclasses import replace

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_depth import top_quote
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_execution import execution_summary
from lane_z.tsla_passive import passive_replay
from test_replay import START, STEP, quote
from test_tsla_depth import depth
from test_tsla_events import EXEC, FIRST, candidates, make_book


def state(offset, *, bid=250, ask=250.01, size=500):
    return depth(FIRST - START + offset, [(bid, size)], [(ask, size)])


def trade(offset, lots, *, price=250, side=-1):
    return AggressiveTrade(FIRST + offset, FIRST + offset + 10, side, price, lots)


def replay(prints=(), *, side=1, offsets=(0,), delay=500, override=None, leader=None, through_only=False,
           flat_by=None, first=FIRST):
    states = [state(t + first - FIRST) for t in range(0, 95_000_000, STEP)]
    for index, value in (override or {}).items():
        states[index] = value
    target = make_book([top_quote(s) for s in states])
    books = {"TSLA": target, "TSLAUSDT": leader or target}
    poll = candidates(offsets)
    # The unguarded V1 baseline ignores V2's extra size checks.
    poll = replace(poll, direction=side * poll.direction, times=poll.times + first - FIRST, liquid=~poll.liquid)
    result, audit = passive_replay("2026-12-01", books, poll, first + 50_000_000, flat_by,
                                   replace(EXEC, delay_ms=delay), states, prints, through_only=through_only)
    json.dumps(audit, allow_nan=False)
    return result, audit


class PassiveReplayTests(unittest.TestCase):
    def test_arrival_queue_no_cancellation_credit_and_cancel_ties(self):
        for delay in (500, 750):
            d = delay * 1_000
            prints = [
                trade(d, 1_000), trade(d + 1, 200), trade(d + STEP + 1, 299),
                trade(d + STEP + 2, 1_000, side=1), trade(2 * d, 1_000, price=250.01),
                trade(3 * d - 1, 101), trade(3 * d, 1_000, price=249.99),
            ]
            result, audit = replay(prints, delay=delay, override={d // STEP + 1: state(d + STEP, size=1)})
            order = audit["orders"][0]
            self.assertEqual(order["queue_ahead"], 500)
            self.assertEqual(order["at_price_lots"], 100)
            self.assertEqual(order["through_lots"], 0)
            self.assertEqual(result.partial_entries, 1)
            t = result.trades[0]
            self.assertEqual(t.entry_time, FIRST + 3 * d - 1)
            self.assertEqual(t.exit_time, t.entry_time + 30_000_000 + d)
            self.assertEqual(t.entry_usd, 25)
            self.assertAlmostEqual(t.fees_usd, 25 * .00012)
            self.assertAlmostEqual(t.slippage_usd, 50 * .00005)

    def test_rejection_uses_original_limit_and_acknowledgment(self):
        for side, moved in ((1, state(500_000, bid=249.99, ask=250)),
                            (-1, state(500_000, bid=250.01, ask=250.02))):
            result, audit = replay(offsets=(0, 999_999, 1_000_000, 2_999_999, 3_000_000),
                                   side=side, override={2: moved})
            self.assertEqual(result.attempts, 3)
            self.assertEqual(result.missed_entries, 3)
            self.assertEqual(audit["post_only_rejects"], 1)
            self.assertEqual(audit["orders"][0]["limit"], 250 if side > 0 else 250.01)
            decisions = [o["decision"] - FIRST for o in audit["orders"]]
            self.assertEqual(decisions, [0, 1_000_000, 3_000_000])

    def test_fills_cap_quantity_and_anchor_first_execution(self):
        prints = [trade(555_111, 510), trade(1_300_000, 800)]
        result, audit = replay(prints, offsets=(0, 55_000, 12_000_000, 31_555_110, 31_555_111))
        self.assertEqual(result.attempts, 2)
        self.assertEqual(result.partial_entries, 0)
        self.assertEqual(audit["orders"][0]["last_fill"], FIRST + 1_300_000)
        t = result.trades[0]
        self.assertEqual(t.decision, FIRST)
        self.assertEqual(t.entry_time, FIRST + 555_111)
        self.assertEqual(t.exit_time, t.entry_time + 30_500_000)
        self.assertEqual(t.size, 0.4)

    def test_through_volume_never_creates_a_full_fill_by_itself(self):
        for side, price in ((1, 250), (-1, 250.01)):
            prints = [trade(700_000, 3, price=price - side * .01, side=-side),
                      trade(700_000, 570, price=price, side=-side)]
            for strict, expected in ((False, 73), (True, 3)):
                result, audit = replay(prints, side=side, through_only=strict)
                order = audit["orders"][0]
                self.assertEqual(order["through_lots"], 3)
                t = result.trades[0]
                self.assertAlmostEqual(t.size, expected / 1_000)
                self.assertAlmostEqual(t.entry_usd, t.size * price)
                exit_value = t.entry_usd + side * t.gross_usd
                self.assertAlmostEqual(t.fees_usd, t.entry_usd * .00003 + exit_value * .00009)

    def test_unobserved_queue_requires_print_through_limit(self):
        moved = state(500_000, bid=250.01, ask=250.02)
        result, audit = replay([trade(600_000, 1_000), trade(900_000, 25, price=249.99)], override={2: moved})
        self.assertEqual(audit["unknown_queues"], 1)
        self.assertIsNone(audit["orders"][0]["queue_ahead"])
        self.assertEqual(result.trades[0].size, .025)
        self.assertEqual(result.trades[0].entry_time, FIRST + 900_000)

    def test_reversal_uses_binance_receipt_at_first_fill_plus_five_seconds(self):
        fill = FIRST + 600_000
        check = fill + 5_000_000
        for late, timer in ((0, 5), (1, 30)):
            leader = make_book([quote(fill, fill), quote(check, check + late, 99.95, 99.97)])
            result, _ = replay([trade(600_000, 900)], leader=leader)
            self.assertEqual(result.trades[0].exit_time, fill + timer * 1_000_000 + 500_000)

    def test_invalid_arrival_or_exit_prevents_scoring(self):
        for invalid, unknown, unresolved in ((2, 1, 0), (125, 0, 1)):
            empty = depth(FIRST - START + invalid * STEP, [], [])
            result, _ = replay([trade(750_000, 800)], offsets=(0, 35_000_000), override={invalid: empty})
            self.assertEqual(result.attempts, 1)
            self.assertEqual((result.unknown_entries, result.unresolved_positions), (unknown, unresolved))
            self.assertFalse(execution_summary([result])["scoreable"])

    def test_last_close_retry_can_follow_the_signal_cutoff(self):
        # The last decision can rest past the last signal. All but the final
        # IOC hit a partial quote with no replenishment credit on retries.
        offset = 49_999_999
        prints = [trade(offset + 1_499_999, 900)]
        thin = {i: state(i * STEP, size=1) for i in range(327, 367)}
        result, _ = replay(prints, offsets=(offset,), override=thin)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(result.trades[0].exit_time, FIRST + offset + 1_499_999 + 40_500_000)

    def test_funding_and_flat_guards_include_complete_resting_interval(self):
        for delay in (500, 750):
            guard = 40_000_000 + 4 * delay * 1_000
            self.assertEqual(replay(delay=delay, flat_by=FIRST + guard)[0].attempts, 0)
            self.assertEqual(replay(delay=delay, flat_by=FIRST + guard + 1)[0].attempts, 1)
            self.assertEqual(replay(delay=delay, first=3 * US_PER_HOUR - guard)[0].attempts, 0)


if __name__ == "__main__":
    unittest.main()
