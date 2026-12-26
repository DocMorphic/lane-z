"""Synthetic V15 two-sided orders, inventory costs, queue rules and deadline checks."""

import unittest

from lane_z.data import US_PER_HOUR
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_v13_order import TimedBook
from lane_z.tsla_v15_replay import prices, run, settle
from test_tsla_v11_replay import T, U, local, state, tape


def trade(ms, side, lots, price=None, *, start=T):
    stamp = start + ms * 1000
    if price is None:
        price = 249.93 if side == -1 else 250.05
    return AggressiveTrade(stamp, stamp + 20_000, side, price, lots)


def replay(prints, *, start=T, seconds=70, delay=500, skip=0, feed=None, change=None, **options):
    source, quotes = tape(start=start, seconds=seconds)
    if change:
        change(source)
    book = TimedBook(source.states, prints, source.blocks, outbound_ms=delay, skip_blocks=skip)
    return run(book, feed if feed is not None else quotes, start, start + seconds * U, **options)


class QuoteTests(unittest.TestCase):
    def test_round_outward_and_never_undercut_visible_quotes(self):
        for bid, ask, quoted in (
            (249.98, 250, (249.94, 250.04)),      # Fractional ticks on both sides.
            (399.99, 400.01, (399.92, 400.08)),  # Exact tick boundary.
            (399.91, 400.09, (399.91, 400.09)),  # Market already wider.
        ):
            self.assertEqual(prices(bid, ask, join=False), quoted)
            self.assertEqual(prices(bid, ask, join=True), (bid, ask))

    def test_matched_lots_and_both_signs_of_inventory(self):
        for buy, sell, exit_value, unwind in (
            (250, 250, 0, 0),
            (300, 250, .05 * 399.75, -.01),
            (250, 300, .05 * 400.25, -.01),
        ):
            t = settle(399.95, 400.05, buy, sell, exit_value)
            self.assertEqual(t["matched_lots"], 250)
            self.assertEqual(t["inventory_lots"], buy - sell)
            maker = (buy * 399.95 + sell * 400.05) / 1000
            fees = maker * .00003 + exit_value * .00009
            slip = (maker + exit_value) * .00005
            self.assertAlmostEqual(t["spread_usd"], .025)
            self.assertAlmostEqual(t["unwind_usd"], unwind)
            self.assertAlmostEqual(t["gross_usd"], .025 + unwind)
            self.assertAlmostEqual(t["fees_usd"], fees)
            self.assertAlmostEqual(t["slippage_usd"], slip)
            self.assertAlmostEqual(t["net_usd"], .025 + unwind - fees - slip)
            self.assertAlmostEqual(t["net_double_usd"], .025 + unwind - fees - 2*slip)


