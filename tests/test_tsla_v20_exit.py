"""Protect a reported position while keeping the legacy 500 ms fills and guard rules."""

import json
import unittest

from lane_z.tsla_v16_replay import QuotePlan, SIZE
from test_tsla_v11_replay import T, U, local, state
from test_tsla_v16_replay import orders, replay, trade


def exit_plan(t, bid, ask, inventory, known):
    return QuotePlan(pull=(1 if inventory > 0 else -1,)) if inventory else QuotePlan()


class ProtectionTests(unittest.TestCase):
    def protected(self, prints, **kwargs):
        result = replay(prints, protect=True, choose=kwargs.pop("choose", exit_plan), **kwargs)
        self.assertIsNone(result["failure"])
        self.assertEqual(sum(f["side"] * f["lots"] for f in result["fills"]), 0)
        self.assertEqual(sum(o["filled"] for o in result["orders"]),
                         sum(f["lots"] for f in result["fills"] if f["maker"]))
        return result

    def test_partial_position_replaces_oversized_quote_and_cannot_reverse(self):
        for side in (1, -1):
            r = self.protected([trade(750, -side, 45), trade(2750, side, 3), trade(4750, side, 80)])
            bid, = [o for o in orders(r, side) if o["filled"]]
            old, reduced = orders(r, -side)[:2]
            # The +750 ms fill becomes actionable only at +2s. Both old quotes then cancel.
            self.assertEqual(bid["end"], T + 2_500_000)
            self.assertEqual((old["end"], reduced["placed"]), (T + 2_500_000,) * 2)
            self.assertEqual((reduced["size"], reduced["filled"], reduced["end"]), (45, 45, T + 4_750_000))
            self.assertEqual([f["lots"] for f in r["fills"]], [45, 3, 42])
            self.assertTrue(all(f["maker"] for f in r["fills"]))
            self.assertNotIn("size", old)
            # Once flat and acknowledged, a fresh full-size quote is allowed.
            self.assertEqual(orders(r, side)[1]["placed"], T + 6_500_000)
            self.assertNotIn("size", orders(r, side)[1])

    def test_existing_safe_order_keeps_priority_until_price_moves(self):
        prices = [(249.98, 250)] * 4 + [(250.08, 250.10)] * 77
        feed = local(*((T + i*U, T + i*U, *price) for i, price in enumerate(prices)))
        r = self.protected([trade(750, -1, SIZE), trade(2750, 1, 5)], feed=feed)
        old, revised = orders(r, -1)
        self.assertEqual((old["placed"], old["end"], old["filled"]), (T + 500_000, T + 4_500_000, 5))
        self.assertEqual((revised["placed"], revised["size"], revised["filled"]), (old["end"], 45, 0))

    def test_unreported_or_in_flight_fill_rejects_stale_size_then_retries(self):
        for ms in (1750, 2250):
            for separate in (False, True):
                r = self.protected([trade(750, -1, 45), trade(ms, 1, 3), trade(4750, 1, 50)],
                                   separate=separate)
                self.assertEqual((r["counts"]["protection_rejects"], r["counts"]["rejected"]), (1, 1))
                old, revised = orders(r, -1)[:2]
                self.assertEqual(old["filled"], 3)
                # No resized order at the first replacement block. The next check sends 42 lots.
                self.assertEqual((revised["placed"], revised["size"]),
                                 (T + 3_500_000 + int(separate)*U, 42))
                self.assertEqual([f["lots"] for f in r["fills"]], [45, 3, 42])

    def test_late_fill_on_adding_side_cannot_upsize_requested_exit(self):
        r = self.protected([trade(750, -1, 45), trade(2250, -1, 5), trade(2750, 1, 50)])
        self.assertEqual(orders(r, -1)[1]["size"], 45)
        self.assertEqual([f["lots"] for f in r["fills"]], [45, 5, 45, 5])
        self.assertEqual(r["counts"]["pull_late_lots"], 5)
        self.assertEqual(r["counts"]["residual_exits"], 1)

    def test_old_order_can_flip_before_cancel_but_replacement_is_rejected(self):
        for side in (1, -1):
            r = self.protected([trade(750, -side, 45), trade(2250, side, 50)])
            self.assertEqual(r["counts"]["protection_rejects"], 1)
            self.assertEqual(r["counts"]["residual_exits"], 1)
            self.assertEqual([(f["side"], f["lots"]) for f in r["fills"]],
                             [(side, 45), (-side, 50), (side, 5)])
            self.assertFalse(any(o["placed"] == T + 2_500_000 for o in r["orders"]))

    def test_wide_bid_alone_drops_below_minimum_no_smaller_order_submitted(self):
        def reprice(source):
            source.states = [state(s.venue, bid=244.10, ask=244.12) for s in source.states]

        def widen_once(t, bid, ask, inventory, known):
            if t == T + 2*U:
                return QuotePlan(pull=(-1,), widen=(1,))
            return exit_plan(t, bid, ask, inventory, known)

        # 41 lots at the normal bid reach $10.004, but only $9.99867 at the wider bid.
        feed = local(*((T + i*U, T + i*U, 244.10, 244.12) for i in range(81)))
        r = self.protected([trade(750, 1, 41, 244.50)], change=reprice, feed=feed, choose=widen_once)
        self.assertEqual(r["counts"]["protection_rejects"], 1)
        self.assertNotIn("residual_exits", r["counts"])
        second = orders(r, 1)[1]
        self.assertEqual((second["placed"], second["price"], second["size"]), (T + 3_500_000, 244, 41))

    def test_tiny_residual_cancels_then_closes_actual_remainder_without_forecast(self):
        def observe(t, bid, ask, inventory, known):
            self.assertEqual(inventory, 0)
            return QuotePlan()

        for side in (1, -1):
            r = self.protected([trade(750, -side, 40), trade(2250, side, 15)], choose=observe)
            self.assertEqual(r["counts"]["residual_exits"], 1)
            close = r["fills"][-1]
            self.assertEqual((close["maker"], close["lots"], close["time"]), (False, 25, T + 3_500_000))
            for s in (1, -1):
                self.assertEqual(orders(r, s)[0]["end"], T + 2_500_000)

    def test_wide_targets_are_honored_and_size_recorded_on_partial_retirement(self):
        def widen(t, bid, ask, inventory, known):
            return QuotePlan(pull=(1,), widen=(-1,)) if inventory else QuotePlan()

        r = self.protected([trade(750, -1, 45), trade(2750, 1, 10)], choose=widen)
        exit_order = orders(r, -1)[1]
        self.assertEqual((exit_order["size"], exit_order["filled"], exit_order["price"]), (45, 10, 250.23))
        self.assertEqual(r["counts"]["residual_exits"], 1)
        self.assertEqual(r["fills"][-1]["lots"], 35)

    def test_boundary_precedes_residual_and_protection_is_opt_in(self):
        prints = [trade(19_250, -1, 30)]
        result = self.protected(prints)
        self.assertEqual(result["counts"]["boundary_exits"], 1)
        self.assertNotIn("residual_exits", result["counts"])
        self.assertEqual(result, replay(prints, choose=exit_plan))
        legacy = replay([trade(750, -1, 45), trade(2750, 1, 50)], choose=exit_plan)
        self.assertEqual(legacy["fills"][1]["lots"], 50)
        self.assertNotIn("protected_checks", legacy["counts"])

    def test_protection_requires_pulling_only_the_adding_side(self):
        for plan in (QuotePlan(), QuotePlan(pull=(-1,)), QuotePlan(pull=(1, -1))):
            def wrong(t, bid, ask, inventory, known):
                return plan if inventory else QuotePlan()
            with self.assertRaisesRegex(ValueError, "protected inventory"):
                replay([trade(750, -1, 50)], choose=wrong, protect=True)


