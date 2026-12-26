"""Synthetic V17 receipt-clock features and venue-time warning labels."""

import unittest

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE, US_PER_HOUR
from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_v17_signal import NAMES, audit, features, fit, labels, predict, warnings
from test_tsla_v11_replay import T, U, state


FLOOR = 419_000
PRICES = np.array([[249.86, 250.12]])


def inputs(prints=(), extra=(), *, start=T, n=2, sizes=(1, 1)):
    rows = [(t - 600_000, t, 249.98, 250, *sizes) for t in range(start - 9*U, start + 1, U)]
    book = Book.observed(np.array(rows + list(extra), dtype=QUOTE_DTYPE))
    return features(book, prints, start, start + (60+n)*U, FLOOR)


class WarningInputTests(unittest.TestCase):
    def test_future_receipts_do_not_change_either_side(self):
        grid, x, prices = inputs()
        self.assertEqual(list(grid), [T, T + U])
        np.testing.assert_array_equal(prices[0], PRICES[0])
        self.assertEqual(x.shape[:2], (2, 2))
        self.assertTrue(np.all(np.isfinite(x)))
        # Both venue events happened before now. Neither report has arrived.
        delayed = AggressiveTrade(T - 500_000, T + 1, 1, 250.70, 50)
        later = [(T - 490_000, T + 1, 250.68, 250.70, 5, 1)]
        grid2, x2, prices2 = inputs([delayed], later)
        np.testing.assert_array_equal(grid, grid2)
        np.testing.assert_array_equal(x[0], x2[0])
        np.testing.assert_array_equal(prices[0], prices2[0])
        self.assertFalse(np.array_equal(x[1], x2[1]))
        self.assertFalse(np.array_equal(prices[1], prices2[1]))

    def test_trade_waits_for_later_of_floor_and_actual_receipt(self):
        reference = inputs()[1]
        for venue, receipt in ((T - FLOOR + 1, T), (T - FLOOR - 1, T + 1)):
            delayed = inputs([AggressiveTrade(venue, receipt, 1, 250, 50)])[1]
            np.testing.assert_array_equal(reference[0], delayed[0])
            self.assertFalse(np.array_equal(reference[1], delayed[1]))
        visible = inputs([AggressiveTrade(T - FLOOR, T, 1, 250, 50)])[1]
        self.assertFalse(np.array_equal(reference[0], visible[0]))

    def test_reordered_tape_does_not_hide_delivered_trades(self):
        older = AggressiveTrade(T - U, T + U, -1, 249.98, 100)
        fresh = AggressiveTrade(T - FLOOR, T, 1, 250, 40)
        x = inputs([older, fresh])[1]
        np.testing.assert_array_equal(x[0], inputs([fresh])[1][0])
        self.assertFalse(np.array_equal(x[1], inputs([fresh])[1][1]))

    def test_mirrored_pressure_swaps_sides(self):
        buy = inputs([AggressiveTrade(T - U, T, 1, 250, 40)], sizes=(4, 1))[1]
        sell = inputs([AggressiveTrade(T - U, T, -1, 249.98, 40)], sizes=(1, 4))[1]
        self.assertFalse(np.array_equal(buy[0, 0], buy[0, 1]))
        np.testing.assert_allclose(buy, sell[:, ::-1])

    def test_stale_wide_and_funding_checks_are_skipped(self):
        self.assertEqual(list(inputs(n=5)[0]), [T, T + U])
        wide = [(T, T + U, 249.90, 250.10, 1, 1)]
        self.assertEqual(list(inputs(extra=wide)[0]), [T])
        hour = US_PER_HOUR
        self.assertEqual(list(inputs(start=hour + 29*U)[0]), [hour + 30*U])
        self.assertEqual(list(inputs(start=hour - 61*U)[0]), [hour - 61*U])


