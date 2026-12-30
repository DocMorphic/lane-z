"""Synthetic receipt clocks and trailing book statistics for V23."""

import unittest

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE
from lane_z.tsla_v15_schedule import SECOND as S
from lane_z.tsla_v23_features import NAMES, WINDOWS, extra


def quote(t, mid=400., b=2., a=4., delay=0):
    return t-delay, t, mid-.02, mid+.02, b, a


def observed(rows):
    return Book.observed(np.asarray(rows, dtype=QUOTE_DTYPE))


class TrailingFeaturesTests(unittest.TestCase):
    def test_move_flow_and_current_size_relative_to_own_mean(self):
        rows = [quote(i*S) for i in range(120)] + [quote(120*S, 400.04, 4., 2.)]
        x = extra(observed(rows), [120*S])
        self.assertEqual(x.shape, (1, 2, 24))
        self.assertEqual(len(set(NAMES)), 24)
        for i, width in enumerate(WINDOWS):
            bid, ask = x[0, :, i*8:(i+1)*8]
            db, da = np.log(4 / (2 + 2/width)), np.log(2 / (4 - 2/width))
            mean_spread = (width-1 + 400/400.04) / width
            # Bid improves by four lots, old ask of four disappears. Mean total depth is six.
            np.testing.assert_allclose(ask, [8/6, da, db, 1., 1., mean_spread, 1/width, 1.])
            np.testing.assert_allclose(bid, [-8/6, db, da, -1., 1., mean_spread, 1/width, 1.])

    def test_window_is_open_at_left_and_closed_at_current_receipt(self):
        rows = [quote(i*S, b=2 + (i >= 0) + (i >= 60) + (i >= 90) + (i >= 120)) for i in range(-1, 121)]
        book = observed(rows)
        sparse = extra(book, [120*S])
        dense = extra(book, np.arange(121)*S)
        np.testing.assert_allclose(sparse[0], dense[-1])
        np.testing.assert_allclose(sparse[0, 0, 6::8], [1/30, 2/60, 3/120])
        np.testing.assert_array_equal(sparse[0, 1, 7::8], 1.)

    def test_later_receipt_cannot_change_earlier_features(self):
        rows = [quote(i*S) for i in range(121)]
        later = quote(120*S+1, mid=399.90, b=9., delay=1)
        grid = np.array([59, 120, 121])*S
        before = extra(observed(rows), grid)
        after = extra(observed([*rows, later]), grid)
        np.testing.assert_array_equal(before[:2], after[:2])
        self.assertGreater(after[-1, 0, NAMES.index("trend_bps_30s")], 0.)
        self.assertLess(after[-1, 1, NAMES.index("ofi_30s")], 0.)
        self.assertEqual(extra(observed(rows), []).shape, (0, 2, len(NAMES)))

    def test_stale_gap_is_not_a_move_and_valid_share_counts_actual_samples(self):
        # The +1s quote stays valid through +3s. No quote is available at +4s.
        rows = [quote(0), quote(S), quote(5*S, 500.), quote(6*S, 500.05)]
        x = extra(observed(rows), [-S, 4*S, 6*S])
        np.testing.assert_array_equal(x[0], 0.)
        np.testing.assert_array_equal(x[1, 0, :7], 0.)
        np.testing.assert_allclose(x[1, 0, 7::8], 4/np.array(WINDOWS))
        np.testing.assert_allclose(x[2, 1, 7::8], 6/np.array(WINDOWS))
        np.testing.assert_allclose(x[2, 1, :7], [1., 0., 0., 1., 1., (4 + .8 + 400/500.05)/6, 1/30])

    def test_invalid_subsecond_receipt_breaks_trend_and_flow(self):
        rows = [quote(0), quote(S//2, b=np.nan), quote(S, 410.), quote(2*S, 410.)]
        with np.errstate(all="raise"):
            x = extra(observed(rows), [2*S])[0, 1]
        self.assertTrue(np.isfinite(x).all())
        np.testing.assert_array_equal(x[[0, 3, 4, 6]], 0.)
        np.testing.assert_allclose(x[7::8], 3/np.array(WINDOWS))

    def test_subsecond_revisions_and_reversing_trend_are_distinct(self):
        rows = [quote(0), quote(S//4, b=3.), quote(S//2), quote(S, 400.04), quote(2*S)]
        x = extra(observed(rows), [2*S])[0, 1]
        down = 400/400.04
        np.testing.assert_allclose(x[[3, 4, 6]], [1-down, 1+down, 4/30])

    def test_reject_venue_clock_and_partial_seconds(self):
        rows = [quote(0), quote(S, delay=1)]
        with self.assertRaises(ValueError):
            extra(Book.executed(np.asarray(rows, dtype=QUOTE_DTYPE)), [S])
        with self.assertRaises(ValueError):
            extra(observed(rows), [S+1])


if __name__ == "__main__":
    unittest.main()
