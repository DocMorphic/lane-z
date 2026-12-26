"""Synthetic checks of mirrored order features, paired training and action selection."""

import unittest
from unittest.mock import patch

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_v18_train import examples
from lane_z.tsla_v18_value import MARKET, NAMES, PENALTY, Policy, describe, fit, select
from test_tsla_v11_replay import T, U


class QuoteValueTests(unittest.TestCase):
    def test_reflected_portfolio_swaps_feature_rows(self):
        market = np.arange(2 * len(MARKET)).reshape(2, -1)
        live = {1: (249.85, 20, T - U), -1: (250.23, 40, T - 40*U)}
        mirror = {-side: (500 - price, qty, at) for side, (price, qty, at) in live.items()}
        x = describe(market, T, 249.99, 250.01, 50, live)
        reflected = describe(market[::-1], T, 249.99, 250.01, -50, mirror)
        np.testing.assert_allclose(x, reflected[::-1])
        for name, pair in (("retain_normal", [1, 0]), ("retain_wide", [0, 1]),
                           ("remaining", [.4, .8]), ("other_remaining", [.8, .4]), ("age", [1, 30])):
            np.testing.assert_allclose(x[:, NAMES.index(name)], pair)
        with self.assertRaisesRegex(ValueError, "future"):
            describe(market, T, 249.99, 250.01, 0, {1: (249.85, 50, T + 1)})

    def test_one_signal_fit_and_recorded_choice(self):
        market = np.zeros((2, 2, len(MARKET)))
        pressure = np.array([[1., -1.], [-1., 1.]])
        market[:, :, MARKET.index("queue_pressure")] = pressure
        x = np.stack([describe(m, T, 249.99, 250.01, 0, {}) for m in market])
        y = np.stack([1 - pressure, 1 + pressure], axis=2)
        policy = Policy(fit(x, y), np.array([T, T + U]), market, record=True)
        for i, side in enumerate((1, -1)):
            t = T + i*U
            self.assertEqual(policy(t, 249.99, 250.01, 0, {}), (side,))
            expected = 1 + (y[i] - 1) / (1 + PENALTY)
            np.testing.assert_allclose(policy.log[t], [0, *expected.ravel(), side])
        with self.assertRaises(ValueError):
            fit(x, y[:, :1])

    def test_choose_only_largest_positive_improvement(self):
        for scores, expected in (([[-5, -2], [4, 5]], (1,)), ([[3, 2], [5, 5]], ()),
                                 ([[0, 1], [1, 2]], ()), ([[0, 1], [2, 4]], (-1,))):
            self.assertEqual(select(np.array(scores)), expected)

    @patch("lane_z.tsla_v18_train.outcomes")
    def test_unresolved_sibling_drops_all_actions_but_zero_fills_count(self, outcomes):
        grid = np.array([T, T + U, T + 2*U])
        samples = [(t, 249.99, 250.01, 0, {}) for t in grid.tolist()]
        market = np.zeros((3, 2, len(MARKET)))
        market[:, :, 0] = np.arange(3)[:, None]
        good = dict(normal=5, pull_bid=4, wide_bid=6, pull_ask=7, wide_ask=3)
        bad = ({**good, "wide_bid": None}, {"wide_bid": "unknown_book"})
        outcomes.side_effect = [(good, {}), bad, (dict.fromkeys(good, 0), {})]
        times, x, y, reasons = examples(samples, None, None, 2*US_PER_HOUR, grid, market)
        self.assertEqual(times, [T, T + 2*U])
        self.assertEqual(reasons, {"unknown_book": 1})
        np.testing.assert_array_equal(x[:, 0, 0], [0, 2])
        np.testing.assert_array_equal(y, [[[1, 2], [-2, -4]], [[0, 0], [0, 0]]])
        self.assertTrue(all(call.args[3] == US_PER_HOUR for call in outcomes.call_args_list))
        outcomes.side_effect = [bad]
        with self.assertRaisesRegex(ValueError, "no complete"):
            examples(samples[:1], None, None, T + 90*U, grid, market)
