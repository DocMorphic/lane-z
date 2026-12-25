"""Known quote, queue, inventory and cost paths for the passive spread test."""

import unittest
from collections import Counter
from dataclasses import replace

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE, US_PER_HOUR
from lane_z.tsla_cryptohft import BN_SYMBOL
from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_execution import SYMBOL
from lane_z.tsla_v10 import total
from lane_z.tsla_v10_order import MakerBook
from lane_z.tsla_v10_replay import LocalQuotes, Quote, aggressive, run, signals


START = 60_000_000
Q = Quote(START, 1, 250.01, 50, True)


def observed(*rows):
    return Book.observed(np.asarray(list(rows), dtype=QUOTE_DTYPE))


def quote(t, bid=250, ask=250.08, size=6, delay=0):
    return (t - delay, t, bid, ask, size, 10 - size)


def setup(prints, *, bid=250, ask=250.08, depth=20):
    rows = [quote(START + i * 250_000, bid, ask) for i in range(165)]
    states = [DepthState(t, t, ((bid, depth),), ((ask, depth),)) for t, *_ in rows]
    trades = [AggressiveTrade(START + dt, START + dt, side, price, lots) for dt, side, price, lots in prints]
    book = MakerBook(states, trades, np.array([r[0] for r in rows]), outbound_ms=250)
    return book, LocalQuotes(observed(*rows))


class PollTests(unittest.TestCase):
    def poll(self, *hl, start=START, bn=None, flat=None):
        books = {SYMBOL: observed(*hl)}
        if bn:
            books[BN_SYMBOL] = observed(*bn)
        return signals(books, (start, start, start + 500_000, flat), start + 60_000_000)

    def test_stronger_side_limit_lots_and_receipt(self):
        pair = [quote(START - 1_000_000), quote(START), quote(START + 1, bid=251, ask=251.08)]
        rows = self.poll(quote(START), quote(START + 1, size=4), bn=pair)
        self.assertEqual(rows, [Quote(START, 1, 250.01, 399, True),
                                Quote(START + 250_000, -1, 250.07, 399, False)])
        self.assertEqual(len(self.poll(quote(START))), 1)

    def test_sixty_percent_threshold_uses_whole_lots(self):
        for size, accepted in ((.411, True), (.410, False)):
            self.assertEqual(bool(self.poll((START, START, 250, 250.08, size, .274))), accepted)

    def test_stale_binance_endpoint_or_missing_feed_cannot_make_calm(self):
        for bn in (None, [quote(START - 1_000_000, delay=500_001), quote(START)],
                   [quote(START - 1_000_000), quote(START, delay=500_001)]):
            self.assertFalse(self.poll(quote(START), bn=bn)[0].calm)

    def test_spread_age_size_grid_and_deadlines(self):
        for row in (quote(START, ask=250.06), quote(START, ask=250.13), quote(START, size=5.8),
                    quote(START, delay=750_001), quote(START, bid=250.001), quote(START - 250_000)):
            self.assertEqual(self.poll(row), [])
        self.assertEqual(self.poll(quote(START), flat=START + 40_000_000), [])
        for t in (US_PER_HOUR + 29_999_999, US_PER_HOUR - 40_000_000):
            self.assertEqual(self.poll(quote(t), start=t), [])


class PortfolioTests(unittest.TestCase):
    def test_full_maker_exit_charges_both_legs_and_blocks_second_entry(self):
        tape = setup([(1_300_000, -1, 250, 50), (3_000_000, 1, 250.08, 70)])
        result = run(*tape, [Q, replace(Q, time=START + 5_000_000)])
        stats = total([result])
        self.assertEqual(stats["placements"], 2)
        self.assertEqual(stats["counts"]["cancels"], 2)
        self.assertEqual(stats["counts"]["entry_fills_during_cancel"], 1)
        self.assertEqual(stats["passive_closes"], 1)
        self.assertAlmostEqual(stats["net_usd"], .05 * (.07 - (250.01 + 250.08) * .8 / 10_000))
        self.assertAlmostEqual(stats["net_at_1bp_slippage_usd"], .05 * (.07 - (250.01 + 250.08) * 1.3 / 10_000))

    def test_partial_exit_then_ioc_after_confirmation(self):
        result = run(*setup([(750_000, -1, 250, 30), (3_000_000, 1, 250.08, 35)]), [Q])
        stats = total([result])
        self.assertEqual(stats["counts"]["entry_partial"], 1)
        self.assertEqual(stats["mixed_closes"], 1)
        self.assertEqual(result["trades"][0]["exit_time"], START + 5_750_000)
        self.assertAlmostEqual(stats["maker_exit_usd"], .015 * 250.08)
        self.assertAlmostEqual(stats["taker_exit_usd"], .015 * 250)
        self.assertAlmostEqual(stats["fees_usd"], (.3 * (.03 * 250.01 + .015 * 250.08) + .9 * .015 * 250) / 10_000)

    def test_short_aggressive_control_after_entry_cancel(self):
        result = run(*setup([(500_000, 1, 250.08, 15)]), [replace(Q, side=-1, price=250.07)], passive=False)
        trade = result["trades"][0]
        self.assertEqual(trade["exit_time"], START + 2_250_000)
        self.assertAlmostEqual(trade["gross_usd"], -.015 * .01)
        self.assertEqual(trade["passive_exit_lots"], 0)

    def test_stale_quote_waits_for_receipt_and_honors_hard_timeout(self):
        book, _ = setup([])
        for delay, valid in ((30_000_000, True), (30_000_001, False)):
            quotes = LocalQuotes(observed(quote(START - 2_000_001), quote(START + delay)))
            counts = Counter()
            result = aggressive(book, quotes, START, -1, 10, counts)
            self.assertEqual(counts["ioc_orders"], int(valid))
            if valid:
                self.assertEqual(result, (START + delay + 250_000, 2.5))
            else:
                self.assertIsNone(result)

    def test_partial_position_cannot_reuse_consumed_size_or_report_profit(self):
        failed = run(*setup([(500_000, -1, 250, 50)]), [Q, replace(Q, time=START + 37_000_000)])
        self.assertEqual(failed["failure"], "unresolved_position")
        self.assertEqual(failed["counts"]["entry_orders"], 1)
        self.assertNotIn("net_usd", total([failed, run(*setup([]), [Q])]))

    def test_unknown_entry_cannot_be_recorded_as_a_miss(self):
        book, local = setup([])
        book.blocks = np.array([START, START + 2_000_000])
        result = run(book, local, [Q])
        self.assertFalse(total([result])["scoreable"])
        self.assertEqual(result["failure"], "unknown_entry")


if __name__ == "__main__":
    unittest.main()
