"""Synthetic V23 raw side errors, pooled direction hits and independent horizon coverage."""

from collections import Counter
import json
import unittest

import numpy as np

from lane_z.tsla_v23_liquidity_metrics import counts, summary


class LiquidityMetricsTests(unittest.TestCase):
    def setUp(self):
        actual = np.full((3, 2, 3, 2), np.nan)
        full = np.zeros_like(actual)
        simple = np.zeros_like(actual)
        valid = np.array([[True, True, False], [False, True, False], [False, True, False]])
        actual[0, :, 0] = [[100., 0.], [-100., -2.]]
        full[0, :, 0] = [[90., 0.], [-90., -3.]]
        simple[0, :, 0] = [[0., 1.], [-95., -2.]]
        actual[:, :, 1, 0] = [[1., 0.], [-1., -2.], [0., 3.]]
        actual[:, :, 1, 1] = 0.
        full[:, :, 1, 0] = [[1., 0.], [1., -2.], [1., 0.]]
        simple[:, :, 1, 0] = -1.
        self.args = (actual, full, simple, valid)

    def test_pool_after_squaring_and_do_not_cap(self):
        row = summary(counts(*self.args))["horizons"]["30"]
        self.assertEqual((row["known"], row["coverage"]), (1, 1/3))
        price = row["price"]
        self.assertEqual(price["bid"], dict(full=100., simple=10000., static=10000., improved=True))
        self.assertEqual(price["ask"], dict(full=100., simple=25., static=10000., improved=False))
        self.assertEqual(price["pooled"], dict(full=100., simple=5012.5, static=10000., improved=True))
        depth = row["depth"]
        self.assertEqual(depth["pooled"], dict(full=.5, simple=.5, static=2., improved=False))
        self.assertEqual(depth["sign_accuracy"], dict(full=1., simple=.5, static=.5))

    def test_include_ties_and_weight_each_side_once(self):
        row = summary(counts(*self.args))["horizons"]["60"]
        self.assertEqual((row["known"], row["coverage"]), (3, 1.))
        self.assertEqual(row["price"]["sign_accuracy"], dict(full=.5, simple=1/3, static=1/3))
        self.assertEqual(row["depth"]["sign_accuracy"], dict(full=1., simple=1., static=1.))
        self.assertFalse(row["depth"]["pooled"]["improved"])

    def test_unequal_batches_pool_by_known_second(self):
        combined = Counter()
        for part in (slice(0, 1), slice(1, None)):
            combined.update(counts(*(a[part] for a in self.args)))
        self.assertEqual(combined, counts(*self.args))
        self.assertEqual(summary(combined)["horizons"]["60"]["price"]["pooled"]["full"], 14/6)
        json.dumps([combined, summary(combined)], allow_nan=False)

    def test_unknown_horizon_and_empty_input(self):
        missing = summary(counts(*self.args))["horizons"]["120"]
        self.assertEqual((missing["known"], missing["coverage"]), (0, 0.))
        self.assertIsNone(missing["price"]["pooled"]["full"])
        self.assertFalse(missing["depth"]["bid"]["improved"])
        self.assertIsNone(missing["depth"]["sign_accuracy"]["simple"])
        empty = summary(counts(*(a[:0] for a in self.args)))
        self.assertEqual(empty, summary({}))
        self.assertIsNone(empty["horizons"]["30"]["coverage"])
        json.dumps(empty, allow_nan=False)

    def test_invalid_shapes_mask_and_nonfinite_known_rows(self):
        for i, a in enumerate(self.args):
            for bad in (a[:-1], a[..., None], np.full_like(a, np.nan) if i < 3 else a.astype(int)):
                with self.assertRaises(ValueError):
                    counts(*self.args[:i], bad, *self.args[i+1:])
