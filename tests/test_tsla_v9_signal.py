"""Burst detection and liquidity use only trades and quotes visible at each poll."""

import unittest

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE
from lane_z.tsla_v9_signal import FEATURES, detect, liquidity
from lane_z.tsla_v9_trades import TRADE_DTYPE


T = 100_000_000  # All synthetic timestamps are offsets in microseconds.


def trade(at, dollars, sign=1, lag=0):
    return T + at, T + at + lag, sign, 100., dollars / 100


def burst(at=0, sign=1):
    return [trade(at, 400, sign), trade(at, 400, sign), trade(at, 200, -sign)]


def quote(at, *, lag=0, bid=99.99, ask=100.01, b=4., a=4.):
    return T + at, T + at + lag, bid, ask, b, a


def book(rows):
    return Book.observed(np.asarray(rows, dtype=QUOTE_DTYPE))


def books(leader=None, target=None):
    history = [quote(t) for t in range(-60_000_000, -999_999, 250_000)]
    return {
        "TSLA": book(history + ([quote(0)] if target is None else target)),
        "TSLAUSDT": book(history + ([quote(0)] if leader is None else leader)),
    }


def scan(rows, pair=None, stop=1, warm=-60_250_000):
    return detect(pair or books(), np.asarray(rows, dtype=TRADE_DTYPE), T + warm, T, T + stop)


def feature(result, name):
    return result.matrix[0, FEATURES.index(name)]


class BurstTests(unittest.TestCase):
    def test_exact_thresholds_and_mirrored_sides(self):
        for sign in (-1, 1):
            # One minute at 60,000 dollars means 250 dollars per quarter second.
            previous = [trade(-60_250_000, 900_000), trade(-250_000, 60_000, sign)]
            result = scan(previous + burst(sign=sign))
            np.testing.assert_array_equal(result.signals.times, [T])
            np.testing.assert_array_equal(result.signals.direction, [sign])
            self.assertTrue(result.signals.liquid[0] and result.early[0])
            self.assertEqual(result.signals.events, 1)
            for name, value in (("log_count", np.log1p(3)), ("log_volume", np.log1p(1_000)),
                                ("log_intensity", np.log1p(4)), ("dominant_share", .8),
                                ("signed_flow_prior_1s", 1.), ("basis_missing", 0.)):
                self.assertAlmostEqual(feature(result, name), value)
            # Moving one dollar into that trailing minute breaks the 4x condition.
            above = [trade(-60_249_999, 1), *previous[1:]]
            self.assertFalse(scan(above + burst(sign=sign)).signals.times.size)

    def test_left_open_burst_and_poll_scheduling(self):
        for rows in ([trade(0, 500), trade(0, 500)],
                     [trade(0, 333)] * 3,
                     [trade(0, 799), trade(0, 101, -1), trade(0, 100, -1)],
                     [trade(-250_000, 400), *burst()[1:]],
                     burst(-50_000), burst(1)):
            empty = scan(rows)
            self.assertEqual(empty.matrix.shape, (0, len(FEATURES)))
        self.assertEqual(scan([trade(-249_999, 400), *burst()[1:]]).signals.times.tolist(), [T])
        self.assertEqual(scan(burst(1), stop=50_001).signals.times.tolist(), [T + 50_000])
        self.assertFalse(scan(burst(1), stop=50_000).signals.times.size)
        self.assertFalse(scan(burst(), warm=-60_249_999).signals.times.size)

    def test_undelivered_trade_and_quotes_do_not_change_any_feature(self):
        rows = [trade(-100_000, 500), trade(-60_000, 500), trade(-20_000, 500, lag=20_000)]
        pair = books(leader=[quote(-100_000)], target=[quote(-100_000)])
        old = scan(rows, pair)
        future = books(leader=[quote(-100_000), quote(-10_000, lag=10_001, bid=110, ask=110.01)],
                       target=[quote(-100_000), quote(-5_000, lag=5_001, a=.01)])
        new = scan(rows + [trade(-10_000, 50_000, -1, lag=10_001)], future)
        self.assertEqual(old.signals.times.tolist(), [T])
        np.testing.assert_array_equal(new.matrix, old.matrix)
        np.testing.assert_array_equal(new.early, old.early)
        np.testing.assert_array_equal(new.signals.liquid, old.signals.liquid)
        late = rows[:2] + [trade(-20_000, 500, lag=20_001)]
        self.assertEqual(scan(late, pair, stop=50_001).signals.times.tolist(), [T + 50_000])

    def test_freshness_limits_use_venue_age_after_delivery(self):
        rows = [trade(-500_000, 400, lag=400_000), trade(-300_000, 400, lag=250_000),
                trade(-250_000, 200, -1, lag=250_000)]
        valid = books(leader=[quote(-250_000, lag=250_000)], target=[quote(-750_000, lag=750_000)])
        result = scan(rows, valid)
        self.assertEqual(result.signals.times.tolist(), [T])
        self.assertEqual(feature(result, "trade_age_ms"), 250)
        self.assertEqual(feature(result, "binance_age_ms"), 250)
        self.assertEqual(feature(result, "hl_age_ms"), 750)
        for pair in (books(leader=[quote(-250_001)]), books(target=[quote(-750_001)]),
                     books(target=[quote(0, bid=99.95, ask=100.05)])):
            self.assertFalse(scan(rows, pair).signals.times.size)
        for changed in ([trade(-500_001, 400, lag=400_000), *rows[1:]],
                        [*rows[:2], trade(-250_001, 200, -1, lag=250_001)]):
            self.assertFalse(scan(changed, valid).signals.times.size)

    def test_exact_five_bp_spread_and_one_bp_log_move_are_inclusive(self):
        for sign in (-1, 1):
            for bps, early in ((1., True), (1.001, False)):
                mid = 100 * np.exp(sign * bps / 10_000)
                pair = books(leader=[quote(0, bid=mid - .01, ask=mid + .01)],
                             target=[quote(0, bid=99.975, ask=100.025)])
                result = scan(burst(sign=sign), pair)
                self.assertEqual(result.early.tolist(), [early])
                self.assertAlmostEqual(feature(result, "hl_spread_bps"), 5.)
                self.assertAlmostEqual(feature(result, "binance_250ms_bps"), bps)

    def test_blocked_burst_consumes_cooldown_and_early_flag_is_symmetric(self):
        for sign in (1, -1):
            price = 100 + .02 * sign
            pair = books(leader=[quote(0, bid=price - .01, ask=price + .01),
                                 quote(500_000), quote(1_000_000)],
                         target=[quote(0, a=.5, b=.5), quote(500_000), quote(1_000_000)])
            result = scan(burst(sign=sign) + burst(500_000) + burst(1_000_000), pair, stop=1_000_001)
            self.assertEqual(result.signals.usable, 3)
            self.assertEqual(result.signals.times.tolist(), [T, T + 1_000_000])
            self.assertEqual(result.signals.liquid.tolist(), [False, True])
            self.assertEqual(result.early.tolist(), [False, True])
            self.assertGreater(feature(result, "binance_250ms_bps"), 1.)

    def test_reject_invalid_trade_delivery_or_venue_time_book(self):
        for rows in ([trade(0, 400), trade(-100, 500)], [trade(0, 500, lag=-1)], [trade(0, 500, 0)]):
            with self.assertRaises(ValueError):
                scan(rows)
        pair = books(leader=[quote(-1, lag=1)])
        pair["TSLAUSDT"] = Book.executed(pair["TSLAUSDT"].rows)
        with self.assertRaisesRegex(ValueError, "observed books"):
            scan(burst(), pair)


