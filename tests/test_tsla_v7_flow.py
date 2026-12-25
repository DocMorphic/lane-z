"""Receipt-time queue diagnostics and earlier TSLA order-flow decisions."""

import unittest

import numpy as np

from lane_z.data import BPS, Book, QUOTE_DTYPE
from lane_z.tsla_v7_flow import flow, precursor


T = 20_000_000


def quote(at, b=1, a=1, bid=400, ask=400.02, lag=0):
    return T + at, T + at + lag, bid, ask, b, a


def books(leader=None, target=None):
    rows = {
        "TSLA": target or [quote(-500_000), quote(-50_000)],
        "TSLAUSDT": leader or [quote(-250_000, 1, 3), quote(-5_000, 3, 1)],
    }
    return {key: Book.observed(np.array(arr, dtype=QUOTE_DTYPE)) for key, arr in rows.items()}


class QueueTests(unittest.TestCase):
    def test_signed_diagnostics_and_visible_size_on_each_side(self):
        target = [quote(-500_000, 3, 2), quote(-50_000, 6, 1)]
        rows = flow(books(target=target), [T, T], [1, -1])
        np.testing.assert_array_equal(rows["binance_flow"], [2., -2.])
        np.testing.assert_array_equal(rows["binance_imbalance"], [.5, -.5])
        np.testing.assert_array_equal(rows["hl_size_change"], [-.5, 1.])
        np.testing.assert_array_equal(rows["hl_move_bps"], [0., 0.])
        np.testing.assert_array_equal(rows["binance_move_bps"], [0., 0.])

    def test_price_transitions_normalize_by_mean_one_sided_quantity(self):
        leader = [quote(-250_000, 1, 2), quote(-100_000, 2, 4, 401, 401.02),
                  quote(-50_000, 3, 4, 401, 401.02)]
        target = [quote(-500_000), quote(-30_000, bid=400, ask=400.03)]
        pair = books(leader, target)
        rows = flow(pair, [T, T], [1, -1])
        # Improvement adds two to the bid, removes two at the old ask,
        # then adds another one to the bid. Mean queue = (1.5+3+3.5)/3.
        self.assertAlmostEqual(rows["binance_flow"][0], 5 / (8 / 3))
        self.assertAlmostEqual(rows["binance_move_bps"][1], -BPS * np.log(401.01 / 400.01))
        self.assertAlmostEqual(rows["hl_move_bps"][0], BPS * np.log(400.03 / 400.02))
        self.assertTrue(np.isnan(rows["hl_size_change"][0]))
        self.assertEqual(rows["hl_size_change"][1], 0)
        self.assertEqual(len(precursor(pair, T, T + 1).times), 0)

    def test_both_directions_at_exact_one_queue_and_deduplication(self):
        for side in (1, -1):
            init = quote(-250_000, 2, 2)
            move = quote(-10_000, 2 + side, 2 - side)
            same = quote(50_000, 2 + side, 2 - side)
            more = quote(100_000, 2 + 1.5 * side, 2 - 1.5 * side)
            signal = precursor(books([init, move, same, more]), T, T + 200_000)
            self.assertEqual(signal.events, 4)
            np.testing.assert_array_equal(signal.times, [T, T + 100_000])
            np.testing.assert_array_equal(signal.direction, [side, side])
            np.testing.assert_array_equal(signal.forecast, [side, 1.5 * side])
            self.assertTrue(signal.liquid.all())

    def test_equal_receipts_use_the_final_state_and_exclude_left_boundary_events(self):
        starts = [quote(-500_000, 1, 3), quote(-250_000, 2, 2)]
        both = [quote(-15_000, 2, 2, 401, 401.02, lag=5_000), quote(-10_000, 3, 1)]
        rows = books(starts + both)
        self.assertEqual(flow(rows, [T], 1)["binance_flow"][0], 1.)
        np.testing.assert_array_equal(precursor(rows, T, T + 1).times, [T])
        self.assertEqual(flow(rows, [T + 240_000], 1)["binance_flow"][0], 0.)

    def test_only_delivered_updates_matter(self):
        before = quote(-250_000, 1, 3)
        delayed = quote(-10_000, 3, 1, lag=10_001)
        pending = books([before, delayed])
        flat = books([before])
        for name, val in flow(pending, [T], [1]).items():
            np.testing.assert_array_equal(val, flow(flat, [T], [1])[name])
        self.assertEqual(len(precursor(pending, T, T + 1).times), 0)
        np.testing.assert_array_equal(precursor(pending, T, T + 100_000).times, [T + 50_000])
        delayed_drop = books(target=[quote(-500_000), quote(-1, a=.2, lag=2)])
        np.testing.assert_array_equal(precursor(delayed_drop, T, T + 1).times, [T])
        self.assertEqual(len(precursor(delayed_drop, T + 1, T + 2).times), 0)
        pending["TSLAUSDT"] = Book.executed(pending["TSLAUSDT"].rows)
        with self.assertRaisesRegex(ValueError, "observed books"):
            flow(pending, [T], 1)

    def test_reject_round_trip_in_price_or_size_and_wrong_direction(self):
        good = books()
        self.assertEqual(len(precursor(good, T, T + 1).times), 1)
        for pair in (
            books([quote(-250_000, 1, 3), quote(-100_000, bid=399), quote(-5_000, 3, 1)]),
            books([quote(-250_000, 1, 9), quote(-5_000, 5, 5)]),
            books(target=[quote(-500_000), quote(-200_000, a=.5), quote(-5_000)]),
            books(target=[quote(-500_000), quote(-200_000, ask=401), quote(-5_000)]),
            books(target=[quote(-500_000, ask=401), quote(-5_000, ask=401)]),
            books(target=[quote(-500_001)]),
            books([quote(-400_000, 1, 3), quote(-300_000, 3, 1), quote(-290_000, 6, 1, lag=100_000)]),
        ):
            self.assertEqual(len(precursor(pair, T, T + 1).times), 0)

    def test_missing_history_and_invalid_intervening_quotes_are_unknown(self):
        pair = books([quote(-250_000, 1, 3), quote(-70_000, b=np.nan), quote(-10_000, 3, 1)],
                     [quote(-5_000)])
        rows = flow(pair, [T], 1)
        self.assertEqual(rows["binance_imbalance"][0], .5)
        for k in ("binance_flow", "binance_move_bps", "hl_size_change", "hl_move_bps"):
            self.assertTrue(np.isnan(rows[k][0]))
        self.assertEqual(len(precursor(pair, T, T + 1).times), 0)
        for val in flow(pair, [], []).values():
            self.assertEqual(val.shape, (0,))
        self.assertEqual(len(precursor(pair, T, T).times), 0)
        with self.assertRaises(ValueError):
            flow(pair, [T, T], [1])


if __name__ == "__main__":
    unittest.main()
