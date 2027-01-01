"""Synthetic confirmed-inventory accounting and delayed exit labels."""

from copy import deepcopy
import json
import unittest

import numpy as np

from lane_z.tsla_v10_replay import ACK
from lane_z.tsla_v16_review import pair_fills
from lane_z.tsla_v24_lots import outcome, position
from test_tsla_v21_labels import COSTS, fill


class LotTests(unittest.TestCase):
    def test_fifo_partial_remainder_and_inclusive_ack(self):
        fills = [fill(1, 1000, 390, 5), fill(1, 1100, 400, 10), fill(1, 1200, 401, 20),
                 fill(-1, 1300, 402, 9)]
        before = deepcopy(fills)
        t = 1_300_000 + ACK
        pos = position(fills, np.int64(26), np.int64(t), COSTS)
        self.assertEqual(fills, before)
        self.assertEqual(set(pos), {"side", "lots", "first_us", "last_us", "notional_usd", "entry_cash_usd"})
        self.assertEqual((pos["side"], pos["lots"], pos["first_us"], pos["last_us"]),
                         (1, 26, 1_100_000, 1_200_000))
        self.assertAlmostEqual(pos["notional_usd"], 2.4 + 8.02)
        self.assertAlmostEqual(pos["entry_cash_usd"], -(2.4 + 8.02)*1.00008)
        json.dumps(pos, allow_nan=False)
        with self.assertRaises(ValueError):
            position(fills, 26, t-1, COSTS)

    def test_mixed_closes_match_independent_fifo_reference(self):
        for side in (-1, 1):
            fills = [fill(side, 1000, 400, 20), fill(side, 1100, 402, 30)]
            pos = position(fills, side*50, 1_100_000 + ACK, COSTS)
            # This first exit happened before the decision but its report was still in flight.
            future = [fill(-side, 1101, 403, 10), fill(-side, 2000, 399, 40, False)]
            reference = pair_fills(fills + future, COSTS)
            self.assertAlmostEqual(outcome(pos, future, COSTS),
                                   reference["resting_net_usd"] + reference["forced_net_usd"])

    def test_same_block_reversal_and_additions_do_not_capture_extra_pnl(self):
        fills = [fill(1, 1000, 390, 10), fill(-1, 1000, 400, 15), fill(-1, 1200, 402, 5)]
        pos = position(fills, -10, 1_200_000 + ACK, COSTS)
        self.assertEqual((pos["side"], pos["lots"]), (-1, 10))
        self.assertAlmostEqual(pos["entry_cash_usd"], 4.01*.99992)
        future = [fill(-1, 1700, 420, 20), fill(1, 1900, 399, 3),
                  fill(1, 1900, 398, 30), fill(-1, 2000, 450, 3)]
        self.assertAlmostEqual(outcome(pos, future, COSTS), 4.01*.99992 - (1.197 + 2.786)*1.00008)

    def test_forced_close_is_prorated_after_same_side_addition(self):
        pos = position([fill(1, 1000, 400, 10)], 10, 2_000_000, COSTS)
        future = [fill(1, 2000, 450, 40), fill(-1, 3000, 401, 50, False)]
        self.assertAlmostEqual(outcome(pos, future, COSTS), 4.01*.99986 - 4*1.00008)

    def test_reject_bad_balance_fill_and_costs(self):
        leg = fill(1, 1000, 400, 10)
        for qty in (0, 1, -10, 10., True):
            with self.assertRaises(ValueError):
                position([leg], qty, 2_000_000, COSTS)
        for bad in (dict(lots=0), dict(lots=10.), dict(side=True), dict(usd=0),
                    dict(usd=np.nan), dict(time=-1), dict(maker=1)):
            with self.assertRaises(ValueError):
                position([{**leg, **bad}], 10, 2_000_000, COSTS)
        with self.assertRaises(ValueError):
            position([leg, fill(1, 999, 401, 1)], 11, 2_000_000, COSTS)
        for fees in (dict(COSTS, slippage_bps=-1.), dict(COSTS, maker_fee_bps=np.inf), {}):
            with self.assertRaises(ValueError):
                position([leg], 10, 2_000_000, fees)

    def test_reject_unclosed_original_lots_or_bad_exit_order(self):
        pos = position([fill(1, 1000, 400, 10)], 10, 2_000_000, COSTS)
        for future in ([], [fill(-1, 2000, 399, 9)], [fill(-1, 1000, 399, 10)],
                       [fill(-1, 2000, 399, 5), fill(-1, 1999, 400, 5)]):
            with self.assertRaises(ValueError):
                outcome(pos, future, COSTS)
        with self.assertRaises(ValueError):
            outcome(dict(pos, lots=0), [], COSTS)
