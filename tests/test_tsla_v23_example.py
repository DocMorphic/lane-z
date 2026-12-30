"""A readable forecast for a simulated entry, with returns and sizes in explicit units."""

import json
import unittest

import numpy as np

from lane_z.tsla_v15 import read_ledger
from lane_z.tsla_v23 import DIGEST, FOLDER
from lane_z.tsla_v23_example import describe


class ExampleTests(unittest.TestCase):
    def test_probabilities_and_conditional_cash(self):
        row = [1_000_000, -1, 400, 0, 0., 0., (.1, .6, 2.), None, True, False]
        moves = np.zeros((2, 3, 2))
        moves[0, 2] = [-.1, np.log(2.)]
        result = describe(row, moves, {"lot_size": .001})
        self.assertEqual(result["side"], "sell")
        self.assertEqual(result["proposed_usd"], 20.)
        self.assertAlmostEqual(result["expected_net_usd"], .0004)
        self.assertAlmostEqual(result["p_profitable_open"], .06)
        self.assertEqual(result["post_arrival_forecast"]["120"]["bid"], dict(move_bps=-.1, size_multiplier=2.))
        self.assertFalse(result["outcome"]["opened"])

    def test_example_references_actual_paper_ledger(self):
        example = json.loads((FOLDER / "example.json").read_bytes())
        summary = json.loads((FOLDER / "replay/summary.json").read_bytes())
        day = example["day"]
        ledger = read_ledger(FOLDER / "replay" / f"{day}.json.gz", summary["daily"][day]["ledger_sha256"])
        row = ledger[example["path"]][example["index"]]
        self.assertEqual(example["model_sha256"], DIGEST)
        self.assertEqual(example["p_open"], row[6][0])
        self.assertEqual(example["p_win_given_open"], row[6][1])
        self.assertEqual(example["outcome"]["opening_net_usd"], row[4])
