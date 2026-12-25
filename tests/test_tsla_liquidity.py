import unittest

import numpy as np

from lane_z.data import QUOTE_DTYPE
from lane_z.tsla_liquidity import liquidity_mask


def quote(venue, receipt, bid_size=1, ask_size=1):
    return venue, receipt, 100, 101, bid_size, ask_size


def books(target, leader):
    return {"TSLA": np.array(target, dtype=QUOTE_DTYPE), "TSLAUSDT": np.array(leader, dtype=QUOTE_DTYPE)}


class LiquidityTests(unittest.TestCase):
    def test_long_and_short_use_opposite_sides_across_venues(self):
        rich = quote(1, 1)
        thin_bid = quote(1, 1, bid_size=0.1)
        thin_ask = quote(1, 1, ask_size=0.1)
        for target, leader, expected in (
            (rich, rich, [True, True]),
            (thin_bid, rich, [True, False]),
            (thin_ask, rich, [False, True]),
            (rich, thin_bid, [False, True]),
            (rich, thin_ask, [True, False]),
        ):
            result = liquidity_mask(books([target], [leader]), [1, 1, 1], [1, -1, 0])
            self.assertEqual(result.tolist(), [*expected, False])

    def test_neither_future_receipt_nor_out_of_order_message_overwrites_the_view(self):
        rows = books(
            [quote(1, 1, ask_size=0.1), quote(4, 6), quote(2, 7, ask_size=0.1)],
            [quote(1, 1), quote(5, 8, bid_size=0.1)],
        )
        self.assertEqual(liquidity_mask(rows, [5, 6, 7, 8], [1] * 4).tolist(), [False, True, True, False])

    def test_age_uses_venue_clock_and_includes_exact_boundary(self):
        rows = books([quote(1, 1)], [quote(1, 240_001), quote(2_000_001, 2_000_001)])
        times = [240_000, 250_001, 250_002, 2_000_001, 2_000_002]
        self.assertEqual(liquidity_mask(rows, times, [-1] * 5).tolist(), [False, True, False, True, False])

    def test_block_invalid_quotes_and_size_orders_by_notional(self):
        rows = books([quote(1, 1)], [quote(1, 1), quote(2, 2, bid_size=np.nan)])
        self.assertEqual(liquidity_mask(rows, [1, 2], [1, 1]).tolist(), [True, False])
        self.assertFalse(liquidity_mask(rows, [1], [1], notional_usd=100.01)[0])
        with self.assertRaises(ValueError):
            liquidity_mask(rows, [1], [1], notional_usd=0)
        with self.assertRaises(ValueError):
            liquidity_mask(rows, [1], [1, -1])


if __name__ == "__main__":
    unittest.main()
