"""Synthetic TSLA withdrawals at 500 ms, including old orders still in flight."""

import unittest

from lane_z.tsla_v16_replay import QuotePlan
from test_tsla_v11_replay import T, U, state
from test_tsla_v16_replay import orders, replay, trade


def schedule(steps):
    def choose(t, *_):
        return steps.get((t - T) // U, QuotePlan())
    return choose


class WithdrawalTests(unittest.TestCase):
    def test_invalid_or_conflicting_quote_actions(self):
        for widen, pull in (((1,), (1,)), ((), (-1, -1)), ((0,), ()), ((), (2,))):
            with self.assertRaises(ValueError):
                QuotePlan(widen=widen, pull=pull)

    def test_no_pull_preserves_legacy_widening(self):
        prints = [trade(750, 1, 25), trade(1250, -1, 10), trade(3000, 1, 50)]
        for sides in ((), (1,), (-1,), (1, -1)):
            old = replay(prints, choose=lambda *_: sides)
            new = replay(prints, choose=lambda *_: QuotePlan(widen=sides))
            self.assertEqual(new, old)

    def test_no_orders_to_cancel_while_staying_out(self):
        r = replay([trade(750, -1, 50)], choose=lambda *_: QuotePlan(pull=(1, -1)))
        self.assertIsNone(r["failure"])
        self.assertFalse(r["orders"] or r["fills"])
        self.assertEqual((r["idle_us"], r["both_us"]), (80*U, 0))
        self.assertEqual(r["counts"]["pull_both"], 20)
        for key in ("posted", "cancel_requests", "pull_requests", "ioc_orders"):
            self.assertEqual(r["counts"].get(key, 0), 0)

    def test_unreported_and_in_flight_partial_fills(self):
        for side in (1, -1):
            withdraw = QuotePlan(pull=(side,))
            prints = [trade(ms, -side, lots) for ms, lots in
                      ((750, 10), (1250, 20), (1500, 10), (1750, 50), (3250, 50))]
            for include, total in ((False, 30), (True, 40)):
                r = replay(prints, choose=schedule({1: withdraw, 2: withdraw}), include_cancel=include)
                first, second = orders(r, side)
                self.assertEqual((first["filled"], first["end"]), (total, T + 1_500_000))
                self.assertEqual((second["filled"], second["placed"]), (0, T + 3_500_000))
                self.assertEqual(len(orders(r, -side)), 1)
                self.assertEqual(r["counts"]["pull_bid" if side == 1 else "pull_ask"], 2)
                self.assertEqual(r["counts"]["pull_requests"], 1)
                self.assertEqual(r["counts"]["pull_late_lots"], total - 10)
                self.assertEqual((r["both_us"], r["idle_us"]), (18*U, 60*U))
                self.assertEqual(r["ask_us" if side == 1 else "bid_us"], 2*U)
                self.assertEqual(sum(f["side"] * f["lots"] for f in r["fills"]), 0)

    def test_repost_waits_for_cancel_ack_and_joins_new_queue(self):
        def changed(source):
            # Cancel sent at +1s arrives at +1.75s, acknowledged after the +2s check.
            source.blocks = source.blocks[source.blocks != T + 1_500_000]
            for i in (2, 14):
                source.states[i] = state(T + i*250_000, bid=249.86, lots=30)

        prints = [trade(750, -1, 25, 249.86), trade(3750, -1, 10, 249.86),
                  trade(4250, -1, 25, 249.86)]
        r = replay(prints, choose=schedule({1: QuotePlan(pull=(1,))}), change=changed)
        first, second = orders(r, 1)
        self.assertEqual((first["end"], second["placed"]), (T + 1_750_000, T + 3_500_000))
        self.assertEqual((first["filled"], second["filled"]), (0, 5))
        self.assertEqual(r["fills"][0]["time"], T + 4_250_000)

    def test_other_side_can_widen_during_pull_without_counting_its_late_fill(self):
        plan = QuotePlan(widen=(-1,), pull=(1,))
        r = replay([trade(1250, 1, 25)], choose=schedule({1: plan}))
        self.assertEqual(orders(r, -1)[1]["price"], 250.25)
        self.assertEqual(orders(r, 1)[1]["placed"], T + 2_500_000)
        self.assertEqual(r["counts"]["late_fill_lots"], 25)
        self.assertEqual(r["counts"].get("pull_late_lots", 0), 0)

    def test_withdrawing_both_does_not_close_inventory_until_guard(self):
        r = replay([trade(1250, -1, 30)],
                   choose=lambda t, *_: QuotePlan(pull=(1, -1) if t > T else ()))
        self.assertEqual(r["counts"]["pull_requests"], 2)
        self.assertEqual(r["counts"]["boundary_exits"], 1)
        self.assertEqual((r["both_us"], r["idle_us"]), (U, 79*U))
        maker, close = r["fills"]
        self.assertTrue(maker["maker"])
        self.assertEqual((close["time"], close["side"], close["lots"], close["maker"]),
                         (T + 20_500_000, -1, 30, False))

    def test_inventory_stop_overrides_both_sides_absent(self):
        def choose(t, bid, ask, inventory, known):
            self.assertLess(abs(inventory), 200)
            return QuotePlan(pull=(1, -1) if t >= T + 7*U else ())

        r = replay([trade(ms, -1, 50) for ms in (750, 2750, 4750, 6750)], choose=choose)
        self.assertEqual(r["counts"]["inventory_exits"], 1)
        self.assertEqual(r["peak_lots"], 200)
        close = r["fills"][-1]
        self.assertEqual((close["time"], close["lots"], close["side"]), (T + 8_500_000, 200, -1))

    def test_unknown_cancel_block_withholds_coverage(self):
        def gap(source):
            blocks = source.blocks
            source.blocks = blocks[(blocks < T + 1_500_000) | (blocks > T + 2*U)]

        r = replay(change=gap, choose=schedule({1: QuotePlan(pull=(1,))}))
        self.assertEqual(r["failure"], "unknown_order")
        self.assertNotIn("both_us", r)
        self.assertNotIn("idle_us", r)
