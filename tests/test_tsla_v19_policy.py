"""Price ties, zero boundary, single-action control and the frozen replay clock."""

import unittest

import numpy as np

from lane_z.tsla_v16_replay import QuotePlan
from lane_z.tsla_v19_policy import plan


class PolicyTests(unittest.TestCase):
    def test_strictly_negative_only(self):
        for side in (1, -1):
            values = np.array([[-2., -1.], [1., 1.]])[::side]
            self.assertEqual(plan(values), QuotePlan(pull=(side,)))
            self.assertEqual(plan(values, allow_pull=False), QuotePlan(widen=(side,)))
            self.assertEqual(plan(values, single=True), QuotePlan(pull=(side,)))
        self.assertEqual(plan(np.array([[0, -1], [-1, 0]])), QuotePlan(widen=(-1,)))
        self.assertEqual(plan(np.zeros((2, 2))), QuotePlan())
        self.assertEqual(plan(np.full((2, 2), -1)), QuotePlan(pull=(1, -1)))

    def test_joint_decisions_and_single_alternative(self):
        a = np.array([[-2, 1], [-4, -1]])
        self.assertEqual(plan(a), QuotePlan(widen=(1,), pull=(-1,)))
        self.assertEqual(plan(a, single=True), QuotePlan(pull=(-1,)))
        self.assertEqual(plan(a, allow_pull=False), QuotePlan(widen=(1, -1)))
        a[1, 0] = -3
        self.assertEqual(plan(a, single=True), QuotePlan())
        a[1, 0] = -2
        self.assertEqual(plan(a, single=True), QuotePlan(widen=(1,)))

    def test_invalid_predictions(self):
        for forecasts in (np.array([[1], [1]]), np.array([[1, 0], [1, np.nan]])):
            with self.assertRaises(ValueError):
                plan(forecasts)
