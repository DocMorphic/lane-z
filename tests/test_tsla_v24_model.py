"""Synthetic checks of episode-weighted downside and immediate-exit predictions."""

import json
import unittest

import numpy as np

from lane_z.tsla_v24_model import Predictor, episode_weights, fit, predict


class PositionModelTests(unittest.TestCase):
    def setUp(self):
        self.x = np.array([[-1., 7.], [1., 7.], [1., 7.], [1., 7.]])
        self.hold = np.array([2., -6., -6., -6.])
        self.exit = np.array([1., -2., -2., -2.])
        self.groups = ["a", "b", "b", "b"]
        self.args = (self.x, self.hold, self.exit, self.groups)

    def test_equal_episode_weight_and_signed_advantage(self):
        np.testing.assert_allclose(episode_weights(self.groups), [.5, 1/6, 1/6, 1/6])
        model = fit(*self.args)
        self.assertEqual((model["episodes"], model["observations"]), (2, 4))
        np.testing.assert_allclose(model["center"], [0., 7.], atol=1e-14)
        np.testing.assert_allclose(model["scale"], [1., 1.])
        self.assertEqual(model["ignored"], [False, True])
        np.testing.assert_allclose(model["constant"], [3., 1.5])
        np.testing.assert_allclose(model["intercept"], [3., 1.5])
        np.testing.assert_allclose(model["slopes"], [[2., 2.5/1.5], [0., 0.]])
        result = predict(model, [[-50., 9.], [50., -6.]])
        np.testing.assert_allclose(result, [[0., 1.5-5*2.5/1.5], [13., 1.5+5*2.5/1.5]])
        self.assertAlmostEqual(model["threshold"], 5.)

    def test_weighted_threshold_on_predictions_and_invariance_to_group_replication(self):
        x = np.arange(4.)[:, None]
        hold = -10. * x[:, 0]
        exit_net = hold - 1.
        labels = np.array(["first", "second", "third", "fourth"])
        model = fit(x, hold, exit_net, labels)
        expected = predict(model, x)
        self.assertAlmostEqual(model["threshold"], expected[2, 0])
        self.assertNotAlmostEqual(model["threshold"], -hold[2])
        rows = [0] * 37 + [1, 2, 3]
        repeated = fit(x[rows], hold[rows], exit_net[rows], labels[rows])
        np.testing.assert_allclose(predict(repeated, x), expected)
        self.assertAlmostEqual(repeated["threshold"], model["threshold"])
        self.assertEqual((repeated["observations"], repeated["episodes"]), (40, 4))

    def test_weighted_gradients_clipped_features_and_uncapped_targets(self):
        rng = np.random.default_rng(42)
        x = rng.normal(size=(101, 4))
        x[0, 0] = 10000.
        groups = ["a"] * 100 + ["b"]
        weights = np.array([.005]*100 + [.5])
        hold = -rng.uniform(100., 500., len(x))
        exit_net = hold + rng.uniform(-350., 100., len(x))
        model = fit(x, hold, exit_net, groups)
        center = weights @ x
        scale = np.sqrt(weights @ ((x - center)**2))
        z = np.clip((x - center) / scale, -5., 5.)
        self.assertEqual(z[0, 0], 5.)
        beta = np.asarray(model["slopes"])
        residual = z @ beta + model["intercept"] - np.column_stack((-hold, exit_net - hold))
        np.testing.assert_allclose(weights @ residual, 0., atol=1e-10)
        np.testing.assert_allclose((z.T * weights) @ residual + .5 * beta, 0., atol=1e-10)

    def test_json_single_row_batch_and_constant_design(self):
        model = json.loads(json.dumps(fit(*self.args), allow_nan=False))
        score = Predictor(model)
        self.assertIsInstance(score(self.x[0]), tuple)
        np.testing.assert_array_equal([score(row) for row in self.x], predict(model, self.x))
        self.assertEqual(predict(model, self.x[:0]).shape, (0, 2))
        one = fit([[1., 2.]], [3.], [-10.], ["only"])
        self.assertEqual(Predictor(one)([-1., 45.]), (0., -13.))
        self.assertEqual(one["threshold"], 0.)

    def test_bad_training_arrays_and_groups(self):
        for i, value in enumerate(self.args[:3]):
            for bad in (value[:-1], value[..., None], np.full(value.shape, np.nan),
                        np.full(value.shape, np.inf)):
                with self.assertRaises(ValueError):
                    fit(*self.args[:i], bad, *self.args[i+1:])
        for bad in ([], self.groups[:-1], ["", "b", "c", "d"], ["a", "b", None, "d"], [self.groups]):
            with self.assertRaises(ValueError):
                fit(*self.args[:3], bad)

    def test_invalid_predictions_and_model(self):
        model = fit(*self.args)
        score = Predictor(model)
        for row in ([np.nan, 2], [np.inf, 2], [0], [[0, 1]]):
            with self.assertRaises(ValueError):
                score(row)
            with self.assertRaises(ValueError):
                predict(model, [row])
        for bad in ({"scale": [0., 1.]}, {"intercept": [np.nan, 1.]}, {"slopes": [[1., 1.]]}):
            with self.assertRaises(ValueError):
                Predictor({**model, **bad})


if __name__ == "__main__":
    unittest.main()
