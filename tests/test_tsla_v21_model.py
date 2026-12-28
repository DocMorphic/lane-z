"""Synthetic checks of the offline TSLA pre-entry model."""

import json
import unittest

import numpy as np

from lane_z.tsla_v21_model import Predictor, fit, predict


class ExitModelTests(unittest.TestCase):
    def setUp(self):
        self.x = np.array([[-1., 7.], [-1., 7.], [1., 7.], [1., 7.]])
        self.forced = np.array([0., 1., 0., 1.])
        self.cost = np.array([0., -5., 0., 1.])
        self.passive = np.array([4., 2., 1., -1.])
        self.args = (self.x, self.forced, self.cost, self.passive)

    def test_signed_cost_only_on_forced_and_passive_on_all(self):
        model = fit(*self.args)
        self.assertEqual(model["constant"], [.5, -2., 1.5])
        self.assertEqual(model["forced_openings"], 2)
        self.assertEqual(model["scale"], [1., 1.])
        # Each slope shrinks by 1/(1+.5) irrespective of sample count.
        np.testing.assert_allclose(model["intercept"], [0., -2., 1.5])
        np.testing.assert_allclose(model["slopes"], [[0., 2., -1.], [0., 0., 0.]])
        np.testing.assert_allclose(predict(model, self.x[::2]), [[.5, -4., 2.5], [.5, 0., .5]])

    def test_round_trip_batch_single_and_clipping(self):
        model = json.loads(json.dumps(fit(*self.args), allow_nan=False))
        score = Predictor(model)
        x = [[-1e4, 9.], [1e4, -6.]]
        self.assertIsInstance(score(x[0]), tuple)
        np.testing.assert_allclose([score(row) for row in x], predict(model, x))
        np.testing.assert_allclose(predict(model, x), [[.5, -12., 6.5], [.5, 8., -3.5]])
        self.assertEqual(predict(model, np.empty((0, 2))).shape, (0, 3))

    def test_all_constant_features_and_single_forced_observation(self):
        model = fit(np.ones((4, 2)), [0, 0, 0, 1], [0, 0, 0, -6], self.passive)
        self.assertEqual(model["ignored"], [True, True])
        np.testing.assert_allclose(Predictor(model)([123., -5.]), [.25, -6., 1.5])

    def test_gradients_on_shared_clipped_training_design(self):
        x = np.arange(60., dtype=float)[:, None]
        x[-1] = 10000.
        forced = (x[:, 0] > 45.).astype(float)
        cost = np.where(forced, np.arange(len(x)) - 53., 0.)
        passive = 1. - 2. * forced
        model = fit(x, forced, cost, passive)
        z = np.clip((x - x.mean()) / x.std(), -5., 5.)
        self.assertEqual(z[-1, 0], 5.)
        values = predict(model, x)
        self.assertGreater(values[-1, 0], values[0, 0])
        for i, target in enumerate((forced, cost, passive)):
            rows = forced.astype(bool) if i == 1 else np.ones(len(x), dtype=bool)
            residual = values[rows, i] - target[rows]
            penalty = .1 if i == 0 else .5
            self.assertAlmostEqual(residual.mean(), 0., places=9)
            self.assertAlmostEqual((residual * z[rows, 0]).mean() + penalty * model["slopes"][0][i],
                                   0., places=9)

    def test_reject_invalid_training_data(self):
        for i, v in enumerate(self.args):
            for bad in (v[:-1], np.full(v.shape, np.nan), np.full(v.shape, np.inf), v[..., None]):
                with self.subTest(i=i, shape=bad.shape), self.assertRaises(ValueError):
                    fit(*self.args[:i], bad, *self.args[i+1:])
        for forced in ([0, 0, 0, 0], [1, 1, 1, 1], [0, 1, .2, 1]):
            with self.assertRaises(ValueError):
                fit(self.x, forced, self.cost, self.passive)
        with self.assertRaises(ValueError):
            fit(self.x, self.forced, [0, -5, .1, 1], self.passive)

    def test_reject_invalid_inputs_and_weights(self):
        model = fit(*self.args)
        score = Predictor(model)
        for x in ([np.nan, 2], [np.inf, 2], [0], [[0, 1]]):
            with self.assertRaises(ValueError):
                score(x)
            with self.assertRaises(ValueError):
                predict(model, [x])
        for change in ({"scale": [0., 1.]}, {"intercept": [0., np.nan, 1.]}, {"slopes": [[1., 1.]]}):
            with self.assertRaises(ValueError):
                Predictor({**model, **change})


if __name__ == "__main__":
    unittest.main()
