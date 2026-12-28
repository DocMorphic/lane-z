"""Synthetic checks of mirrored two-horizon forecasts and batched ridge fitting."""

import json
import unittest
from unittest.mock import patch

import numpy as np

from lane_z.tsla_v22_model import COLUMNS, fit, predict


class MoveModelTests(unittest.TestCase):
    def setUp(self):
        self.x = np.array([[[-1., 7.], [1., 7.]], [[1., 7.], [-1., 7.]]])
        self.y = np.array([[[-100., 1.], [100., 3.]], [[100., 3.], [-100., 1.]]])

    def test_target_clip_constant_features_and_extrapolation(self):
        self.x.flags.writeable = self.y.flags.writeable = False
        model = fit(self.x, self.y)
        self.assertEqual(model["columns"], COLUMNS)
        self.assertEqual((model["pairs"], model["rows"]), (2, 4))
        self.assertEqual(model["constant"], [0., 2.])
        self.assertEqual(model["scale"], [1., 1.])
        self.assertEqual(model["ignored"], [False, True])
        np.testing.assert_allclose(model["intercept"], [0., 2.])
        slopes = np.array([25., 1.]) / 1.1
        np.testing.assert_allclose(model["slopes"], [slopes, [0., 0.]])
        # New inputs clip at five sigmas. The output itself can exceed 25 bp.
        result = predict(model, [[[-10., 9.], [10., -5.]]])
        np.testing.assert_allclose(result[0], [model["intercept"] - 5 * slopes,
                                               model["intercept"] + 5 * slopes])

    def test_round_trip_mirrored_sides_and_chunked_gradient(self):
        rng = np.random.default_rng(42)
        x = rng.normal(size=(51, 2, 4)).astype(np.float32)
        x[0, 0, 0] = 100.
        y = rng.normal(size=(51, 2, 2)) * 30.
        with patch("lane_z.tsla_v22_model.BATCH_PAIRS", 7):
            model = json.loads(json.dumps(fit(x, y), allow_nan=False))
            result = predict(model, x)
            np.testing.assert_allclose(predict(model, x[:, ::-1]), result[:, ::-1])
        np.testing.assert_allclose(predict(fit(x[:, ::-1], y[:, ::-1]), x), result)
        flat = x.reshape(-1, 4).astype(float)
        np.testing.assert_allclose(model["center"], flat.mean(axis=0))
        np.testing.assert_allclose(model["scale"], flat.std(axis=0))
        z = np.clip((flat - flat.mean(axis=0)) / flat.std(axis=0), -5., 5.)
        self.assertEqual(z[0, 0], 5.)
        residual = (result - np.clip(y, -25., 25.)).reshape(-1, 2)
        np.testing.assert_allclose(residual.mean(axis=0), 0., atol=1e-12)
        np.testing.assert_allclose(z.T @ residual / len(z) + .1 * np.array(model["slopes"]),
                                   0., atol=1e-12)

    def test_constant_pair_and_empty_prediction(self):
        x = np.full((1, 2, 3), .1)
        model = fit(x, [[[1, 3], [3, 5]]])
        np.testing.assert_allclose(predict(model, x), [[[2, 4], [2, 4]]])
        self.assertEqual(predict(model, x[:0]).shape, (0, 2, 2))

    def test_bad_shapes_nonfinite_data_and_weights(self):
        model = fit(self.x, self.y)
        for x in (self.x[0], self.x[:, :1], self.x[:, :, :0], self.x * np.inf, self.x * np.nan):
            with self.assertRaises(ValueError):
                fit(x, self.y)
            with self.assertRaises(ValueError):
                predict(model, x)
        for y in (self.y[:1], self.y[:, :, :1], self.y * np.inf, self.y * np.nan):
            with self.assertRaises(ValueError):
                fit(self.x, y)
        with self.assertRaises(ValueError):
            fit(self.x[:0], self.y[:0])
        for change in ({"scale": [0., 1.]}, {"intercept": [np.nan, 1.]}, {"slopes": [[0., 1.]]}):
            with self.assertRaises(ValueError):
                predict({**model, **change}, self.x)


if __name__ == "__main__":
    unittest.main()
