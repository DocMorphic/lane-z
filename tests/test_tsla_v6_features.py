"""Decision-time invariants for the block-aware TSLA predictors."""

import unittest

import numpy as np

from lane_z.data import BPS, Book, QUOTE_DTYPE, timestamp
from lane_z.tsla_events import HISTORY, MAX_AGE
from lane_z.tsla_v6_features import FEATURES, features, probes


START = timestamp("2026-04-01", 9, 35)
T = START + HISTORY


def book(mid, move=0, lag=0, spread=.02, sizes=(3, 1)):
    times = np.arange(START, T + 3_000_000, 250_000)
    prices = np.where(times >= T, mid + move, mid)
    rows = np.empty(len(times), dtype=QUOTE_DTYPE)
    rows["venue"], rows["receive"] = times, times + lag
    rows["bid"], rows["ask"] = prices - spread / 2, prices + spread / 2
    rows["bid_size"], rows["ask_size"] = sizes
    return Book.observed(rows)


def pair(**kwargs):
    return {"TSLA": book(400), "TSLAUSDT": book(404, **kwargs)}


class PredictorTests(unittest.TestCase):
    def test_signed_columns_and_dollar_size_on_the_correct_side(self):
        books = pair(move=.4, lag=125_000, sizes=(1, 4))
        x = features(books, [T + 125_000] * 2, [1, -1])
        self.assertEqual(x.shape, (2, len(FEATURES)))
        change = BPS * np.log(404.4 / 404)
        for i, side in enumerate((1, -1)):
            dollars = 400.01 if side > 0 else 399.99 * 3
            np.testing.assert_allclose(x[i], [
                .5, np.log1p(dollars), side * .5, -side * .6, 125, 125,
                side * change, 0, side * change, 0, 0, 0,
            ], atol=1e-10)

    def test_only_delivered_quotes_are_visible(self):
        delayed = pair(move=1, lag=1)
        flat = pair(lag=1)
        np.testing.assert_array_equal(features(delayed, [T], [1]), features(flat, [T], [1]))
        self.assertGreater(features(delayed, [T + 1], [1])[0, 8], 20)
        self.assertEqual(probes(delayed, START, T + 1).times.size, 0)
        np.testing.assert_array_equal(probes(delayed, START, T + 1_000_001).times, [T + 1_000_000])
        delayed["TSLAUSDT"] = Book.executed(delayed["TSLAUSDT"].rows)
        with self.assertRaisesRegex(ValueError, "observed books"):
            features(delayed, [T], [1])

    def test_missing_history_flags_and_invalid_current_data(self):
        books = pair(move=.5)
        fresh_only = Book.observed(books["TSLAUSDT"].rows[-12:])
        recent = {**books, "TSLAUSDT": fresh_only}
        np.testing.assert_array_equal(features(recent, [T], [-1])[0, 6:], [0, 0, 0, 1, 0, 1])
        self.assertEqual(probes(recent, START, T + 1).usable, 0)
        old = Book.observed(fresh_only.rows[:1])
        stale = {**books, "TSLAUSDT": old}
        self.assertTrue(np.isfinite(features(stale, [T + MAX_AGE], [1])).all())
        with self.assertRaisesRegex(ValueError, "stale"):
            features(stale, [T + MAX_AGE + 1], [1])
        with self.assertRaisesRegex(ValueError, "direction"):
            features(books, [T], [0])
        with self.assertRaisesRegex(ValueError, "direction"):
            features(books, [T, T], [1])

    def test_probes_use_relative_premium_and_exclude_wide_spreads(self):
        for side in (-1, 1):
            books = pair(move=side * .2)
            signal = probes(books, START, T + 2_000_000)
            self.assertEqual((signal.events, signal.usable), (2, 2))
            np.testing.assert_array_equal(signal.times, [T, T + 1_000_000])
            np.testing.assert_array_equal(signal.direction, [side, side])
            np.testing.assert_array_equal(signal.liquid, [True, True])
            np.testing.assert_allclose(features(books, signal.times, signal.direction)[:, 8],
                                       np.abs(signal.forecast))
        for books in (pair(), pair(move=.01), {**pair(move=2), "TSLA": book(400, spread=.25)}):
            self.assertEqual(probes(books, START, T + 1).times.size, 0)

    def test_empty_and_batched_queries_are_independent(self):
        books = pair(move=.4)
        self.assertEqual(features(books, [], []).shape, (0, len(FEATURES)))
        self.assertEqual(probes(books, START, T).events, 0)
        times = np.r_[np.full(1024, T + 1_000_000), T]
        np.testing.assert_array_equal(features(books, times, 1)[-1], features(books, [T], 1)[0])


if __name__ == "__main__":
    unittest.main()
