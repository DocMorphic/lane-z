"""Synthetic V23 proposal schedules, directional forecasts and delayed quote vetoes."""

import unittest
from unittest.mock import Mock

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_v16_replay import QuotePlan
from lane_z.tsla_v18_value import fit as fit_base
from lane_z.tsla_v20_policy import MARKET, NAMES as BASE, Reentry
from lane_z.tsla_v23_model import fit
from lane_z.tsla_v23_policy import Filter, MAIN, LOCAL, NAMES, SHORT, THIN, accept, projections
from test_tsla_v11_replay import T, U, local
from test_tsla_v16_replay import replay, trade


class ProjectionTests(unittest.TestCase):
    def test_sells_swap_own_and_other_and_reverse_only_price_changes(self):
        moves = np.array([[[[1., -2.], [3., 4.], [-5., 6.]],
                           [[-7., -8.], [9., -10.], [-11., 12.]]]])
        moves.flags.writeable = False
        buy, sell = projections(np.array([T]), T+182*U, moves)[T]
        np.testing.assert_array_equal(buy, [1, -2, 3, 4, -5, 6, -7, -8, 9, -10, -11, 12])
        np.testing.assert_array_equal(sell, [7, -8, -9, -10, 11, 12, -1, -2, -3, 4, 5, 6])

    def test_require_full_horizon_before_both_hourly_and_session_guards(self):
        hour = US_PER_HOUR
        stop = hour + 600*U
        # 60s closing reserve, 120s forecast, and up to 1s to the execution block.
        grid = np.array([end-seconds*U for end in (hour, stop) for seconds in (182, 181, 180)])
        moves = np.zeros((len(grid), 2, 3, 2))
        self.assertEqual(list(projections(grid, stop, moves)), [hour-182*U, stop-182*U])
        self.assertEqual(projections(grid[-2:], stop, moves[-2:]), {})
        with self.assertRaises(ValueError):
            projections(grid, stop, moves[:, :, :2])
        with self.assertRaises(ValueError):
            projections(grid, stop, moves*np.nan)

    def test_require_positive_expected_net_and_inclusive_joint_probability(self):
        self.assertTrue(accept((.5, .5, 1.), .25))
        self.assertFalse(accept((.5, .5, 1.), .251))
        self.assertFalse(accept((.1, .9, 100.), .1))
        self.assertFalse(accept((1., 1., 0.), .25))
        self.assertFalse(accept((1., 1., -1.), .25))
        self.assertFalse(accept((0., 1., 1.), 0.))


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.grid = T + np.arange(123)*U
        self.market = np.zeros((len(self.grid), 2, len(MARKET)))
        self.recent = {t: (2, 1, 3.) for t in self.grid}
        self.base = fit_base(np.zeros((1, 2, len(BASE))), np.array([[[1., 0.], [1., 0.]]]), names=BASE)
        moves = np.arange(len(self.grid)*12, dtype=float).reshape(-1, 2, 3, 2)
        self.projected = projections(self.grid, T+183*U, moves)
        # Both models predict p(open)=p(win|open)=0.5, with opposite cash estimates.
        full = fit(np.zeros((4, len(NAMES))), [0, 0, 1, 1], [0, 0, -1, 3])
        short = fit(np.zeros((4, len(SHORT))), [0, 0, 1, 1], [0, 0, -3, 1])
        self.fitted = dict(features=list(NAMES), full=full, short=short, cutoff=.25, keep_rate=.5)

    def policy(self, mode=MAIN, **options):
        return Filter(self.base, self.grid, self.market, self.recent, self.projected,
                      self.fitted, mode=mode, **options)

    def test_full_and_short_models_receive_their_own_features(self):
        full, short = self.policy(), self.policy(LOCAL)
        short.score = Mock(wraps=short.score)
        self.assertEqual(full(T, 249.98, 250., 0, {}), QuotePlan())
        self.assertEqual(short(T, 249.98, 250., 0, {}), QuotePlan(pull=(1, -1)))
        self.assertEqual((short.attempted, short.allowed, short.proposals), (2, 0, {}))
        for i, side in enumerate((1, -1)):
            _, x, prediction, keep = full.proposals[T, side]
            self.assertTrue(keep)
            np.testing.assert_allclose(prediction, [.5, .5, 1.])
            np.testing.assert_array_equal(x[len(SHORT):], self.projected[T][i])
            np.testing.assert_array_equal(short.score.call_args_list[i].args[0], x[:len(SHORT)])

    def test_thinning_is_repeatable_and_keeps_the_same_late_entry_guard(self):
        def replay_thin():
            policy = self.policy(THIN)
            plans = [policy(t, 249.98, 250., 0, {}) for t in self.grid[:3]]
            self.assertEqual(plans[-1], QuotePlan(pull=(1, -1)))
            self.assertEqual((policy.attempted, policy.out_of_window), (4, 2))
            return plans

        self.assertEqual(replay_thin(), replay_thin())
        self.fitted["keep_rate"] = 1.
        self.assertEqual(replay_thin()[:2], [QuotePlan()]*2)
        self.fitted["keep_rate"] = 0.
        self.assertEqual(replay_thin()[:2], [QuotePlan(pull=(1, -1))]*2)

    def test_late_guard_keeps_tolerable_price_and_vetoes_only_a_replacement(self):
        for mode in (MAIN, LOCAL, THIN):
            policy = self.policy(mode)
            policy.score = Mock(side_effect=AssertionError("scored outside forecast window"))
            # At a 400 midpoint the bid is exactly 2 bp away. The ask is farther.
            known = {1: (399.72, 50, T), -1: (400.30, 50, T)}
            self.assertEqual(policy(T+2*U, 399.99, 400.01, 0, known), QuotePlan(pull=(-1,)))
            self.assertEqual((policy.attempted, policy.allowed, policy.out_of_window), (0, 0, 1))

    def test_vetoed_replacement_cancels_with_500ms_travel(self):
        policy = self.policy()
        policy.score = Mock(side_effect=[(.5, .5, 1.), (.1, .5, 1.), (.5, .5, -1.), (.1, .5, 1.)])
        feed = local((T, T, 249.98, 250.), (T+U, T+U, 249.88, 249.90))
        result = replay(seconds=183, feed=feed, choose=policy, protect=True)
        self.assertIsNone(result["failure"])
        self.assertEqual((policy.attempted, policy.allowed), (4, 1))
        self.assertEqual(list(policy.proposals), [(T, 1)])
        order, = result["orders"]
        self.assertEqual((order["side"], order["placed"], order["end"]), (1, T+500_000, T+1_500_000))

    def test_confirmed_inventory_bypasses_filter_even_after_guard(self):
        for mode in (MAIN, LOCAL, THIN):
            policy = self.policy(mode, record=False)
            policy.score = Mock(side_effect=AssertionError("scored an inventory exit"))
            for t, side in ((T, 1), (T+2*U, -1)):
                self.assertEqual(policy(t, 249.98, 250., side*50, {}), QuotePlan(pull=(side,)))
            self.assertEqual((policy.attempted, policy.out_of_window, policy.proposals), (0, 0, None))

    def test_shadow_reproduces_v20_including_out_of_window_proposals(self):
        baseline = Reentry(self.base, self.grid, self.market)
        shadow = self.policy(None)
        prints = [trade(750, -1, 50), trade(3000, 1, 50)]
        expected = replay(prints, seconds=183, choose=baseline, protect=True)
        self.assertTrue(expected["fills"])
        self.assertEqual(replay(prints, seconds=183, choose=shadow, protect=True), expected)
        self.assertEqual(shadow.attempted, shadow.allowed)
        self.assertGreater(shadow.out_of_window, 0)
        for (t, _), (_, x, prediction, keep) in shadow.proposals.items():
            self.assertEqual(len(x), len(NAMES) if t in self.projected else len(SHORT))
            self.assertEqual((prediction, keep), (None, True))


if __name__ == "__main__":
    unittest.main()
