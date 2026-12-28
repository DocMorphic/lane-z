"""Re-entry histories, paired training sample eligibility and inventory-aware decisions."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.tsla_v16_replay import QuotePlan
from lane_z.tsla_v18_value import MARKET, fit
from lane_z.tsla_v20_policy import History, NAMES, Reentry, choose, features
from lane_z.tsla_v20_train import alternatives, examples
from test_tsla_v11_replay import T, U


class PolicyTests(unittest.TestCase):
    def test_age_reset_on_return_and_hour(self):
        h = History()
        self.assertEqual(h.observe(T, {}), [0, 0])
        self.assertEqual(h.observe(T+2*U, {1: ()}), [0, 2])
        self.assertEqual(h.observe(T+4*U, {}), [0, 4])
        self.assertEqual(h.observe(T+31*U, {}), [27, 30])
        self.assertEqual(h.observe(T+US_PER_HOUR, {}), [0, 0])
        with self.assertRaises(ValueError):
            h.observe(T+US_PER_HOUR, {})

    def test_features_are_mirrored_and_distinguish_position_roles(self):
        market = np.arange(2*len(MARKET)).reshape(2, -1)
        x = features(market, T, 249.99, 250.01, 50, {1: (249.8, 50, T-U)}, [0, 6])
        mirrored = features(market[::-1], T, 249.99, 250.01, -50, {-1: (250.2, 50, T-U)}, [6, 0])
        np.testing.assert_allclose(x, mirrored[::-1])
        self.assertEqual(x.shape, (2, len(NAMES)))
        self.assertEqual(len(set(NAMES)), len(NAMES))
        for key, pair in (("absent_seconds", [0, 6]), ("both_absent", [0, 0]), ("adding", [1, 0]),
                          ("absent_adding", [0, 0]), ("absent_reducing", [0, 1]),
                          ("absent_move_1s", [0, market[1, MARKET.index("move_1s")]])):
            np.testing.assert_array_equal(x[:, NAMES.index(key)], pair)

    def test_exit_must_be_present_even_if_both_values_negative(self):
        for direction in (1, -1):
            values = np.array([[1., 2.], [-3., -2.]])[::direction]
            pos = direction * 50
            self.assertEqual(choose(values, pos), QuotePlan((-direction,), (direction,)))
            self.assertEqual(choose(values, pos, protect=False), QuotePlan((direction,), (-direction,)))
            self.assertEqual(choose(values, 0), QuotePlan((direction,), (-direction,)))
            self.assertEqual(choose(values, 0, continuous=True), QuotePlan((1, -1)))
            self.assertEqual(choose(np.full((2, 2), -1.), pos), QuotePlan(pull=(direction,)))
            self.assertEqual(choose(np.zeros((2, 2)), 0), QuotePlan())

    def test_all_teacher_pairs_give_five_distinct_actions(self):
        for bid in ("normal", "wide", "pull"):
            for ask in ("normal", "wide", "pull"):
                pair = {1: bid, -1: ask}
                initial = QuotePlan(*(tuple(k for k, v in pair.items() if v == choice)
                                      for choice in ("wide", "pull")))
                a, b = map(set, alternatives(initial))
                self.assertEqual(a & b, {initial})
                self.assertEqual(len(a | b), 5)

    @patch("lane_z.tsla_v20_train.outcomes")
    def test_incomplete_labels_do_not_reset_observed_absences(self, outcomes):
        samples = [(T+i*U, 249.99, 250.01, 0, {}) for i in range(3)]
        teacher = SimpleNamespace(market={s[0]: np.zeros((2, len(MARKET))) for s in samples})
        outcomes.side_effect = [(None, {"one": "unknown_order"}), ([[0, 0], [1, -1]], {}),
                                ([[0, 0], [0, 0]], {})]
        x, y, info = examples(samples, None, None, T + 120*U, teacher)
        self.assertEqual((info["checks"], info["complete"], info["omitted"]), (3, 2, 1))
        self.assertEqual(info["states"]["absent_flat"], dict(rows=4, informative=1))
        np.testing.assert_array_equal(x[:, 0, NAMES.index("absent_seconds")], [1, 2])
        self.assertEqual(y.shape, (2, 2, 2))

    def test_replay_history_is_not_shared(self):
        grid = np.array([T, T+U, T+2*U])
        matrix = np.zeros((3, 2, len(MARKET)))
        model = fit(np.zeros((2, 2, len(NAMES))), -np.ones((2, 2, 2)), names=NAMES)
        left, right = [Reentry(model, grid, matrix, record=True) for _ in range(2)]
        self.assertEqual(left(T, 249.99, 250.01, 0, {}), QuotePlan(pull=(1, -1)))
        left(T+U, 249.99, 250.01, 0, {})
        right(T+U, 249.99, 250.01, 0, {})
        self.assertEqual(left.log[T+U][2:4], [1, 1])
        self.assertEqual(right.log[T+U][2:4], [0, 0])
