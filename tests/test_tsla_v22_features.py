"""Synthetic receipt-clock checks for V22 top-of-book features."""

import unittest

import numpy as np

from lane_z.data import BPS, Book, QUOTE_DTYPE
from lane_z.tsla_events import MAX_AGE
from lane_z.tsla_v15_schedule import SECOND as S
from lane_z.tsla_v17_signal import features
from lane_z.tsla_v22_features import NAMES, extra


def quote(t, bid=400., ask=400.04, b=2., a=3., delay=0):
    return (t - delay, t, bid, ask, b, a)


def observed(*rows):
    return Book.observed(np.asarray(list(rows), dtype=QUOTE_DTYPE))


class FeatureTests(unittest.TestCase):
    def test_price_and_quantity_effects_mirror_on_opposite_sides(self):
        cases = [
            (quote(S, bid=400.01, b=4.), 4.),   # new, improved bid
            (quote(S, bid=399.99, b=4.), -2.),  # old bid removed
            (quote(S, ask=400.03, a=5.), -5.),  # new, improved ask
            (quote(S, ask=400.05, a=5.), 3.),   # old ask removed
            (quote(S, b=1.), -1.),
            (quote(S, a=1.), 2.),
        ]
        for update, flow in cases:
            with self.subTest(update=update):
                bid, ask = extra(observed(quote(0), update), [S])[0]
                depth = (5 + update[4] + update[5]) / 2
                np.testing.assert_allclose(ask[:3], [flow / depth, 1, np.sign(flow)])
                np.testing.assert_allclose(bid[:3], [-flow / depth, 1, -np.sign(flow)])
                np.testing.assert_allclose(ask[3:5], [(update[3] / 400.04 - 1) * BPS,
                                                     (update[2] / 400. - 1) * BPS], atol=1e-10)
                np.testing.assert_allclose(ask[5:7], np.log([update[5] / 3., update[4] / 2.]))
                np.testing.assert_allclose(bid[3:7], [-ask[4], -ask[3], ask[6], ask[5]])
                spread = (update[3] - update[2]) / ((update[3] + update[2]) / 2)
                np.testing.assert_allclose([bid[7], ask[7]], BPS * (spread - .04 / 400.02), atol=1e-10)

    def test_interval_boundaries_and_same_receipt_coalescing(self):
        book = observed(quote(-S, b=10.), quote(0), quote(S), quote(2*S), quote(3*S),
                        quote(4*S, b=4.), quote(4*S+1, b=4.), quote(5*S, b=7.), quote(5*S))
        bid, ask = extra(book, [5*S])[0]
        # 1s excludes the revision at 4s and includes the final state at 5s.
        np.testing.assert_allclose(ask[:3], [-2/6, 1., -1.])
        # 5s excludes the revision at 0s. The two opposite moves cancel.
        np.testing.assert_allclose(ask[8:11], [0., 2/5, 0.])
        np.testing.assert_allclose(bid[8:11], [0., 2/5, 0.])
        np.testing.assert_allclose(ask[11:], 0.)

    def test_revision_votes_count_balanced_changes_and_ignore_unchanged_quotes(self):
        book = observed(quote(0), quote(S//4, b=3., a=4.), quote(S//2, b=3., a=4.),
                        quote(3*S//4, b=4., a=4.), quote(S, b=2., a=4.))
        bid, ask = extra(book, [S])[0]
        # One balanced size change, a bid addition and a larger removal.
        np.testing.assert_allclose(ask[:3], [1/7.5 - 2/7, 3., 0.])
        np.testing.assert_allclose(bid[:3], [-ask[0], 3., 0.])

    def test_future_receipt_with_earlier_venue_time_is_invisible(self):
        rows = [quote(i*S) for i in range(31, 37)]
        later = quote(36*S+1, a=1., delay=1)
        grid, market, _ = features(observed(*rows), [], 36*S, 98*S, 0)
        self.assertEqual(grid.tolist(), [36*S, 37*S])
        before = extra(observed(*rows), grid)
        after = extra(observed(*rows, later), grid)
        self.assertEqual(after.shape, (*market.shape[:2], len(NAMES)))
        np.testing.assert_array_equal(before[0], after[0])
        self.assertGreater(after[1, 1, NAMES.index("ofi_1s")], 0.)
        self.assertEqual(extra(observed(*rows), []).shape, (0, 2, len(NAMES)))
        with self.assertRaises(ValueError):
            extra(Book.executed(np.asarray([*rows, later], dtype=QUOTE_DTYPE)), grid)

    def test_invalid_or_stale_interior_does_not_create_flow(self):
        for gap in (quote(2*S, a=np.nan), quote(2*S, b=0.), quote(2*S, ask=399.), None):
            with self.subTest(gap=gap):
                rows = [quote(0), quote(S)]
                if gap is not None:
                    rows.extend((gap, quote(3*S)))
                book = observed(*rows, quote(4*S, b=4.), quote(5*S, b=5.))
                with np.errstate(all="raise"):
                    samples = extra(book, [-S, 5*S, 5*S + MAX_AGE + 1])
                np.testing.assert_array_equal(samples[[0, 2]], 0.)
                np.testing.assert_array_equal(samples[1, :, 8:], 0.)
                self.assertGreater(samples[1, 1, 0], 0.)


if __name__ == "__main__":
    unittest.main()
