"""Synthetic V11 receipt clocks, partial depth, timer boundaries and cost checks."""

import json
import unittest

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE, US_PER_HOUR
from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_v10_order import MakerBook
from lane_z.tsla_v10_replay import LocalQuotes
from lane_z.tsla_v11_replay import HOLD_SECONDS, replay


T = 120_000_000
U = 1_000_000


def state(time, bid=249.98, ask=250, lots=500):
    return DepthState(time, time, ((bid, lots),), ((ask, lots),))


def local(*rows):
    """Each row carries venue and receipt clocks followed by the two prices."""
    q = np.array([(*r, 1, 1) for r in rows], dtype=QUOTE_DTYPE)
    return LocalQuotes(Book.observed(q))


def tape(*, states=None, prints=(), blocks=None, delay=250, skip=0, start=T, seconds=100):
    grid = start + np.arange(0, seconds * U + 1, 250_000)
    if blocks is None:
        blocks = grid
    if states is None:
        states = [state(int(t)) for t in grid]
    return MakerBook(states, prints, blocks, outbound_ms=delay, skip_blocks=skip), local(
        *((t, t, 249.98, 250) for t in grid))


def simulate(book, feed, candidates=((T, 1),), hold_s=30, **kwargs):
    kwargs.setdefault("flat_by", None)
    return replay(book, feed, candidates, hold_s=hold_s, **kwargs)


