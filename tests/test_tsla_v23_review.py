"""Reconcile profitable openings and rejected orders without private market archives."""

import json
import unittest
from copy import deepcopy

from lane_z.tsla_v23 import FOLDER, MAIN
from lane_z.tsla_v23_review import check_rows, review
from test_tsla_v21_labels import COSTS, fill, interval, order


class ExposureTests(unittest.TestCase):
    def setUp(self):
        self.path = interval([order(1, 650, 2000, 400, 40), order(-1, 1600, 3000, 401, 15)],
                             [fill(1, 2000, 400, 40), fill(-1, 3000, 401, 15), fill(-1, 4000, 398, 25, False)])
        self.path.update(stop=300_000_000, counts={"rejected": 1})
        cash = .015 - (6+6.015)*.00008 - .05 - 10*.00008 - 9.95*.00014
        yes, no = [.1, .6, 2.], [.01, .5, -1.]
        self.rows = [[0, 1, 400, 1, cash, cash*500, yes, no, True, False],
                     [1_000_000, -1, 401, 0, 0., 0., yes, no, True, False],
                     [2_000_000, 1, 399, 0, 0., 0., yes, no, True, False]]

    def test_partial_mixed_exit_offset_and_rejection(self):
        result = check_rows([self.path], self.rows, COSTS, .02, filtered=True)
        self.assertEqual([result[k] for k in ("rested", "rejected", "any_fill", "openings", "wins")],
                         [2, 1, 2, 1, 0])
        self.assertAlmostEqual(result["net_usd"], self.rows[0][4])

    def test_reject_incomplete_duplicate_incorrect_cash_and_veto(self):
        for changed in [self.rows[1:], self.rows*2]:
            with self.assertRaises(ValueError):
                check_rows([self.path], changed, COSTS, .02, filtered=True)
        for column, value in [(0, 1), (2, 405.), (3, 0), (4, 0.), (5, 0.), (8, False), (9, True)]:
            changed = deepcopy(self.rows)
            changed[0][column] = value
            with self.assertRaises(ValueError):
                check_rows([self.path], changed, COSTS, .02, filtered=True)
        bad = dict(self.path, failure="unknown_book")
        with self.assertRaises(ValueError):
            check_rows([bad], self.rows, COSTS, .02, filtered=False)
        self.assertFalse(check_rows([bad], [], COSTS, .02, filtered=False))


class PublishedTests(unittest.TestCase):
    def test_ledgers_reconcile(self):
        result = review(FOLDER / "replay")
        published = json.loads((FOLDER / "review.json").read_bytes())
        self.assertEqual(result, published)
        self.assertAlmostEqual(result["proposals"]["entries"]["net_usd"],
                               result["primary"]["matched"][MAIN]["net_usd"])