class WarningLabelTests(unittest.TestCase):
    def event(self, dt=U, side=-1, price=249.85, marks=None):
        if marks is None:
            marks = [state(T + 5*U, 249.79, 249.81)]
        # Receipt time does not affect a retrospective exchange-time label.
        trade = AggressiveTrade(T + dt, T + 6*U, side, price, 1)
        return labels(np.array([T]), PRICES, [trade], marks).tolist()[0]

    def test_opposing_print_strictly_through_in_execution_window(self):
        for offset in (500_001, 2_500_000):
            self.assertEqual(self.event(offset), [1, 0])
        for offset in (500_000, 2_500_001):
            self.assertEqual(self.event(offset), [0, 0])
        self.assertEqual(self.event(side=1), [0, 0])
        self.assertEqual(self.event(price=249.86), [0, 0])
        high = [state(T + 5*U, 250.15, 250.17)]
        self.assertEqual(self.event(side=1, price=250.13, marks=high), [0, 1])
        self.assertEqual(self.event(side=1, price=250.12, marks=high), [0, 0])

    def test_mark_must_still_be_adverse_at_five_seconds(self):
        bad = state(T + 3*U, 249.79, 249.81)
        recovered = state(T + 5*U, 249.98, 250)
        self.assertEqual(self.event(marks=[bad, recovered]), [0, 0])
        self.assertEqual(self.event(marks=[bad, state(T + 5*U + 1)]), [1, 0])
        self.assertEqual(self.event(marks=[state(T + 5*U, 249.85, 249.87)]), [0, 0])

    def test_cent_price_midpoint_tie_is_neutral(self):
        # The binary float average falls just below the exact 355.81 midpoint.
        mark = state(T + 5*U, 355.78, 355.84)
        trade = AggressiveTrade(T + U, T + U, -1, 355.80, 1)
        result = labels(np.array([T]), np.array([[355.81, 356.18]]), [trade], [mark])
        self.assertEqual(result.tolist(), [[0, 0]])

    def test_unknown_marks_are_never_counted_as_safe(self):
        for mark in (state(T + 3*U - 1), state(T + 5*U + 1),
                     DepthState(T + 5*U, T + 5*U, (), ()), state(T + 5*U, 250, 249.98)):
            self.assertEqual(self.event(marks=[mark, state(T + 6*U)]), [-1, -1])


class WarningModelTests(unittest.TestCase):
    def test_only_known_rows_set_fit_and_threshold(self):
        matrix = np.zeros((5, 2, len(NAMES)))
        matrix[:4, :, NAMES.index("queue_pressure")] = [[-1, 1], [1, -1], [0, 0], [-.5, .5]]
        matrix[4] = 1000
        y = np.array([[0, 1], [1, 0], [0, 0], [0, 0], [-1, -1]])
        model = fit(matrix, y)
        self.assertEqual(model, fit(matrix[:4], y[:4]))
        self.assertEqual((model["known_seconds"], model["events"]), (4, 2))
        p = predict(model, matrix[:4])
        self.assertGreater(p[0, 1], p[0, 0])
        np.testing.assert_allclose(p[0], p[1, ::-1])
        self.assertAlmostEqual(model["threshold"], np.quantile(p.max(axis=1), .90))
        # Unpenalized intercept and ridge slopes satisfy their score equations.
        x = (matrix[:4] - model["center"]) / model["scale"]
        self.assertAlmostEqual(p.mean(), y[:4].mean())
        score = np.sum(x * (p - y[:4])[:, :, None], axis=(0, 1))
        np.testing.assert_allclose(score, -10 * np.asarray(model["slopes"]), atol=1e-8)
        with self.assertRaises(ValueError):
            fit(matrix, np.zeros_like(y))

    def test_warning_ties_and_audit_keep_unknowns_separate(self):
        grid = T + U*np.arange(6)
        probabilities = np.array([[.5, .2], [.1, .6], [.8, .8], [.4, .3], [.2, .7], [.8, .1]])
        signals = warnings(grid, probabilities, .5)
        self.assertEqual(signals, {T: 1, T+U: -1, T+4*U: -1, T+5*U: 1})
        y = np.array([[1, 0], [0, 1], [0, 1], [0, 0], [1, 0], [-1, -1]])
        self.assertEqual(audit(grid, signals, y),
                         dict(seconds=6, unknown=1, warnings=4, known_warnings=3,
                              warned_events=2, opposite_events=1, quiet_events=1))
