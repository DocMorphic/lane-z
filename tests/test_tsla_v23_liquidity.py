"""Synthetic V23 ridge forecasts for displayed prices and queue sizes."""

import json
import unittest

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE
from lane_z.tsla_v10_replay import LocalQuotes
from lane_z.tsla_v17_signal import NAMES as MARKET
from lane_z.tsla_v23_liquidity import NAMES, estimate, features, predict
from test_tsla_v11_replay import T, U


class LiquidityTests(unittest.TestCase):
    def setUp(self):
        self.x = np.zeros((2, 2, len(NAMES)))
        # Market feature and log size vary independently across the four rows.
        self.x[:, :, 0] = [[-1., -1.], [1., 1.]]
        self.x[:, :, -1] = [-1., 1.]
        self.y = np.zeros((2, 2, 3, 2))
        self.y[0, :, :, 0] = [[1.3], [-1.3]]
        self.y[1, :, :, 0] = [[-5.3], [5.3]]
        self.y[:, :, :, 1] = [[-3.2], [1.2]]
        self.valid = np.ones((2, 3), dtype=bool)

    def test_own_size_is_last_received_on_each_side(self):
        quotes = np.array([(T, T, 249.98, 250., .1, .3), (T, T+1, 249.98, 250., 2., .5)], dtype=QUOTE_DTYPE)
        local = LocalQuotes(Book.observed(quotes))
        grid = np.array([T, T+U])
        market = np.zeros((2, 2, len(MARKET)))
        x = features(local, grid, market)
        self.assertEqual(NAMES[-1], "own_log_size")
        self.assertEqual(x.shape, self.x.shape)
        np.testing.assert_allclose(x[:, :, -1], np.log([[.1, .3], [2., .5]]))
        with self.assertRaises(ValueError):
            features(local, grid+3*U, market)

    def test_json_round_trip_mirrors_only_price_and_simple_uses_only_size(self):
        model = json.loads(json.dumps(estimate(self.x, self.y, self.valid), allow_nan=False))
        self.assertEqual(model["horizons"], [30, 60, 120])
        for simple in (False, True):
            actual = predict(model, self.x, simple=simple)
            self.assertEqual(actual.shape, self.y.shape)
            # Ridge divides the standardized slopes by 1.1, leaving intercepts unchanged.
            expected = np.empty_like(self.y)
            expected[:, :, :, 0] = [[-2.], [2.]] if simple else [[[1.], [-1.]], [[-5.], [5.]]]
            expected[:, :, :, 1] = [[-3.], [1.]]
            np.testing.assert_allclose(actual, expected)
            self.assertEqual(predict(model, self.x[:0], simple=simple).shape, (0, 2, 3, 2))

    def test_each_horizon_uses_only_its_valid_pairs_for_targets_and_scaling(self):
        valid = np.array([[True, False, True], [False, True, True]])
        self.y[0, :, 1] = np.nan
        self.y[1, :, 0] = np.nan
        model = estimate(self.x, self.y, valid)
        for key in ("full", "simple"):
            heads = [row[key] for row in model["models"]]
            self.assertEqual([m["pairs"] for m in heads], [1, 1, 2])
            np.testing.assert_allclose([m["intercept"] for m in heads], [[-1.3, -1.], [5.3, -1.], [2., -1.]])
        self.assertEqual([m["full"]["center"][0] for m in model["models"]], [-1., 1., 0.])
        self.assertEqual([m["full"]["ignored"][0] for m in model["models"]], [True, True, False])

    def test_target_caps_and_input_clipping_do_not_cap_predictions(self):
        self.y[:, :, :, 0] = [[220.], [180.]]
        self.y[:, :, :, 1] = [[-12.], [20.]]
        model = estimate(self.x, self.y, self.valid)
        for simple in (False, True):
            # Capped targets have opposite mirrored signs. Inputs saturate at five sigmas.
            extreme = self.x * 500
            actual = predict(model, extreme, simple=simple)
            np.testing.assert_allclose(actual[:, :, :, 0], 500/1.1)
            np.testing.assert_allclose(actual[:, 0, :, 1], -40/1.1)
            np.testing.assert_allclose(actual[:, 1, :, 1], 40/1.1)
            np.testing.assert_allclose(actual, predict(model, self.x * 5, simple=simple))

    def test_bad_training_arrays_or_missing_horizon(self):
        for mask in (self.valid[:, :2], self.valid.astype(int), np.array([[True, False, True]]*2)):
            with self.assertRaises(ValueError):
                estimate(self.x, self.y, mask)
        for bad in (self.x[:, :1], self.x[:, :, :-1], self.x * np.nan):
            with self.assertRaises(ValueError):
                estimate(bad, self.y, self.valid)
        for bad in (self.y[:1], self.y[:, :, :2], self.y * np.inf):
            with self.assertRaises(ValueError):
                estimate(self.x, bad, self.valid)

    def test_reject_incompatible_metadata_and_invalid_predictions(self):
        model = estimate(self.x, self.y, self.valid)
        for key in ("features", "columns", "horizons"):
            with self.assertRaises(ValueError):
                predict({**model, key: model[key][::-1]}, self.x)
        for bad in (self.x[:, :, :-1], self.x * np.nan):
            with self.assertRaises(ValueError):
                predict(model, bad)
        model["models"][0]["simple"]["scale"][0] = 0.
        model["models"][0]["full"]["intercept"][0] = np.nan
        for simple in (False, True):
            with self.assertRaises(ValueError):
                predict(model, self.x, simple=simple)


if __name__ == "__main__":
    unittest.main()
