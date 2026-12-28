"""Synthetic received quotes, two-stage movement targets and V22 signal rules."""

import unittest

import numpy as np

from lane_z.tsla_v22_model import fit
from lane_z.tsla_v22_train import MARKET, NAMES, changes, forecast, observed, signals
from test_tsla_v11_replay import T, U, local


class MovementTests(unittest.TestCase):
    def test_only_received_quotes_enter_the_eligible_grid(self):
        feed = local((T, T, 249.98, 250.02), (T, T+1, 250., 250.04))
        grid = np.array([T, T+U])
        market = np.arange(4*len(MARKET)).reshape(2, 2, -1)
        quotes, x = observed(feed, grid, market)
        np.testing.assert_array_equal(quotes, [[249.98, 250.02], [250., 250.04]])
        self.assertEqual(x.shape, (2, 2, len(NAMES)))
        np.testing.assert_array_equal(x[:, :, :len(MARKET)], market)
        with self.assertRaises(ValueError):
            observed(feed, grid, market[:, :, :-1])
        with self.assertRaises(ValueError):
            observed(feed, grid+3*U, market)

    def test_both_legs_and_both_sides_use_the_original_midpoint(self):
        quotes = np.array([[249.98, 250.02], [499.95, 500.05]])
        prices = np.array([[[250.08, 250.22], [249.93, 250.52]],
                           [[499.55, 500.00], [500.05, 500.10]]])
        moves = changes(quotes, prices)
        # Output axes are observation, side, horizon. The second move starts at arrival.
        np.testing.assert_allclose(moves, [[[4., -6.], [8., 12.]], [[-8., 10.], [-1., 2.]]])
        np.testing.assert_allclose(moves.sum(axis=2), [[-2., 20.], [2., 1.]])
        self.assertEqual(changes(quotes[:0], prices[:0]).shape, (0, 2, 2))

    def test_mirrored_prediction_decodes_both_horizons_before_signal(self):
        x = np.zeros((1, 2, len(NAMES)))
        x[0, :, 0] = [-1., 1.]
        # Opposite targets in model space. Ridge shrinks each slope by 1/1.1.
        model = fit(x, [[[1.1, -3.3], [-1.1, 3.3]]])
        decoded = forecast(dict(features=list(NAMES), model=model), x)
        np.testing.assert_allclose(decoded, [[[-1., 3.], [-1., 3.]]])
        np.testing.assert_array_equal(signals(decoded, np.array([[249.98, 250.02]]), 2.), [1])
        with self.assertRaises(ValueError):
            forecast(dict(features=NAMES[::-1], model=model), x)

    def test_signal_uses_post_arrival_direction_and_requires_a_net_move_on_both_sides(self):
        prediction = np.array([
            [[4., 0.], [4., 0.]],     # All movement occurred before arrival.
            [[-1., 2.], [-2., 3.]],   # Reversal finishes above both received prices.
            [[1., -2.], [2., -3.]],
            [[-2., 2.], [-1., 3.]],   # Bid ends exactly at the received price.
            [[1., -2.], [4., -3.]],   # Ask finishes above its received price.
            [[0., -1.], [0., 4.]],    # Midpoint rises but bid falls.
            [[0., 1.], [0., -1.]],
            [[0., 0.], [0., 0.]],
        ])
        quotes = np.tile([399.99, 400.01], (len(prediction), 1))
        np.testing.assert_array_equal(signals(prediction, quotes, 0.), [0, 1, -1, 0, 0, 0, 0, 0])

    def test_one_cent_each_side_and_absolute_midpoint_threshold_are_inclusive(self):
        # At 400 USD a cent is 0.25 bp. Both 0.25 and 1 bp average to 0.625 bp.
        below = np.nextafter(.25, 0.)
        moves = np.array([[[0., .25], [0., 1.]], [[0., -1.], [0., -.25]],
                          [[0., below], [0., 2.]], [[0., -2.], [0., -below]],
                          [[0., .25], [0., 1.]]])
        quotes = np.tile([399.99, 400.01], (len(moves), 1))
        quotes[-1] = [249.98, 250.02]  # The same move misses the larger 0.4 bp tick.
        np.testing.assert_array_equal(signals(moves, quotes, .625), [1, -1, 0, 0, 0])
        np.testing.assert_array_equal(signals(moves, quotes, np.nextafter(.625, 1.)), 0)

    def test_invalid_signal_inputs_and_empty_batch(self):
        q = np.array([[399.99, 400.01]])
        p = np.ones((1, 2, 2))
        self.assertEqual(signals(p[:0], q[:0], 1.).shape, (0,))
        for bad in (p[0], p[:0], p[:, :1], p[:, :, :1], p*np.nan, p*np.inf):
            with self.assertRaises(ValueError):
                signals(bad, q, 1.)
        for bad in (q[:, :1], q[:, ::-1], q*np.nan, q*np.inf, np.array([[0., 1.]]), np.ones((1, 2))):
            with self.assertRaises(ValueError):
                signals(p, bad, 1.)
        for threshold in (-.01, np.inf, np.nan):
            with self.assertRaises(ValueError):
                signals(p, q, threshold)


if __name__ == "__main__":
    unittest.main()
