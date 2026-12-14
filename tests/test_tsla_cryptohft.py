import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from lane_z import tsla_cryptohft as archive
from lane_z.data import Book


class CryptoHFTArchiveTest(unittest.TestCase):
    def setUp(self):
        self.path = Path("sample.parquet")
        self.start = 10_000_000

    def test_binance_overlapping_first_update_and_noop_advance_sequence(self):
        messages = [
            (10_000_000_000, 9_999, None, "snapshot", None, 100, None, "bid", "249.90", ".5"),
            (10_000_000_000, 9_999, None, "snapshot", None, 100, None, "ask", "250.00", ".5"),
            (10_100_000_000, 10_090, None, "update", 98, 99, 97, "ask", "250.00", "1.5"),
            (10_200_000_000, 10_190, None, "update", 99, 104, 98, "ask", "250.00", ".25"),
            (10_300_000_000, 10_290, None, "update", 105, 105, 104, "noop", "0", "0"),
            (10_400_000_000, 10_390, None, "update", 106, 106, 105, "ask", "250.00", ".75"),
        ]
        reader = Mock()
        reader.metadata.num_rows = len(messages)
        with patch.object(archive, "_parquet", return_value=reader), patch.object(
            archive, "_rows", return_value=iter(messages),
        ):
            quotes, audit = archive._binance_hour(self.path, self.start)
        self.assertEqual(audit["seed_snapshots_removed"], 1)
        self.assertEqual(audit["pre_bridge_updates_discarded"], 1)
        self.assertEqual(audit["sequence_bridges"], 1)
        np.testing.assert_array_equal(quotes["receive"], [10_200_000, 10_300_000, 10_400_000])
        np.testing.assert_array_equal(quotes["ask_size"], [.25, .25, .75])

    def test_hyperliquid_empty_snapshot_invalidates_prior_depth(self):
        messages = [
            (10_100_000_000, 10_090, None, "snapshot", 10_090, None, "bid", "249.90", ".5"),
            (10_100_000_000, 10_090, None, "snapshot", 10_090, None, "ask", "250.00", ".5"),
            (10_200_000_000, 10_190, None, "snapshot", 10_190, None, "noop", "0", "0"),
        ]
        reader = Mock()
        reader.metadata.num_rows = len(messages)
        with patch.object(archive, "_parquet", return_value=reader), patch.object(
            archive, "_rows", return_value=iter(messages),
        ):
            quotes, states, audit = archive._hl_hour(self.path, "TSLA", self.start)
        self.assertEqual(audit["empty_messages"], 1)
        self.assertTrue(np.isnan(quotes["bid"][1]))
        self.assertEqual(states[1].bids, ())
        self.assertEqual(states[1].asks, ())

    def test_binance_buffered_update_is_visible_only_after_snapshot_receipt(self):
        messages = [
            (10_100_000_000, 10_060, None, "snapshot", None, 100, None, "bid", "249.90", ".5"),
            (10_100_000_000, 10_060, None, "snapshot", None, 100, None, "ask", "250.00", ".5"),
            (10_080_000_000, 10_065, None, "update", 98, 104, 97, "ask", "250.00", ".25"),
            (10_200_000_000, 10_190, None, "update", 105, 105, 104, "ask", "250.00", ".75"),
        ]
        reader = Mock()
        reader.metadata.num_rows = len(messages)
        with patch.object(archive, "_parquet", return_value=reader), patch.object(
            archive, "_rows", return_value=iter(messages),
        ):
            quotes, audit = archive._binance_hour(self.path, self.start)
        self.assertEqual(audit["buffered_bridge_updates"], 1)
        np.testing.assert_array_equal(quotes["receive"], [10_100_000, 10_100_000, 10_200_000])
        np.testing.assert_array_equal(quotes["ask_size"], [.5, .25, .75])
        seen, valid = Book.observed(quotes).asof(np.array([10_090_000, 10_100_000]), 2_000_000)
        np.testing.assert_array_equal(valid, [False, True])
        self.assertEqual(seen["ask_size"][1], .25)


if __name__ == "__main__":
    unittest.main()