class LiquidityTests(unittest.TestCase):
    def inspect(self, rows):
        return liquidity(book(rows), np.array([T, T]), np.array([1, -1]))

    def test_simultaneous_updates_last_wins_and_half_size_is_rejected(self):
        history = [quote(-500_001, a=10), quote(-500_000), quote(-100_000, b=100),
                   quote(-100_000, b=4), quote(-5_000, lag=5_000, a=2, b=2.01),
                   quote(-1, lag=2, b=.1)]
        liquid, (_, _, retained, missing) = self.inspect(history)
        self.assertEqual(liquid.tolist(), [False, True])
        np.testing.assert_allclose(retained, [.5, 2.01 / 4])
        self.assertFalse(missing.any())
        self.assertEqual(self.inspect([quote(-500_000), quote(0, b=1, a=1)])[0].tolist(), [False, False])
        self.assertEqual(self.inspect([quote(-500_000, a=1, b=1)])[0].tolist(), [True, False])

    def test_repricing_is_side_specific_and_retention_only_uses_current_price(self):
        original = quote(-500_000, bid=100, ask=100.01, b=100, a=100)
        partial = quote(-50_000, bid=99.98, ask=100.04, b=5, a=5)
        liquid, (_, worse, retained, _) = self.inspect([original, partial, quote(0, bid=99.98, ask=100.04)])
        np.testing.assert_allclose(retained, [.8, .8])
        np.testing.assert_allclose(worse, [10_000 * .03 / 100.01, 2])
        self.assertEqual(liquid.tolist(), [False, True])
        self.assertEqual(self.inspect([original, quote(0, bid=99.97, ask=100.02)])[0].tolist(), [True, False])

    def test_stale_interval_between_valid_endpoints_disqualifies_history(self):
        # The older quote was 1.99 seconds old at the window start. The
        # refresh must arrive by its two-second expiry to keep full coverage.
        beginning = quote(-2_490_000)
        boundary = [beginning, quote(-490_000), quote(0)]
        delayed = [beginning, quote(-490_000, lag=1), quote(0)]
        self.assertTrue(self.inspect(boundary)[0].all())
        liquid, (_, _, _, missing) = self.inspect(delayed)
        self.assertFalse(liquid.any())
        self.assertTrue(missing.all())
        venue = Book.executed(book(delayed).rows)
        with self.assertRaises(ValueError):
            liquidity(venue, np.array([T]), np.array([1]))

    def test_incomplete_or_invalid_window_abstains(self):
        for rows in ([quote(-499_999)], [quote(-750_001)],
                     [quote(-500_000), quote(-20_000, b=np.nan), quote(0)],
                     [quote(-500_000), quote(-100_000, ask=99.99), quote(0)]):
            liquid, (_, _, _, missing) = self.inspect(rows)
            self.assertFalse(liquid.any())
            self.assertTrue(missing.all())


if __name__ == "__main__":
    unittest.main()
