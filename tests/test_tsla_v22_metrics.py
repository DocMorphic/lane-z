"""Synthetic V22 forecast accounting without simulated orders."""

from collections import Counter
import json
import unittest

import numpy as np

from lane_z.tsla_v22_metrics import counts, summary


class ForecastMetricsTests(unittest.TestCase):
    def setUp(self):
        actual = np.zeros((6, 2, 2))
        actual[:5, :, 1] = [[2., 4.], [1., -1.], [1., 1.], [-2., 0.], [10., 10.]]
        actual[5] = np.nan
        prediction = np.zeros_like(actual)
        prediction[:, :, 1] = [[3., 3.], [2., 2.], [-1., -1.], [-1., -1.], [0., 0.], [9., 9.]]
        valid = np.array([True] * 5 + [False])
        signals = np.array([1, 1, -1, -1, 0, 1])
        self.args = (actual, prediction, valid, signals)

    def test_unclipped_side_errors_and_total_before_squaring(self):
        raw = counts([[[30., -29.], [0., 1.]]], [[[25., -24.], [1., 0.]]], [True], [0])
        errors = summary(raw)["errors"]
        self.assertEqual(errors["bid"]["pre"], dict(model=25., static=900., improved=True))
        self.assertEqual(errors["bid"]["post"], dict(model=25., static=841., improved=True))
        self.assertEqual(errors["bid"]["total"], dict(model=0., static=1., improved=True))
        self.assertEqual(errors["ask"]["pre"], dict(model=1., static=0., improved=False))
        self.assertEqual(errors["ask"]["post"], dict(model=1., static=1., improved=False))
        self.assertEqual(errors["ask"]["total"], dict(model=0., static=1., improved=True))

    def test_pooling_unknown_signals_midpoint_ties_and_both_prices(self):
        combined = Counter()
        for part in (slice(0, 1), slice(1, 5), slice(5, 6)):
            combined.update(counts(*(a[part] for a in self.args)))
        report = summary(combined)
        self.assertEqual(report, summary(counts(*self.args)))
        json.dumps([combined, report], allow_nan=False)
        self.assertEqual(report["coverage"], 5 / 6)
        self.assertEqual(report["errors"]["bid"]["post"]["model"], 107 / 5)
        self.assertEqual(report["signals"], dict(
            total=5, up=3, down=2, share=5 / 6, known=4, known_up=2, known_down=2,
            coverage=.8, right=2, wrong=1, flat=1, right_rate=.5, both_right=1,
            both_right_share=.25, mean_signed_actual_bps=.75, mean_signed_predicted_bps=1.75))

    def test_unknown_outcome_and_no_signal_are_distinct(self):
        missing = summary(counts(*(a[5:] for a in self.args)))
        self.assertIsNone(missing["errors"]["ask"]["post"]["model"])
        self.assertFalse(missing["errors"]["ask"]["post"]["improved"])
        self.assertEqual(missing["signals"]["coverage"], 0.)
        no_signal = summary(counts(*(a[4:5] for a in self.args)))
        self.assertIsNone(no_signal["signals"]["coverage"])
        self.assertEqual(no_signal["signals"]["share"], 0.)
        empty = summary(counts(*(a[:0] for a in self.args)))
        self.assertEqual(empty, summary(Counter()))
        for report in (missing, no_signal, empty):
            self.assertIsNone(report["signals"]["right_rate"])
            self.assertIsNone(report["signals"]["mean_signed_actual_bps"])
            json.dumps(report, allow_nan=False)

    def test_direction_tolerates_roundoff(self):
        actual = [[[0., .1 + .2], [0., -.3]]]
        report = summary(counts(actual, actual, [True], [1]))
        self.assertEqual(report["signals"]["flat"], 1)
        self.assertEqual(report["signals"]["right_rate"], 0.)

    def test_invalid_inputs(self):
        for i, bad in ((0, self.args[0][:, :, 1]), (1, self.args[0]),
                       (2, np.ones(6, dtype=bool)), (3, [0] * 5 + [2])):
            with self.assertRaises(ValueError):
                counts(*self.args[:i], bad, *self.args[i+1:])


if __name__ == "__main__":
    unittest.main()
