"""Synthetic V22 order-level selection, venue checks and FIFO cash attribution."""

import json
import unittest

import numpy as np

from lane_z.tsla_v22_audit import audit
from test_tsla_v11_replay import U
from test_tsla_v21_labels import COSTS, fill, interval, order


class JoinAuditTests(unittest.TestCase):
    def test_signed_move_is_one_vote_per_order_and_marks_do_not_filter_cash(self):
        path = interval([order(1, 650, 2000, 400, 40), order(-1, 1600, 3000, 401, 15),
                         order(1, 3000, 4000, 402, 0), order(-1, 4800, 5800, 404, 0)],
                        [fill(1, 1000, 400, 10), fill(1, 2000, 400, 30),
                         fill(-1, 2500, 401, 15), fill(-1, 4000, 402, 25, False)])
        requested = {(0, 1): 400, (U, -1): 401, (2*U, 1): 402, (4*U, -1): 404, (5*U, 1): 405}
        marks = {(U, -1): (1_600_000, 400, 401.01, np.float64(3.)),
                 (2*U, 1): (3_000_000, 402.01, 402.02, 5.), (4*U, -1): (4_800_000, 403, 404, -2.),
                 (5*U, 1): (5_500_000, 404, 405, -4.)}
        result = audit([path], requested, marks, COSTS)
        json.dumps(result, allow_nan=False)
        self.assertEqual((result["requested"], result["rejected"], result["unknown_marks"]), (5, 1, 1))
        self.assertEqual((result["rested"], result["filled"], result["filled_lots"]), (4, 2, 55))
        for group, expected in (("rested", (3, 2, 2, 4.)), ("filled", (1, 1, 0, -3.))):
            self.assertEqual(tuple(result[group + k] for k in
                                   ("_marked", "_at_touch_or_better", "_favorable", "_move_bps_sum")), expected)
        self.assertEqual((result["openings"], result["opened_lots"], result["forced_lots"]), (1, 40, 25))
        self.assertAlmostEqual(result["passive_net_usd"], .015 - (6 + 6.015)*.00008)
        self.assertAlmostEqual(result["forced_net_usd"], .05 - 10*.00008 - 10.05*.00014)
        self.assertEqual(result["net_usd"], result["passive_net_usd"] + result["forced_net_usd"])

    def test_reversal_excludes_closing_portion_and_unrequested_opening(self):
        path = interval([order(1, 500, 1400, 400, 10), order(-1, 500, 1400, 401, 35)],
                        [fill(1, 1400, 400, 10), fill(-1, 1400, 401, 35), fill(1, 3500, 403, 25, False)])
        result = audit([path], {(0, -1): 401}, {(0, -1): (500_000, 400, 401, -1.)}, COSTS)
        self.assertEqual((result["filled_lots"], result["opened_lots"], result["forced_lots"]), (35, 25, 25))
        self.assertEqual((result["filled_favorable"], result["passive_net_usd"]), (1, 0.))
        self.assertAlmostEqual(result["net_usd"], -.05 - 10.025*.00008 - 10.075*.00014)

    def test_skipped_and_unmarked_requests_are_distinct_and_additive(self):
        good = dict(interval([], []), counts=dict(rejected=1))
        bad = dict(start=10*U, stop=20*U, failure="unknown_book")
        left = audit([good], {(0, 1): 400}, {}, COSTS)
        right = audit([bad], {(10*U, -1): 401}, {}, COSTS)
        both = audit([good, bad], {(0, 1): 400, (10*U, -1): 401}, {}, COSTS)
        self.assertEqual(both, {k: left[k] + right[k] for k in both})
        self.assertEqual((both["skipped_requests"], both["requested"], both["rejected"], both["unknown_marks"]),
                         (1, 1, 1, 1))
        self.assertFalse(any(audit([], {}, {}, COSTS).values()))

    def test_inconsistent_send_price_clock_or_post_only_outcome_raises(self):
        path = dict(interval([order(1, 500, 1400, 400, 0)], []), counts={})
        for key, price, marks in [((0, 1), 401, {}), ((10*U, 1), 400, {}), ((U, 1), 400, {}),
                                  ((1, 1), 400, {}), ((0, 1), 400, {(0, 1): (500_001, 400, 401, 0.)}),
                                  ((0, 1), 400, {(0, 1): (500_000, 399, 400, 0.)}),
                                  ((0, 1), 400, {(0, 1): (500_000, 400, 401, np.nan)})]:
            with self.subTest(key=key, price=price, marks=marks), self.assertRaises(ValueError):
                audit([path], {key: price}, marks, COSTS)
        for at, bid in ((499_999, 401), (1_000_001, 401), (500_000, 400)):
            with self.assertRaises(ValueError):
                audit([interval([], [])], {(0, -1): 401}, {(0, -1): (at, bid, 402, 0.)}, COSTS)