class TwoSidedTests(unittest.TestCase):
    def test_fill_both_sides_in_either_order_without_unwind(self):
        for first in (-1, 1):
            r = replay([trade(1000, first, 800), trade(2000, -first, 800)])
            self.assertIsNone(r["failure"])
            t, = r["trades"]
            self.assertEqual((t["bid"], t["ask"]), (249.94, 250.04))
            self.assertEqual((t["buy_lots"], t["sell_lots"]), (399, 399))
            self.assertEqual(t["inventory_lots"], 0)
            self.assertEqual(t["exit_usd"], 0)
            self.assertAlmostEqual(t["spread_usd"], .0399)
            self.assertAlmostEqual(t["net_usd"], .0399 - .399 * (249.94 + 250.04) * .00008)

    def test_unmatched_position_closes_only_after_cancel_confirmation(self):
        for first in (-1, 1):
            for delay, skip in ((500, 0), (500, 1), (1000, 0), (2000, 0)):
                r = replay([trade(3000, first, 160), trade(4000, -first, 60)], delay=delay, skip=skip)
                self.assertIsNone(r["failure"])
                t, = r["trades"]
                travel = 1000 * delay + 250_000 * skip
                self.assertEqual(t["decision"], T)
                self.assertEqual(t["arrival"], T + travel)
                self.assertEqual(t["cancel_at"], T + 10_500_000 + 2 * travel)
                self.assertEqual(t["flat_at"], T + 11 * U + 3 * travel)
                self.assertEqual(t["matched_lots"], 60)
                self.assertEqual(t["inventory_lots"], -first * 100)
                self.assertAlmostEqual(t["exit_usd"], .1 * (249.98 if first == -1 else 250))
                self.assertAlmostEqual(t["unwind_usd"], .004)

    def test_arrival_cancel_and_late_print_boundaries(self):
        # Placement +0.5s, cancel request +11s, effective +11.5s.
        prints = [trade(500, -1, 90), trade(11_250, -1, 50),
                  trade(11_500, 1, 20), trade(11_750, -1, 30)]
        for ties, sold in ((False, 0), (True, 20)):
            r = replay(prints, include_cancel=ties)
            self.assertIsNone(r["failure"])
            t, = r["trades"]
            self.assertEqual((t["buy_lots"], t["sell_lots"]), (50, sold))
            self.assertEqual(t["inventory_lots"], 50 - sold)
            self.assertEqual(r["counts"]["late_filled_sides"], 1 + int(ties))
            self.assertEqual(t["cancel_at"], T + 11_500_000)

    def test_visible_queue_and_strict_trade_through(self):
        prints = [trade(1000, -1, 450, 249.98), trade(2000, -1, 200, 249.98),
                  trade(3000, 1, 500, 250), trade(4000, 1, 30, 250.01)]
        for strict, bought in ((False, 150), (True, 0)):
            r = replay(prints, join=True, through_only=strict)
            self.assertIsNone(r["failure"])
            t, = r["trades"]
            self.assertEqual((t["buy_lots"], t["sell_lots"]), (bought, 30))
            self.assertEqual((t["bid_queue"], t["ask_queue"]), (500, 500))

    def test_hidden_queue_needs_trade_through_even_when_volume_is_large(self):
        self.assertFalse(replay([trade(1000, -1, 1000, 249.94), trade(2000, 1, 1000, 250.04)])["trades"])

    def test_rejected_post_only_bid_does_not_cancel_ask(self):
        def changed_market(source):
            source.states[2] = state(T + 500_000, bid=249.91, ask=249.93)

        r = replay([trade(1000, -1, 100), trade(2000, 1, 120)], change=changed_market)
        self.assertIsNone(r["failure"])
        t, = r["trades"]
        self.assertEqual(r["counts"]["post_only_reject"], 1)
        self.assertEqual((t["buy_lots"], t["sell_lots"]), (0, 120))
        self.assertAlmostEqual(t["exit_usd"], .12 * 250)

    def test_partial_unwind_pays_fees_on_exact_turnover_across_retries(self):
        def thin(source):
            source.states[50] = state(T + 12_500_000, bid=249.97, lots=30)

        r = replay([trade(1000, -1, 150), trade(3000, 1, 50)], change=thin)
        self.assertIsNone(r["failure"])
        self.assertEqual(r["counts"]["ioc_orders"], 2)
        t, = r["trades"]
        self.assertEqual(t["flat_at"], T + 13_500_000)
        exit_value = .03 * 249.97 + .07 * 249.98
        self.assertAlmostEqual(t["exit_usd"], exit_value)
        self.assertAlmostEqual(t["fees_usd"], (.15*249.94 + .05*250.04)*.00003 + exit_value*.00009)

    def test_unknown_placement_cancellation_and_unwind_stop_the_day(self):
        for offset, reason in ((500_000, "unknown_placement"), (11_500_000, "unknown_cancel"),
                               (12_500_000, "unresolved_inventory")):
            def gap(source):
                stamp = T + offset
                source.blocks = source.blocks[(source.blocks < stamp) | (source.blocks > stamp + 500_000)]

            r = replay([trade(1000, -1, 100), trade(16_000, 1, 100)], seconds=90, change=gap)
            self.assertEqual(r["failure"], reason)
            self.assertFalse(r["trades"])

    def test_skip_future_stale_and_wide_quote(self):
        for row in ((T, T + 1, 249.98, 250), (T - U - 1, T, 249.98, 250), (T, T, 249, 250)):
            self.assertFalse(replay([trade(1000, -1, 100)], feed=local(row))["trades"])

    def test_schedule_and_time_guards(self):
        prints = [trade(1000, -1, 100), trade(16_000, -1, 100)]
        for selected, n in ((None, 1), (list(range(19)), 1), (list(range(1, 20)), 0)):
            self.assertEqual(len(replay(prints, selected=selected)["trades"]), n)
        for start in (US_PER_HOUR - 59*U, US_PER_HOUR + 29*U):
            self.assertFalse(replay([trade(1000, -1, 100, start=start)], start=start)["trades"])

    def test_two_second_delay_keeps_the_next_cycle_busy(self):
        prints = [trade(3000, -1, 100), trade(18_000, 1, 100), trade(33_000, 1, 100)]
        for delay, times in ((500, [T, T + 15*U, T + 30*U]), (2000, [T, T + 30*U])):
            r = replay(prints, seconds=100, delay=delay)
            self.assertIsNone(r["failure"])
            self.assertEqual([t["decision"] for t in r["trades"]], times)
