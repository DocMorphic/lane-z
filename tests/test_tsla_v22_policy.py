"""Synthetic V22 signal timing, quote joins and delayed paper execution."""

import unittest

import numpy as np

from lane_z.tsla_v16_replay import QuotePlan
from lane_z.tsla_v18_value import fit
from lane_z.tsla_v20_policy import MARKET, NAMES, Reentry
from lane_z.tsla_v22_policy import Earlier, LATE, MAIN, ONLY, REVERSE, position
from test_tsla_v11_replay import T, U, local, state
from test_tsla_v16_replay import replay, trade


class EarlierTests(unittest.TestCase):
    def setUp(self):
        grid = T + np.arange(20) * U
        base = fit(np.zeros((1, 2, len(NAMES))), np.array([[[1., 0.], [1., 0.]]]), names=NAMES)
        self.args = base, grid, np.zeros((len(grid), 2, len(MARKET)))

    def test_neutral_reproduces_v20_including_fills(self):
        prints = [trade(750, -1, 50), trade(3000, 1, 50)]
        expected = replay(prints, choose=Reentry(*self.args), protect=True)
        self.assertTrue(expected["fills"])
        policy = Earlier(*self.args, {})
        self.assertEqual(replay(prints, choose=policy, protect=True), expected)
        self.assertFalse(policy.requested)

    def test_main_and_reverse_override_only_the_favored_side(self):
        plan = QuotePlan(widen=(1,), pull=(-1,))
        self.assertEqual(position(plan, 1, False), QuotePlan(join=(1,), pull=(-1,)))
        self.assertEqual(position(plan, -1, False), QuotePlan(join=(-1,), widen=(1,)))
        for mode, side in ((MAIN, 1), (REVERSE, -1)):
            policy = Earlier(*self.args, {T: 1}, mode)
            self.assertEqual(policy(T, 249.98, 250., 0, {}), QuotePlan(join=(side,)))
            self.assertEqual(policy.requested, {(T, side): 249.98 if side == 1 else 250.})
        for conflict in (dict(join=(1,), widen=(1,)), dict(join=(1,), pull=(1,)), dict(join=(1, 1))):
            with self.assertRaises(ValueError):
                QuotePlan(**conflict)

    def test_delay_uses_signal_exactly_five_seconds_old_and_current_touch(self):
        policy = Earlier(*self.args, {T: 1, T+5*U: -1}, LATE)
        # Sparse checks. The new sell alert at +5s is unavailable to this control until +10s.
        self.assertEqual(policy(T, 249.98, 250., 0, {}), QuotePlan())
        self.assertEqual(policy(T+4*U, 249.90, 249.92, 0, {}), QuotePlan())
        self.assertEqual(policy(T+5*U, 249.88, 249.90, 0, {}), QuotePlan(join=(1,)))
        self.assertEqual(policy(T+6*U, 249.92, 249.94, 0, {}), QuotePlan())
        self.assertEqual(policy(T+10*U, 250., 250.02, 0, {}), QuotePlan(join=(-1,)))
        self.assertEqual(policy.requested, {(T+5*U, 1): 249.88, (T+10*U, -1): 250.02})

    def test_signal_only_cancels_both_on_neutral_and_keeps_inventory_protection(self):
        policy = Earlier(*self.args, {T: -1}, ONLY)
        self.assertEqual(policy(T, 249.98, 250., 0, {}), QuotePlan(join=(-1,), pull=(1,)))
        self.assertEqual(policy(T+U, 249.98, 250., 0, {}), QuotePlan(pull=(1, -1)))
        for mode in (MAIN, REVERSE, LATE, ONLY):
            policy = Earlier(*self.args, {T-5*U: 1, T: 1, T-4*U: -1, T+U: -1}, mode)
            for t, side in ((T, 1), (T+U, -1)):
                self.assertEqual(policy(t, 249.98, 250., 50*side, {}), QuotePlan(pull=(side,)))
            self.assertFalse(policy.requested)

    def test_join_rejected_by_replay_while_holding_inventory(self):
        def unsafe(t, bid, ask, inventory, known):
            return QuotePlan(join=(1,))

        with self.assertRaisesRegex(ValueError, "flat inventory"):
            replay([trade(750, -1, 50)], choose=unsafe, protect=True)

    def test_keep_at_two_bps_then_replace_outside_tolerance(self):
        feed = local((T, T, 249.94, 249.96), (T+U, T+U, 249.99, 250.01), (T+2*U, T+2*U, 249.87, 249.89))
        policy = Earlier(*self.args, {T: 1, T+U: 1, T+2*U: 1}, ONLY)
        path = replay(seconds=63, feed=feed, choose=policy, protect=True)
        self.assertIsNone(path["failure"])
        self.assertEqual(path["counts"]["join_bid"], 3)
        self.assertEqual(policy.requested, {(T, 1): 249.94, (T+2*U, 1): 249.87})
        first, second = path["orders"]
        self.assertEqual((first["placed"], first["end"], first["price"]), (T+500_000, T+2_500_000, 249.94))
        self.assertEqual((second["placed"], second["price"]), (first["end"], 249.87))

    def test_join_queues_at_arrival_and_can_fill_during_cancellation(self):
        def at_arrival(source):
            source.states[2] = state(T+500_000, lots=30)

        for side, price in ((1, 249.98), (-1, 250.)):
            policy = Earlier(*self.args, {T: side}, ONLY)
            prints = [trade(ms, -side, lots, price) for ms, lots in
                      ((250, 100), (500, 100), (750, 20), (1250, 20))]
            path = replay(prints, seconds=62, change=at_arrival, choose=policy, protect=True)
            self.assertIsNone(path["failure"])
            order, = path["orders"]
            self.assertEqual((order["placed"], order["end"]), (T+500_000, T+1_500_000))
            self.assertEqual((order["side"], order["price"], order["filled"]), (side, price, 10))
            self.assertEqual(path["counts"]["pull_late_lots"], 10)
            self.assertEqual(path["fills"][0]["time"], T+1_250_000)

    def test_post_only_reject_at_arrival_does_not_change_requested_price(self):
        def crosses(source):
            source.states[2] = state(T+500_000, bid=249.96, ask=249.98)

        feed = local((T, T, 249.98, 250.), (T, T+1, 249.96, 249.98))
        policy = Earlier(*self.args, {T: 1}, ONLY)
        path = replay([trade(750, -1, 50)], seconds=61, feed=feed, change=crosses, choose=policy, protect=True)
        self.assertIsNone(path["failure"])
        self.assertEqual(policy.requested, {(T, 1): 249.98})
        self.assertEqual(path["counts"]["rejected"], 1)
        self.assertFalse(path["orders"] or path["fills"])

    def test_join_waits_for_observed_block_and_confirmation(self):
        def between_blocks(source):
            source.blocks = source.blocks[source.blocks != T+500_000]

        policy = Earlier(*self.args, {T: 1}, ONLY)
        path = replay(seconds=63, change=between_blocks, choose=policy, protect=True)
        self.assertIsNone(path["failure"])
        order, = path["orders"]
        # Arrival at +750 ms means the +1 s check occurs before confirmation.
        self.assertEqual((order["placed"], order["end"]), (T+750_000, T+2_500_000))


if __name__ == "__main__":
    unittest.main()
