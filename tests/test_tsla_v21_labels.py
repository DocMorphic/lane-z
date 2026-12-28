"""Synthetic entry attribution, partial closes, delayed reports and invalid lifetimes."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from lane_z.tsla_v21_labels import labels


COSTS = dict(maker_fee_bps=.3, taker_fee_bps=.9, slippage_bps=.5, lot_size=.001)


def order(side, placed, end, price, filled):
    return dict(side=side, placed=placed*1000, end=end*1000, price=price, filled=filled)


def fill(side, stamp, price, lots, maker=True):
    return dict(side=side, time=stamp*1000, usd=price*lots/1000, lots=lots, maker=maker)


def interval(orders, fills):
    return dict(start=0, stop=10_000_000, failure=None, orders=orders, fills=fills)


class LabelTests(unittest.TestCase):
    def test_partial_entries_mixed_closes_and_profitable_forced_cost(self):
        path = interval([order(1, 650, 2000, 400, 40), order(-1, 1600, 3000, 401, 15)],
                        [fill(1, 1000, 400, 10), fill(1, 2000, 400, 30),
                         fill(-1, 2500, 401, 15), fill(-1, 4000, 402, 25, False)])
        before = deepcopy(path)
        row, = labels(path, COSTS)
        self.assertEqual(path, before)
        self.assertEqual(set(row), {"sent", "side", "price", "opened_lots", "forced_lots",
                                    "forced_cost_usd", "passive_net_usd"})
        self.assertEqual((row["sent"], row["side"], row["price"]), (0, 1, 400))
        self.assertEqual((row["opened_lots"], row["forced_lots"]), (40, 25))
        self.assertAlmostEqual(row["passive_net_usd"], .015 - (6 + 6.015)*.00008)
        self.assertAlmostEqual(row["forced_cost_usd"], -.05 + 10*.00008 + 10.05*.00014)

    def test_same_block_reversal_labels_only_opening_lots_in_ledger_order(self):
        path = interval([order(1, 500, 1400, 400, 10), order(-1, 500, 1400, 401, 35)],
                        [fill(1, 1400, 400, 10), fill(-1, 1400, 401, 35), fill(1, 3500, 403, 25, False)])
        sell, buy = labels(path, COSTS)
        self.assertEqual([(r["sent"], r["side"], r["opened_lots"], r["forced_lots"]) for r in (sell, buy)],
                         [(0, -1, 25, 25), (0, 1, 10, 0)])
        self.assertAlmostEqual(sell["forced_cost_usd"], .05 + 10.025*.00008 + 10.075*.00014)
        self.assertAlmostEqual(buy["passive_net_usd"], .01 - 8.01*.00008)
        self.assertEqual((sell["passive_net_usd"], buy["forced_cost_usd"]), (0, 0))
        path["fills"][:2] = reversed(path["fills"][:2])
        row, = labels(path, COSTS)
        self.assertEqual((row["side"], row["opened_lots"], row["forced_lots"]), (-1, 35, 25))

    def test_fifo_two_entry_orders_and_old_fill_in_replacement_block(self):
        path = interval([order(1, 1000, 2700, 400, 20), order(1, 2700, 3800, 399, 20),
                         order(-1, 3750, 4900, 401, 25)],
                        [fill(1, 2700, 400, 20), fill(1, 3200, 399, 20),
                         fill(-1, 4100, 401, 25), fill(-1, 5800, 397, 15, False)])
        old, new = labels(path, COSTS)
        self.assertEqual((old["sent"], old["forced_lots"], old["opened_lots"]), (0, 0, 20))
        self.assertEqual((new["sent"], new["forced_lots"], new["opened_lots"]), (2_000_000, 15, 20))
        self.assertAlmostEqual(old["passive_net_usd"], .02 - 16.02*.00008)
        self.assertAlmostEqual(new["passive_net_usd"], .01 - 4*.00008)
        self.assertAlmostEqual(new["forced_cost_usd"], .03 + 5.985*.00008 + 5.955*.00014)

    def test_unfilled_orders_do_not_count_as_safe_entries(self):
        self.assertEqual(labels(interval([order(-1, 500, 5400, 405, 0)], []), COSTS), [])
        self.assertEqual(labels(interval([], []), COSTS), [])

    def test_unresolved_unbalanced_or_inconsistent_fills_raise(self):
        path = interval([order(1, 500, 1900, 400, 20)],
                        [fill(1, 1800, 400, 20), fill(-1, 2800, 401, 20, False)])
        first, last = path["fills"]
        for bad in [dict(path, failure="unknown_book"), dict(path, orders=[]),
                    dict(path, fills=[first]), dict(path, fills=[dict(first, time=500_000), last]),
                    dict(path, fills=[dict(first, time=1_950_000), last]),
                    dict(path, fills=[dict(first, usd=7), last]),
                    dict(path, orders=[order(1, 500, 1900, 400, 21)]),
                    dict(path, orders=[*path["orders"], order(1, 1500, 2200, 401, 0)])]:
            with self.subTest(path=bad), self.assertRaises(ValueError):
                labels(bad, COSTS)

    @patch("lane_z.tsla_v21_labels.pair_fills")
    def test_independent_reconciliation_fails_on_changed_cost(self, reference):
        reference.return_value = dict(forced_lots=0, resting_lots=0, forced_net_usd=1, resting_net_usd=0)
        with self.assertRaises(ValueError):
            labels(interval([], []), COSTS)
