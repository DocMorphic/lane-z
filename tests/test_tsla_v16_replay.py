"""Synthetic full-session quote lifetimes, delayed reports and safe inventory exits."""

import unittest

from lane_z.data import US_PER_HOUR
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_v13_order import TimedBook
from lane_z.tsla_v16_replay import coverage, run, targets
from test_tsla_v11_replay import T, U, local, state, tape


def trade(ms, side, lots, price=None):
    stamp = T + 1000 * ms
    if price is None:
        price = 249.50 if side == -1 else 250.50
    return AggressiveTrade(stamp, stamp + 20_000, side, price, lots)


def replay(prints=(), *, start=T, seconds=80, delay=500, skip=0, feed=None, change=None, **options):
    source, quotes = tape(start=start, seconds=seconds)
    if change:
        change(source)
    book = TimedBook(source.states, prints, source.blocks, outbound_ms=delay, skip_blocks=skip)
    return run(book, feed or quotes, start, start + seconds * U, **options)


def orders(result, side):
    return [o for o in result["orders"] if o["side"] == side]


class SessionTests(unittest.TestCase):
    def test_outward_rounding_skew_and_no_improvement(self):
        self.assertEqual(targets(249.98, 250, 0), {1: 249.86, -1: 250.12})
        self.assertEqual(targets(249.98, 250, 25), {1: 249.85, -1: 250.11})
        self.assertEqual(targets(249.98, 250, -25), {1: 249.87, -1: 250.13})
        self.assertEqual(targets(249.98, 250, 150, False), targets(249.98, 250, 0))
        for sign in (-1, 1):
            q = targets(249.94, 250.06, sign * 250)
            self.assertEqual(q, targets(249.94, 250.06, sign * 200))
            self.assertEqual(q[-sign], 250.06 if sign == 1 else 249.94)

    def test_minimum_maker_notional(self):
        with self.assertRaisesRegex(ValueError, "minimum"):
            targets(199.99, 200.01, 0)

    def test_both_fills_in_one_block_use_worst_peak(self):
        for side in (-1, 1):
            r = replay([trade(750, -side, 50), trade(3000, 1, 50), trade(3000, -1, 50)])
            self.assertEqual(r["peak_lots"], 100)

    def test_full_lifetime_uses_exchange_clock_including_cancel_latency(self):
        for delay, skip in ((500, 0), (500, 1), (1000, 0), (2000, 0)):
            r = replay(delay=delay, skip=skip)
            self.assertIsNone(r["failure"])
            at = T + 1000 * delay + 250_000 * skip
            self.assertEqual(len(r["orders"]), 2)
            for o in r["orders"]:
                self.assertEqual((o["placed"], o["end"], o["filled"]), (at, at + 20*U, 0))
            self.assertEqual((r["both_us"], r["bid_us"], r["ask_us"], r["idle_us"]),
                             (20*U, 0, 0, 60*U))

    def test_funding_guard_included_in_denominator(self):
        r = replay(start=US_PER_HOUR, seconds=110)
        self.assertEqual((r["both_us"], r["idle_us"]), (20*U, 90*U))
        self.assertEqual(orders(r, 1)[0]["placed"], US_PER_HOUR + 30_500_000)
        with self.assertRaises(ValueError):
            replay(start=US_PER_HOUR - 40*U)

    def test_same_side_lifetimes_cannot_overlap(self):
        with self.assertRaises(ValueError):
            coverage([dict(placed=T, end=T+U, side=1),
                      dict(placed=T+1, end=T+2*U, side=1)], T, T+2*U)

    def test_exhaustion_ends_coverage_before_fill_report_and_replenishment(self):
        for side in (-1, 1):
            r = replay([trade(750, -side, 100), trade(1250, -side, 50)])
            first, second = orders(r, side)
            # At +1s the +750ms fill is still unreported. Replace at +2s.
            self.assertEqual((first["end"], second["placed"]), (T+750_000, T+2_500_000))
            self.assertEqual(second["price"], 249.84 if side == 1 else 250.14)
            self.assertEqual(len(orders(r, -side)), 1)
            self.assertEqual(r["both_us"], 18_250_000)
            self.assertEqual((r["bid_us"], r["ask_us"]),
                             (0, 1_750_000) if side == 1 else (1_750_000, 0))
            self.assertEqual((r["peak_lots"], r["idle_us"]), (50, 60*U))
            self.assertEqual([(f["maker"], f["side"], f["lots"]) for f in r["fills"]],
                             [(True, side, 50), (False, -side, 50)])

    def test_partial_fills_keep_priority_and_consume_once(self):
        r = replay([trade(500, -1, 100), trade(750, -1, 20), trade(3500, -1, 30),
                    trade(3750, 1, 50)])
        # +3.5s is exactly visible by the +4s check. The ask reports one check later.
        bid, new_bid = orders(r, 1)
        ask, new_ask = orders(r, -1)
        self.assertEqual((bid["filled"], ask["filled"]), (50, 50))
        self.assertEqual((new_bid["placed"], new_ask["placed"]), (T+4_500_000, T+5_500_000))
        self.assertEqual([f["lots"] for f in r["fills"]], [20, 30, 50])
        self.assertTrue(all(f["maker"] for f in r["fills"]))
        self.assertEqual((r["both_us"], r["bid_us"], r["ask_us"], r["idle_us"]),
                         (18*U, U, 250_000, 60_750_000))

    def test_cancel_replace_freezes_price_and_never_reuses_cancel_block(self):
        feed = local(*((T+i*U, T+i*U, 249.98, 250) if i == 0 else
                       (T+i*U, T+i*U, 250.08, 250.10) for i in range(81)))
        prints = [trade(750, -1, 15), trade(1250, -1, 15), trade(1500, -1, 100)]
        for ties, amount in ((False, 30), (True, 50)):
            for separate in (False, True):
                r = replay(prints, feed=feed, include_cancel=ties, separate=separate)
                first, second = orders(r, 1)
                self.assertEqual((first["end"], first["filled"]), (T+1_500_000, amount))
                self.assertEqual(second["placed"], T+1_500_000 + int(separate)*U)
                self.assertEqual((second["price"], second["filled"]), (249.96, 0))
                self.assertEqual(r["both_us"], (20 - int(separate))*U)
                self.assertEqual(r["peak_lots"], amount)

    def test_exact_print_queue_is_retained_and_strict_stress_disables_it(self):
        def visible(source):
            source.states[2] = state(T + 500_000, bid=249.86, lots=30)

        prints = [trade(750, -1, 25, 249.86), trade(3000, -1, 15, 249.86)]
        for strict, filled in ((False, 10), (True, 0)):
            r = replay(prints, change=visible, through_only=strict)
            bid, = orders(r, 1)
            self.assertEqual((bid["filled"], r["peak_lots"]), (filled, filled))

    def test_arrival_cross_rejects_only_one_side(self):
        def changed_market(source):
            source.states[2] = state(T + 500_000, bid=249.82, ask=249.84)

        r = replay([trade(750, -1, 50)], change=changed_market)
        self.assertEqual((r["bid_us"], r["ask_us"], r["both_us"]), (0, U, 19*U))
        self.assertEqual(orders(r, 1)[0]["placed"], T+1_500_000)
        self.assertFalse(r["fills"])

    def test_stale_and_wide_feed_cancel_then_resume(self):
        feed = local((T, T, 249.98, 250), (T+4*U, T+4*U, 249.50, 250),
                     (T+5*U, T+5*U, 249.98, 250))
        r = replay(feed=feed)
        self.assertEqual([(o["placed"], o["end"]) for o in orders(r, 1)],
                         [(T+500_000, T+3_500_000), (T+5_500_000, T+8_500_000)])
        self.assertEqual((r["both_us"], r["idle_us"]), (6*U, 74*U))

    def test_guard_closes_late_inventory_after_cancel_ack(self):
        for delay, skip in ((500, 0), (500, 1), (1000, 0), (2000, 0)):
            r = replay([trade(20_250, -1, 30)], delay=delay, skip=skip)
            self.assertIsNone(r["failure"])
            maker, close = r["fills"]
            travel = delay * 1000 + skip * 250_000
            self.assertEqual(close["time"], T+20*U+travel*2+500_000)
            self.assertEqual((close["maker"], close["lots"], close["side"]), (False, 30, -1))
            self.assertAlmostEqual(maker["usd"], .03 * 249.86)
            self.assertAlmostEqual(close["usd"], .03 * 249.98)

    def test_reported_inventory_stop_includes_in_flight_fill(self):
        # The fourth bid fills at +6.75s but is unknown when repricing at +7s.
        # The replacement can still fill during the +8s stop cancellation.
        feed = local(*((T+i*U, T+i*U, 249.98, 250) if i < 7 else
                       (T+i*U, T+i*U, 250.08, 250.10) for i in range(81)))
        r = replay([trade(ms, -1, 50) for ms in (750, 2750, 4750, 6750, 8250)], feed=feed)
        self.assertIsNone(r["failure"])
        self.assertEqual(r["peak_lots"], 250)
        close, = [f for f in r["fills"] if not f["maker"]]
        self.assertEqual((close["time"], close["side"], close["lots"]), (T+9_500_000, -1, 250))
        self.assertEqual(orders(r, 1)[-1]["placed"], T+10_500_000)

    def test_near_limit_reserves_for_old_and_replacement_order(self):
        # At +8s, 199 lots are reported, a fill on the old bid is unreported
        # and a new 50-lot bid is requested before either side can be stopped.
        rows = []
        for i in range(81):
            bid, ask = (249.98, 250) if i < 7 else (250.08, 250.10) if i == 7 else (250.18, 250.20)
            rows.append((T+i*U, T+i*U, bid, ask))
        prints = [trade(ms, -1, 50) for ms in (750, 2750, 4750)]
        prints += [trade(6750, -1, 49), trade(7750, -1, 50), trade(9250, -1, 50)]
        r = replay(prints, feed=local(*rows))
        self.assertIsNone(r["failure"])
        self.assertEqual(r["peak_lots"], 299)
        close, = [f for f in r["fills"] if not f["maker"]]
        self.assertEqual((close["time"], close["lots"]), (T+10_500_000, 299))

    def test_partial_unwind_retries_use_new_depth_and_exact_turnover(self):
        def thin(source):
            source.states[86] = state(T+21_500_000, bid=249.97, lots=20)

        r = replay([trade(2000, -1, 40)], change=thin)
        self.assertIsNone(r["failure"])
        self.assertEqual(r["counts"]["ioc_orders"], 2)
        closes = [f for f in r["fills"] if not f["maker"]]
        self.assertEqual(sum(f["lots"] for f in closes), 40)
        self.assertAlmostEqual(sum(f["usd"] for f in closes), .02 * (249.97 + 249.98))
        self.assertEqual(closes[-1]["time"], T+22_500_000)

    def test_unresolved_paths_do_not_receive_coverage(self):
        for ms in (500, 20_500, 21_500):
            def gap(source):
                stamp = T + ms * 1000
                source.blocks = source.blocks[(source.blocks < stamp) | (source.blocks > stamp + 500_000)]

            r = replay([trade(2000, -1, 20)], change=gap)
            self.assertIsNotNone(r["failure"])
            self.assertNotIn("both_us", r)