class FixedHoldTests(unittest.TestCase):
    def test_fill_anchor_includes_block_wait_for_both_legs_and_holds(self):
        for hold in HOLD_SECONDS:
            book, feed = tape(delay=500, skip=1, seconds=hold + 34)
            report = simulate(book, feed, [(np.int64(T), np.int8(1))], hold)
            self.assertIsNone(report["failure"])
            trade, = report["trades"]
            self.assertEqual(trade["first_fill"], T + 750_000)
            self.assertEqual(trade["exit_time"], T + hold * U + 1_500_000)
            self.assertEqual(trade["entry_lots"], 400)
            self.assertEqual(trade["entry_usd"], 100)
            self.assertAlmostEqual(trade["exit_price"], 249.98)
            self.assertAlmostEqual(trade["gross_usd"], -.008)
            self.assertAlmostEqual(trade["fees_usd"], 199.992 * .9 / 10_000)
            self.assertAlmostEqual(trade["slippage_usd"], 199.992 * .5 / 10_000)
            self.assertAlmostEqual(trade["net_usd"], -.008 - 199.992 * 1.4 / 10_000)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_no_future_quote_and_miss_acknowledgment(self):
        # A book change that has already occurred at the venue is invisible at T.
        # Its later receipt cannot widen the first order's limit retrospectively.
        book, _ = tape()
        book.states[1] = state(T + 250_000, bid=250.08, ask=250.10)
        feed = local((T - 500_000, T, 249.98, 250), (T, T + 1, 250.08, 250.10),
                     (T + 31 * U, T + 31 * U, 249.98, 250))
        report = simulate(book, feed, [(T, 1), (T + 749_999, 1), (T + 750_000, 1)])
        self.assertEqual(report["counts"]["entry_misses"], 1)
        self.assertEqual(report["counts"]["busy"], 1)
        self.assertEqual(report["trades"][0]["decision"], T + 750_000)
        wider = simulate(book, feed, entry_limit_bps=5)
        self.assertEqual(wider["trades"][0]["entry_price"], 250.10)

    def test_intervening_prints_exclude_snapshot_ties_and_future_trade(self):
        prints = [AggressiveTrade(T + dt, T + dt + U, 1, 250, amount) for dt, amount in
                  ((0, 1000), (250_000, 350), (250_001, 1000))]
        book, feed = tape(prints=prints)
        del book.states[1]
        report = simulate(book, feed)
        self.assertEqual(report["counts"]["entry_partial"], 1)
        self.assertEqual(report["trades"][0]["entry_lots"], 150)
        self.assertAlmostEqual(report["trades"][0]["exit_usd"], .15 * 249.98)

    def test_short_entry_consumes_multiple_bids_up_to_limit_and_uses_actual_size(self):
        book, feed = tape()
        book.states[1] = DepthState(T + 250_000, T + 500_000,
                                    ((249.98, 100), (249.95, 200), (249.90, 200)), ((250, 500),))
        book.states[122] = state(T + 30_500_000, bid=249.78, ask=249.80)
        report = simulate(book, feed, [(T, -1)])
        trade, = report["trades"]
        self.assertEqual(trade["entry_lots"], 300)
        self.assertAlmostEqual(trade["entry_price"], 249.96)
        self.assertAlmostEqual(trade["gross_usd"], .3 * (249.96 - 249.80))

    def test_occupancy_until_exit_ack_then_permit_next_submission(self):
        free = T + 31 * U
        result = simulate(*tape(), [(T, 1), (T + U, -1), (free - 1, -1), (free, -1)])
        self.assertEqual(result["counts"]["busy"], 2)
        self.assertEqual([t["decision"] for t in result["trades"]], [T, free])

    def test_partial_exit_retries_after_ack_at_new_depth(self):
        book, feed = tape()
        book.states[122] = state(T + 30_500_000, bid=249.95, lots=100)
        book.states[125] = state(T + 31_250_000, bid=249.97)
        result = simulate(book, feed)
        self.assertEqual(result["counts"]["ioc_orders"], 2)
        self.assertEqual(result["counts"]["exit_recoveries"], 1)
        self.assertEqual(result["trades"][0]["exit_time"], T + 31_250_000)
        self.assertAlmostEqual(result["trades"][0]["exit_usd"], 249.95 * .1 + 249.97 * .3)

    def test_outage_waits_for_fresh_receipt_or_invalidates_the_path(self):
        book, _ = tape()
        for delta in (0, 1):
            wake = T + 60_250_000 + delta
            feed = local((T, T, 249.98, 250), (wake - U, wake, 249.98, 250))
            result = simulate(book, feed)
            self.assertEqual(result["counts"]["stale_waits"], 1)
            if delta:
                self.assertEqual(result["failure"], "unresolved_position")
                self.assertFalse(result["trades"])
            else:
                self.assertEqual(result["counts"]["exit_recoveries"], 1)
                self.assertEqual(result["trades"][0]["exit_time"], T + 60_500_000)

    def test_unknown_venue_or_order_clock_stops_subsequent_attempts(self):
        for missing, reason in ((250_000, "unknown_entry"), (30_500_000, "unresolved_position")):
            for gap in (True, False):
                book, feed = tape()
                if gap:
                    book.blocks = book.blocks[(book.blocks < T + missing) | (book.blocks > T + missing + 500_000)]
                else:
                    book.states[missing // 250_000] = DepthState(T + missing, T + missing, (), ())
                result = simulate(book, feed, [(T, 1), (T + 35 * U, -1)])
                self.assertEqual(result["failure"], reason)
                self.assertFalse(result["trades"])
                self.assertEqual(result["counts"]["entry_orders"], 1)
                self.assertEqual(result["counts"]["entry_misses"], 0)

    def test_funding_deadline_and_tape_guards(self):
        for t in (US_PER_HOUR - 63 * U, US_PER_HOUR + 30 * U - 1):
            self.assertEqual(simulate(*tape(start=t), [(t, 1)])["counts"]["guarded"], 1)
        self.assertEqual(simulate(*tape(), flat_by=T + 63 * U)["counts"]["guarded"], 1)
        self.assertEqual(simulate(*tape(seconds=62))["counts"]["guarded"], 1)
        self.assertEqual(len(simulate(*tape(seconds=63), flat_by=T + 63 * U + 1)["trades"]), 1)

    def test_no_orders_on_wide_or_stale_quote(self):
        book, _ = tape()
        for row, key in (((T - 2 * U - 1, T, 249.98, 250), "stale_entries"),
                         ((T, T, 249, 250), "wide_spread")):
            counts = simulate(book, local(row))["counts"]
            self.assertEqual(counts[key], 1)
            self.assertEqual(counts["entry_orders"], 0)

    def test_validate_hold_side_clock_and_limit(self):
        pair = tape()
        for fields in ({"hold_s": 1}, {"entry_limit_bps": float("nan")}, {"entry_limit_bps": -1},
                       {"candidates": [(T, 0)]}, {"candidates": [(T, True)]},
                       {"candidates": [(T, 1), (T - 1, 1)]}, {"candidates": [(T, 1), (T, -1)]}):
            with self.assertRaises(ValueError):
                simulate(*pair, **fields)


if __name__ == "__main__":
    unittest.main()
