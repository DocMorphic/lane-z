"""Reconcile V24 exit decisions and opening cash without the original archive."""

import json
import unittest
from unittest.mock import patch

import numpy as np

from lane_z.data import BPS
from lane_z.tsla_v16 import totals
from lane_z.tsla_v24 import BASE, FOLDER, MAIN
from lane_z.tsla_v24_model import fit
from lane_z.tsla_v24_policy import NAMES
from lane_z.tsla_v24_review import check_positions, compare, opening_summary, review
from test_tsla_v11_replay import U
from test_tsla_v21_labels import COSTS, fill, interval


class SyntheticReviewTests(unittest.TestCase):
    def setUp(self):
        model = fit(np.zeros((1, len(NAMES))), [-4.], [-3.], ["sample"])
        self.fitted = dict(model=model, assumptions=COSTS)
        # One confirmed buy, a passive close still in flight, then the remaining taker close.
        fills = [fill(1, 1500, 400, 50), fill(-1, 1501, 401, 20), fill(-1, 3500, 399, 30, False)]
        self.path = dict(interval([], fills), counts={"early_exits": 1})
        self.row = dict(t=2*U, confirmed=1, inventory=50, episode="1500000/0", notional_usd=20.,
                        x=[0.]*len(NAMES), mark_bps=0., prediction=[4., 1.], alert=True, fire=True)
        self.net = -20*1.00008 + 8.02*.99992 + 11.97*.99986

    def test_confirmed_position_and_shadow_outcome(self):
        exits = check_positions([self.path], [self.row], self.fitted, shadow=False)
        self.assertEqual(list(exits), [2*U])
        self.assertAlmostEqual(exits[2*U], self.net)
        baseline = dict(self.path, counts={"protected_checks": 1})
        shadow = dict(self.row, fire=False, hold_bps=self.net*BPS/20)
        self.assertEqual(check_positions([baseline], [shadow], self.fitted, shadow=True), {})
        for wrong in (dict(shadow, hold_bps=0.), dict(shadow, fire=True)):
            with self.assertRaises(ValueError):
                check_positions([baseline], [wrong], self.fitted, shadow=True)

    def test_reject_inconsistent_receipts_positions_forecasts_and_actions(self):
        for changed in (dict(confirmed=2), dict(t=2*U+1), dict(t=10*U), dict(inventory=30),
                        dict(episode="other"), dict(notional_usd=19.), dict(mark_bps=1.),
                        dict(alert=False), dict(fire=False)):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                check_positions([self.path], [{**self.row, **changed}], self.fitted, shadow=False)
        with self.assertRaises(AssertionError):
            check_positions([self.path], [dict(self.row, prediction=[5., 1.])], self.fitted, shadow=False)
        for rows in ([], [self.row]*2):
            with self.assertRaises(ValueError):
                check_positions([self.path], rows, self.fitted, shadow=False)

    def test_unresolved_policy_has_no_exit_cash_or_baseline_label(self):
        failed = dict(self.path, failure="unknown_book", fills=self.path["fills"][:1])
        self.assertEqual(check_positions([failed], [self.row], self.fitted, shadow=False), {})
        with self.assertRaises(ValueError):
            check_positions([failed], [self.row], self.fitted, shadow=True)

    def test_openings_include_zero_without_counting_a_win_or_loss(self):
        self.assertEqual(opening_summary([2., -3., 0., 4., -1.]), dict(
            openings=5, wins=2, losses=2, worst_usd=-3., mean_loss_usd=-2., mean_win_usd=3., net_usd=2.))
        self.assertEqual(opening_summary([]), dict(
            openings=0, wins=0, losses=0, worst_usd=None, mean_loss_usd=None, mean_win_usd=None, net_usd=0.))

    @patch("lane_z.tsla_v24_review.DAYS", ("full", "partial"))
    def test_compare_matches_intervals_and_reconciles_openings(self):
        def part(start, sell):
            return dict(start=start, stop=start+U, failure=None, gross_usd=.05*(sell-400), peak_lots=50,
                        maker_usd=.05*(sell+400), taker_usd=0., both_us=U, bid_us=0, ask_us=0,
                        idle_us=0, filled_orders=2, counts={})

        win, loss, extra = part(0, 401), part(U, 399), part(2*U, 402)
        daily = {"full": {"intervals": {MAIN: [win], BASE: [win]}},
                 "partial": {"intervals": {MAIN: [loss, extra], BASE: [loss, dict(extra, failure="gap")]}}}
        a, b, c = [totals([p])["net_usd"] for p in (win, loss, extra)]
        openings = {"full": {MAIN: [[a]], BASE: [[a]]}, "partial": {MAIN: [[b], [c]], BASE: [[b], None]}}
        exits = {day: {k: [None if row is None else dict(resting_net_usd=sum(row)) for row in rows]
                       for k, rows in cases.items()} for day, cases in openings.items()}
        result = compare(daily, exits, openings, (MAIN, BASE))
        self.assertEqual(result["complete_dates"], ["full"])
        self.assertEqual(result["full"][MAIN]["openings"], 1)
        self.assertEqual(result["matched"][MAIN]["openings"], 2)
        self.assertAlmostEqual(result["matched"][MAIN]["net_usd"], a+b)
        openings["partial"][MAIN][0] = [0.]
        with self.assertRaisesRegex(ValueError, "opening cash"):
            compare(daily, exits, openings, (MAIN, BASE))


class PublishedTests(unittest.TestCase):
    def test_ledgers_reconcile(self):
        self.assertEqual(review(FOLDER / "replay"), json.loads((FOLDER / "review.json").read_bytes()))