class ExitTraceTests(unittest.TestCase):
    def trace(self, prints=(), **kwargs):
        events = []
        result = replay(prints, exit_events=events, **kwargs)
        self.assertEqual(result, replay(prints, **kwargs))
        self.assertEqual(json.loads(json.dumps(events)), events)
        self.assertEqual([(e["time"], e["lots"], e["side"]) for e in events],
                         [(f["time"], f["lots"], f["side"]) for f in result["fills"] if not f["maker"]])
        return events

    def test_feed_cause_uses_trigger_quote_before_recovery(self):
        for cause, quote in (("spread", (249.5, 250)), ("invalid", (250, 250))):
            feed = local((T, T, 249.98, 250), (T + 2*U, T + 2*U, *quote),
                         (T + 3*U, T + 3*U, 249.98, 250))
            event, = self.trace([trade(750, -1, 45), trade(2250, 1, 5)], feed=feed)
            self.assertEqual(event, dict(trigger=T + 2*U, requested=T + 3*U, time=T + 3_500_000,
                                         reason="feed", cause=cause, lots=40, side=-1))

    def test_stale_wait_and_no_initial_receipt(self):
        feed = local((T, T, 249.98, 250), (T + 7*U, T + 7*U, 249.98, 250))
        event, = self.trace([trade(750, 1, 50)], feed=feed)
        self.assertEqual(event, dict(trigger=T + 3*U, requested=T + 4*U, time=T + 7_500_000,
                                     reason="feed", cause="stale", lots=50, side=1))
        # The first available row is already old, but wasn't received at the trigger.
        feed = local((T - 3*U, T + U, 249.98, 250), (T + 2*U, T + 2*U, 249.98, 250))
        event, = self.trace(feed=feed, branch=(15, {}, 0))
        self.assertEqual((event["trigger"], event["requested"], event["cause"]), (T, T, "invalid"))

    def test_non_feed_and_unsuccessful_closes(self):
        events = self.trace([trade(750, 1, 20), trade(19_250, 1, 30)], choose=exit_plan, protect=True)
        self.assertEqual([(e["reason"], e["cause"]) for e in events],
                         [("residual", "residual"), ("boundary", "boundary")])
        self.assertFalse(self.trace([trade(750, -1, 50)], feed=local((T, T, 249.98, 250))))
        self.assertFalse(self.trace([trade(750, -1, 50), trade(1250, 1, 50)]))
