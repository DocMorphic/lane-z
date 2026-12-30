"""Synthetic V23 checks for conditioning, rare-event fitting and per-quote forecasts."""

import json
import unittest

import numpy as np

from lane_z.tsla_v23_model import Predictor, fit, predict


class OpeningModelTests(unittest.TestCase):
    def setUp(self):
        self.x = np.array([[-1., 7.], [1., 7.], [10., -4.], [20., 6.]])
        self.opened = np.array([1., 1., 0., 0.])
        self.net = np.array([-2., 4., 0., 0.])
        self.args = (self.x, self.opened, self.net)

    def test_conditional_transform_and_ridge_are_opening_only(self):
        model = fit(*self.args)
        np.testing.assert_allclose(model["open"]["center"], self.x.mean(axis=0))
        given = model["given_open"]
        self.assertEqual(given["center"], [0., 7.])
        self.assertEqual(given["scale"], [1., 1.])
        self.assertEqual(given["ignored"], [False, True])
        # Conditional mean 1 plus slope 3/(1+.5) per standard deviation.
        inquiry = [[-100., 1.], [0., 5.], [100., -50.]]
        scores = predict(model, inquiry)
        np.testing.assert_allclose(scores[:, 2], [-9., 1., 11.])
        self.assertGreater(scores[-1, 1], scores[0, 1])
        altered = self.x.copy()
        altered[2:] *= 10000.
        changed = fit(altered, self.opened, self.net)
        self.assertEqual(given, changed["given_open"])

    def test_zero_cash_and_unopened_are_different(self):
        model = fit(np.ones((6, 2)), [1, 1, 0, 0, 1, 0], [0, -6, 0, 0, 3, 0])
        self.assertEqual((model["proposals"], model["openings"], model["wins"]), (6, 3, 1))
        self.assertEqual(model["constant"], [.5, 1 / 3, -1.])
        np.testing.assert_allclose(Predictor(model)([100., -10.]), model["constant"])

    def test_rare_class_and_clipped_objective_gradients(self):
        rng = np.random.default_rng(42)
        x = rng.normal(size=(5000, 3))
        x[0, 0] = 1000.
        active = np.arange(len(x)) < 60
        net = np.where(active, -1., 0.)
        net[0] = 8.
        model = fit(x, active, net)
        values = predict(model, x)
        for i, target in enumerate((active, net > 0., net)):
            rows = active if i else np.ones(len(x), dtype=bool)
            data = x[rows]
            z = np.clip((data - data.mean(axis=0)) / data.std(axis=0), -5., 5.)
            self.assertEqual(z[0, 0], 5.)
            group = model["given_open" if i else "open"]
            beta = np.array(group["slopes"])[:, int(i == 2)]
            rate = target[rows].mean()
            penalty = .5 if i == 2 else .1 * rate * (1. - rate)
            residual = values[rows, i] - target[rows]
            self.assertAlmostEqual(residual.mean(), 0., places=9)
            np.testing.assert_allclose(z.T @ residual / len(z) + penalty * beta, 0., atol=1e-9)

    def test_json_round_trip_and_single_prediction(self):
        model = json.loads(json.dumps(fit(*self.args), allow_nan=False))
        score = Predictor(model)
        self.assertIsInstance(score(self.x[0]), tuple)
        np.testing.assert_allclose([score(row) for row in self.x], predict(model, self.x))
        self.assertEqual(predict(model, self.x[:0]).shape, (0, 3))

    def test_reject_bad_training_data(self):
        for i, values in enumerate(self.args):
            for bad in (values[:-1], values[..., None], np.full(values.shape, np.nan),
                        np.full(values.shape, np.inf)):
                with self.assertRaises(ValueError):
                    fit(*self.args[:i], bad, *self.args[i+1:])
        for opened, net in (([1, .2, 0, 0], self.net), ([0] * 4, [0] * 4), ([1] * 4, self.net),
                            (self.opened, [1, 2, 0, 0]), (self.opened, [0, -1, 0, 0]),
                            (self.opened, [1, -1, .1, 0])):
            with self.assertRaises(ValueError):
                fit(self.x, opened, net)

    def test_reject_bad_feature_or_model(self):
        model = fit(*self.args)
        score = Predictor(model)
        for row in ([np.nan, 2], [np.inf, 2], [0], [[0, 1]]):
            with self.assertRaises(ValueError):
                score(row)
            with self.assertRaises(ValueError):
                predict(model, [row])
        for name in ("open", "given_open"):
            for bad in ({"scale": [0., 1.]}, {"center": [np.nan, 1.]}, {"slopes": [[1., 1.]]}):
                with self.assertRaises(ValueError):
                    Predictor({**model, name: {**model[name], **bad}})


if __name__ == "__main__":
    unittest.main()
