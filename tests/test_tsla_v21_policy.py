"""Synthetic receipt-clock context and pre-entry gates in the 500 ms replay."""

import unittest
from unittest.mock import Mock

import numpy as np

from lane_z.tsla_v16_replay import QuotePlan
from lane_z.tsla_v18_value import fit
from lane_z.tsla_v20_policy import NAMES as BASE, Reentry
from lane_z.tsla_v21_model import fit as fit_exit
from lane_z.tsla_v21_policy import Entry, HIGH, MAIN, MARKET, NAMES, THIN, accept, context
from test_tsla_v11_replay import T, U, local
from test_tsla_v16_replay import replay, trade


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.grid = T + np.arange(40) * U
        self.market = np.zeros((len(self.grid), 2, len(MARKET)))
        self.recent = {t: (2, 1, 3.) for t in self.grid}
        self.base = fit(np.zeros((1, 2, len(BASE))), np.array([[[1., 0.], [1., 0.]]]), names=BASE)
        # Half of openings forced at a cost of two bps, no passive contribution.
        model = fit_exit(np.zeros((2, len(NAMES))), [0, 1], [0, 2], [0, 0])
        self.fitted = dict(features=list(NAMES), model=model)

    def policy(self, rule=MAIN, **options):
        return Entry(self.base, self.grid, self.market, self.recent, self.fitted, rule=rule, **options)

    def test_receipt_prefix_and_rolling_window(self):
        grid = T + np.array([0, 1, 2, 60, 61]) * U
        rows = [(T, T, 249., 251.), (T+U, T+U, 249.98, 250.)]
        before = context(local(*rows), T, T+130*U, grid)
        # A crossed update with an earlier venue time is still in flight at T+1s.
        after = context(local(*rows, (T+U, T+U+1, 251., 249.)), T, T+130*U, grid)
        for t in grid[:2]:
            np.testing.assert_array_equal(before[t], after[t])
        np.testing.assert_allclose(after[T], [0, 1, np.log1p(70)])
        np.testing.assert_array_equal(after[T+2*U][:2], [1, 1])
        np.testing.assert_array_equal(after[T+60*U][:2], [59, 0])
        np.testing.assert_array_equal(after[T+61*U][:2], [60, 0])

    def test_gates_use_probability_times_signed_cost(self):
        self.assertFalse(accept(MAIN, {}, (.25, 4, 1), T, 1))
        self.assertTrue(accept(MAIN, {}, (.25, 4, 1.01), T, 1))
        self.assertTrue(accept(MAIN, {}, (.25, -4, -.5), T, -1))
        cap = dict(cost_q75_bps=1)
        self.assertTrue(accept(HIGH, cap, (.25, 4, -10), T, 1))
        self.assertFalse(accept(HIGH, cap, (.5, 4, 10), T, 1))
        for rate in (0., .5, 1.):
            fitted = dict(keep_rate=rate)
            decisions = [accept(THIN, fitted, None, t, 1) for t in self.grid]
            self.assertEqual(decisions, [accept(THIN, fitted, None, t, 1) for t in self.grid])
            self.assertEqual(set(decisions), {False, True} if rate == .5 else {bool(rate)})

    def test_withhold_new_order_and_cancel_vetoed_replacement_at_500ms(self):
        policy = self.policy()
        policy.forecast = Mock(side_effect=[(.5, 2, 2)] + [(.5, 2, 0)] * 3)
        feed = local((T, T, 249.98, 250.), (T+U, T+U, 249.88, 249.90))
        path = replay(seconds=62, feed=feed, choose=policy, protect=True)
        self.assertIsNone(path["failure"])
        self.assertEqual((policy.attempted, policy.allowed), (4, 1))
        self.assertEqual(len(path["orders"]), 1)
        order, = path["orders"]
        self.assertEqual((order["side"], order["placed"], order["end"]), (1, T+500_000, T+1_500_000))
        self.assertEqual(policy.proposals[T+U, 1][1][-2:], (True, 0))
        self.assertEqual(policy.proposals[T+U, -1][1][-2:], (False, 1))

    def test_retain_at_tolerance_and_skip_already_pulled_side(self):
        policy = self.policy()
        policy.predict = Mock(return_value=np.array([[1., 0.], [-2., -1.]]))
        known = {1: (399.72, 50, T-U)}
        self.assertEqual(policy(T, 399.99, 400.01, 0, known), QuotePlan(pull=(-1,)))
        self.assertEqual(policy.attempted, 0)
        policy.predict.return_value = np.array([[1., 0.], [0., 1.]])
        self.assertEqual(policy(T+U, 399.99, 400.01, 0, known), QuotePlan(pull=(-1,)))
        (price, x, prediction, keep), = policy.proposals.values()
        self.assertEqual((price, prediction, keep), (400.40, (.5, 2., 0.), False))
        np.testing.assert_allclose(x[-6:], [2, 1, 3, 10, 0, 1])

    def test_inventory_protection_bypasses_entry_gate(self):
        policy = self.policy(record=False)
        policy.forecast = Mock(side_effect=AssertionError("scored an exit"))
        for t, side in ((T, 1), (T+U, -1)):
            self.assertEqual(policy(t, 249.98, 250., side*50, {}), QuotePlan(pull=(side,)))
        self.assertEqual((policy.attempted, policy.allowed, policy.proposals), (0, 0, None))

    def test_shadow_scores_without_changing_v20_ledger(self):
        baseline = Reentry(self.base, self.grid, self.market)
        shadow = self.policy(rule=None)
        prints = [trade(750, -1, 50), trade(3000, 1, 50)]
        expected = replay(prints, choose=baseline, protect=True)
        self.assertTrue(expected["fills"])
        self.assertEqual(replay(prints, choose=shadow, protect=True), expected)
        self.assertEqual(shadow.attempted, shadow.allowed)
        self.assertEqual(shadow.proposals[T, 1][2:], ((.5, 2., 0.), True))
