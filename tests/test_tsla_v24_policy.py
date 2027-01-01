"""Synthetic V24 decision timing, inventory episodes and safety exit precedence."""

import unittest
from unittest.mock import Mock

import numpy as np

from lane_z.tsla_v10_replay import ACK
from lane_z.tsla_v16_replay import QuotePlan, STOP_LOTS
from lane_z.tsla_v24_model import fit
from lane_z.tsla_v24_policy import Exit, LATE, MAIN, MARKET, NAMES, RISK, STOP, episode
from test_tsla_v11_replay import T, U, local
from test_tsla_v16_replay import replay, trade
from test_tsla_v21_labels import COSTS, fill


def leg(side, lots, t=T-ACK):
    return fill(side, t//1000, 250., lots)


def protected(t, bid, ask, inventory, known):
    return QuotePlan(pull=(1 if inventory > 0 else -1,)) if inventory else QuotePlan()


class ExitTests(unittest.TestCase):
    def setUp(self):
        rows = np.stack((np.ones(len(MARKET)), -np.ones(len(MARKET))))
        self.market = {T+i*U: rows for i in range(20)}
        self.recent = {t: (2, 1, 3.) for t in self.market}
        # Constant 4 bp severity, 1 bp advantage and a 4 bp threshold.
        model = fit(np.zeros((1, len(NAMES))), [-4.], [-3.], ["sample"])
        self.fitted = dict(features=list(NAMES), model=model)

    def policy(self, mode=MAIN, **options):
        return Exit(self.market, self.recent, COSTS, self.fitted, mode=mode, **options)

    def test_confirmed_features_mark_at_received_cross_and_include_both_costs(self):
        for side in (1, -1):
            policy = self.policy()
            fills = [leg(side, 20, T-2*U), leg(side, 30)]
            known = {-side: (250 + side*.10, 25, T-U), side: (250 - side*.10, 20, T-U)}
            self.assertTrue(policy(T, 249.99, 250.01, side*50, known, fills))
            row = policy.log[T]
            mark = -.01/250 * 10_000 - .8 - 1.4 * (250 - side*.01)/250
            self.assertAlmostEqual(row["mark_bps"], mark)
            self.assertEqual(row["confirmed"], 2)
            x = dict(zip(NAMES, row["x"], strict=True))
            np.testing.assert_array_equal([x[k] for k in MARKET], side)
            np.testing.assert_allclose(row["x"][len(MARKET):],
                                       [2, 1, 3, 1, np.log1p(2), np.log1p(.5), mark, -mark, 1, .5, 4, 1])
            # One microsecond before the second report arrives, it cannot be included.
            with self.assertRaisesRegex(ValueError, "acknowledgment"):
                policy(T-1, 249.99, 250.01, side*50, known, fills)

    def test_main_risk_stop_and_shadow_are_distinct(self):
        for mode, forecast, bid, expected in (
                (MAIN, (4., .1), 250., True), (MAIN, (4., 0.), 250., False),
                (MAIN, (3.99, 10.), 249.90, False), (RISK, (4., -1.), 250., True),
                (RISK, (3.99, 1.), 249.90, False), (STOP, (0., -1.), 249.90, True),
                (STOP, (10., 1.), 250.10, False), (None, (10., 1.), 249.90, False)):
            with self.subTest(mode=mode, forecast=forecast):
                policy = self.policy(mode)
                policy.predict = Mock(return_value=forecast)
                self.assertEqual(policy(T, bid, bid+.02, 50, {}, [leg(1, 50)]), expected)
                self.assertEqual(policy.log[T]["fire"], expected)
                self.assertEqual(policy.log[T]["alert"], forecast[0] >= 4 and forecast[1] > 0)

    def test_delayed_exit_uses_first_alert_despite_repeated_alert_and_partial_reduction(self):
        for delay in (5, 7):
            policy = self.policy(LATE)
            policy.predict = Mock(side_effect=[(4., 1.), (5., 1.), (0., -1.)])
            fills = [leg(1, 50)]
            self.assertFalse(policy(T, 250., 250.02, 50, {}, fills))
            fills.append(leg(-1, 5, T+2*U))
            self.assertFalse(policy(T+4*U, 250., 250.02, 45, {}, fills))
            self.assertTrue(policy(T+delay*U, 250., 250.02, 45, {}, fills))
            self.assertEqual(policy.alerts, {episode(fills): T})

    def test_delayed_alert_does_not_follow_reversal_or_same_block_reopening(self):
        for later, inventory in (([leg(-1, 100, T+U)], -50),
                                 ([leg(-1, 50, T+U), leg(1, 50, T+U)], 50)):
            policy = self.policy(LATE)
            original = [leg(1, 50)]
            self.assertFalse(policy(T, 250., 250.02, 50, {}, original))
            current = original + later
            self.assertNotEqual(episode(original), episode(current))
            self.assertFalse(policy(T+5*U, 250., 250.02, inventory, {}, current))
            self.assertTrue(policy(T+10*U, 250., 250.02, inventory, {}, current))
        with self.assertRaises(ValueError):
            episode([leg(1, 50), leg(-1, 50)])

    def test_early_exit_receives_only_acknowledged_fills_and_rechecks_after_cancel(self):
        policy = self.policy()
        prints = [trade(1500, -1, 50), trade(1750, 1, 10), trade(2250, 1, 15)]
        snapshots, events = {}, []
        path = replay(prints, protect=True, choose=protected, decide_exit=policy,
                      exit_samples=snapshots, exit_events=events)
        self.assertIsNone(path["failure"])
        t = T+2*U
        self.assertEqual(list(policy.log), [t])
        self.assertEqual((policy.log[t]["confirmed"], policy.log[t]["inventory"]), (1, 50))
        self.assertEqual(snapshots[t][-1].remaining, 50)
        # Both the as-yet unreported fill and the in-flight fill reduce the aggressive close.
        self.assertEqual(events, [dict(trigger=t, requested=t+U, time=t+U+ACK,
                                       reason="early", cause="early", lots=25, side=-1)])
        self.assertEqual([f["lots"] for f in path["fills"]], [50, 10, 15, 25])

    def test_shadow_preserves_ledger_even_when_it_alerts(self):
        prints = [trade(750, -1, 50), trade(3000, 1, 50)]
        expected = replay(prints, protect=True, choose=protected)
        shadow = self.policy(None)
        self.assertEqual(replay(prints, protect=True, choose=protected, decide_exit=shadow), expected)
        self.assertTrue(shadow.log[T+2*U]["alert"])
        self.assertFalse(shadow.log[T+2*U]["fire"])

    def test_observe_triggering_quote_only_when_regular_choice_is_skipped(self):
        observe = Mock()
        policy = self.policy(on_fire=observe)
        policy.predict = Mock(side_effect=[(2., 1.), (5., 1.)])
        known = {-1: (250., 50, T)}
        self.assertFalse(policy(T, 250., 250.02, 50, {}, [leg(1, 50)]))
        self.assertTrue(policy(T+U, 250., 250.02, 50, known, [leg(1, 50)]))
        observe.assert_called_once_with(T+U, known)

    def test_safety_exits_bypass_model(self):
        wide = local((T, T, 249.98, 250.), (T+2*U, T+2*U, 249.90, 250.10))
        for reason, prints, options in (
                ("feed", [trade(750, -1, 50)], dict(feed=wide)),
                ("boundary", [trade(750, -1, 50)], dict(seconds=62)),
                ("residual", [trade(750, -1, 10)], {}),
                ("inventory", [], dict(branch=(STOP_LOTS, {}, 0)))):
            with self.subTest(reason=reason):
                callback = Mock(side_effect=AssertionError("model overrode a safety exit"))
                path = replay(prints, decide_exit=callback, protect=True, choose=protected, **options)
                self.assertIsNone(path["failure"])
                self.assertEqual(path["counts"][reason+"_exits"], 1)
                callback.assert_not_called()

    def test_training_shadow_and_invalid_specifications(self):
        shadow = Exit(self.market, self.recent, COSTS)
        self.assertFalse(shadow(T, 250., 250.02, 50, {}, [leg(1, 50)]))
        self.assertIsNone(shadow.log[T]["prediction"])
        with self.assertRaises(ValueError):
            Exit(self.market, self.recent, COSTS, mode=MAIN)
        with self.assertRaises(ValueError):
            self.policy("unknown")
        self.fitted["features"].reverse()
        with self.assertRaises(ValueError):
            self.policy()


if __name__ == "__main__":
    unittest.main()
