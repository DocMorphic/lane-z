"""Reconcile entry-level diagnostics, costs and missing intervals."""

import unittest
from math import isclose

from lane_z.tsla_v20 import BASE, MAIN
from lane_z.tsla_v20_review import entries, matched, returned_orders, review


class EntryReviewTests(unittest.TestCase):
    def setUp(self):
        self.costs = dict(maker_fee_bps=.3, taker_fee_bps=.9, slippage_bps=.5)
        self.rows = [[0, 0, 1, 0, 0, -1, -2, 1, 0],
                     [2_000_000, 0, 0, 0, 2, 0, -1, 1, 0]]
        self.path = dict(start=0, stop=8_000_000, failure=None, orders=[
            dict(side=1, placed=2_650_000, end=3_000_000, filled=30),
            dict(side=-1, placed=2_650_000, end=4_000_000, filled=10)], fills=[
            dict(maker=True, side=1, time=3_000_000, lots=30, usd=12),
            dict(maker=True, side=-1, time=4_000_000, lots=10, usd=4.01),
            dict(maker=False, side=-1, time=6_000_000, lots=20, usd=7.98)])

    def test_return_requires_recent_flat_withdrawal_and_new_order(self):
        self.assertEqual(returned_orders(self.path, self.rows), {(2_650_000, 1)})
        for index, value in ((1, 30), (2, 1), (5, -1)):
            rows = [r[:] for r in self.rows]
            rows[-1][index] = value
            self.assertFalse(returned_orders(self.path, rows))
        self.rows[0][1] = -50
        self.assertFalse(returned_orders(self.path, self.rows))

    def test_return_counts_actual_accepted_orders_and_two_leg_costs(self):
        stats = entries(self.path, self.rows, self.costs)
        self.assertEqual((stats["returned_orders"], stats["returned_filled_orders"]), (1, 1))
        self.assertEqual((stats["returned_lots"], stats["other_lots"]), (30, 0))
        self.assertAlmostEqual(stats["returned_net_usd"], -.01 - 16.01*.00008 - 7.98*.00014)
        self.path["failure"] = "unknown_book"
        with self.assertRaises(ValueError):
            entries(self.path, self.rows, self.costs)

    def test_unmatched_intervals_are_not_zero_pnl(self):
        first = dict(start=0, stop=10, failure=None)
        second = dict(first, failure="unknown_book")
        daily = {"d": {"intervals": {MAIN: [first], BASE: [second]}}}
        self.assertEqual(matched(daily, ("d",), BASE), {})


class PublishedReview(unittest.TestCase):
    def test_diagnostics_reconcile(self):
        result = review()
        profit = result["daily_net_usdc"]
        self.assertEqual(len(profit) + len(result["incomplete"]), 20)
        all_days = result["complete_dates_only"]
        self.assertTrue(isclose(sum(profit.values()), all_days["net_usd"], abs_tol=1e-9))
        entries_by_type = result["by_entry"]
        paired = result["by_close"]
        self.assertEqual(entries_by_type.get("returned_lots", 0) + entries_by_type.get("other_lots", 0),
                         paired.get("resting_lots", 0) + paired.get("forced_lots", 0))
        self.assertLessEqual(entries_by_type.get("returned_filled_orders", 0), all_days["filled_orders"])
