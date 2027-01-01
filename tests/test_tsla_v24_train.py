"""Synthetic hold-versus-exit comparisons at confirmed V24 decision times."""

from copy import deepcopy
import unittest

from lane_z.data import BPS
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_v10_replay import ACK
from lane_z.tsla_v24_train import comparisons
from test_tsla_v11_replay import T, U
from test_tsla_v21_labels import COSTS
from test_tsla_v24_branch import AT, STOP, resting, snapshot


def leg(time, side, price, lots, maker=True):
    return dict(time=time, side=side, lots=lots, usd=price*lots/1000, maker=maker)


class ComparisonTests(unittest.TestCase):
    def test_confirmed_remainder_and_inflight_exit_share_one_denominator(self):
        cutoff = AT - ACK
        book, local = snapshot([AggressiveTrade(cutoff+1, cutoff+10, 1, 250., 20)])
        # The sale exactly at cutoff closes the older buy. The next sale has not been reported.
        fills = [leg(T+U, 1, 249., 10), leg(T+U+1, 1, 250., 50), leg(cutoff, -1, 249.9, 10),
                 leg(cutoff+1, -1, 250., 20), leg(AT+2*U, -1, 250.30, 30)]
        path = dict(start=T, stop=STOP, failure=None, fills=fills)
        check = dict(t=AT, inventory=50, confirmed=3, notional_usd=12.5, x=[1.], episode="one")
        snapshots = {AT: {-1: resting(-1)}}
        original = deepcopy((path, check, snapshots))
        row, = comparisons([path], {AT: check}, snapshots, book, local, COSTS)
        self.assertEqual((path, check, snapshots), original)
        self.assertEqual({k: row[k] for k in check}, check)
        common = -12.5*1.00008 + 5*.99992
        self.assertAlmostEqual(row["hold_bps"], (common + .03*250.30*.99992)*BPS/12.5)
        self.assertAlmostEqual(row["exit_bps"], (common + .03*249.98*.99986)*BPS/12.5)

    def test_censor_immediate_exit_at_stop_but_keep_observed_short_hold(self):
        book, local = snapshot()
        fills = [leg(AT-ACK, -1, 251., 50), leg(AT+1, 1, 249., 50)]
        check = dict(t=AT, inventory=-50, confirmed=1, notional_usd=12.55)
        for extra in (0, 1):
            path = dict(start=T, stop=AT+500_000+extra, failure=None, fills=fills)
            row, = comparisons([path], {AT: check}, {AT: {}}, book, local, COSTS)
            self.assertAlmostEqual(row["hold_bps"], (12.55*.99992 - 12.45*1.00008)*BPS/12.55)
            if extra:
                self.assertAlmostEqual(row["exit_bps"], (12.55*.99992 - 12.5*1.00014)*BPS/12.55)
            else:
                self.assertIsNone(row["exit_bps"])

    def test_failed_intervals_and_outside_checks_do_not_require_snapshots(self):
        book, local = snapshot()
        failed = dict(start=T-U, stop=T, failure="unknown_book")
        path = dict(start=T, stop=STOP, failure=None,
                    fills=[leg(AT-ACK, 1, 250., 50), leg(AT+U, -1, 249., 50, False)])
        check = dict(t=AT, inventory=50, confirmed=1, notional_usd=12.5)
        decisions = {T-U: {}, T-1: {}, AT: check, STOP: {}}
        row, = comparisons([failed, path], decisions, {AT: {}}, book, local, COSTS)
        self.assertEqual(row["t"], AT)
        self.assertAlmostEqual(row["hold_bps"], (-12.5*1.00008 + 12.45*.99986)*BPS/12.5)

    def test_reject_inconsistent_prefix_balance_and_unclosed_hold(self):
        book, local = snapshot()
        check = dict(t=AT, inventory=50, confirmed=1, notional_usd=12.5)
        fills = [leg(AT-ACK, 1, 250., 50), leg(AT-ACK+1, -1, 251., 30), leg(AT+U, -1, 250., 20)]
        path = dict(start=T, stop=STOP, failure=None, fills=fills)
        for changes in (dict(t=AT+1), dict(confirmed=-2), dict(confirmed=0), dict(confirmed=2, inventory=20, notional_usd=5.),
                        dict(confirmed=3), dict(inventory=49), dict(notional_usd=12.4)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                comparisons([path], {AT: {**check, **changes}}, {AT: {}}, book, local, COSTS)
        with self.assertRaises(ValueError):
            comparisons([dict(path, fills=fills[:-1])], {AT: check}, {AT: {}}, book, local, COSTS)
