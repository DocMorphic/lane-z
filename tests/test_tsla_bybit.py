import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z.data import Book, US_PER_HOUR
from lane_z.tsla_bybit import _hour, bybit_quotes


START = 10_000_000


def seed(start=START, last_id=7, sequence=81):
    head = (start * 1_000, start // 1_000 - 1, None, "snapshot", None, last_id, None, sequence)
    return [(*head, "bid", "399.90", ".5"), (*head, "ask", "400", ".6")]


def delta(number, side="noop", price="0", size="0", *, start=START, sequence=None):
    received = start + (number - 7) * 150_000
    venue = received // 1_000 - 140
    return (
        received * 1_000, venue + 2, venue, "update", number, number, None,
        sequence if sequence is not None else 10 * number + 10, side, price, size,
    )


class BybitTest(unittest.TestCase):
    def test_seed_hidden_and_deltas_applied_at_receipt(self):
        messages = [
            *seed(),
            delta(8, "bid", "399.95", ".25"),
            delta(8, "ask", "400.10", ".3"),
            delta(9, "ask", "400", "0"),
            delta(10),
        ]
        rows, ids = _hour(messages, START, None)
        self.assertEqual(ids, (10, 110))
        np.testing.assert_array_equal(rows["receive"], START + np.array([150_000, 300_000, 450_000]))
        np.testing.assert_array_equal(rows["venue"], rows["receive"] - 140_000)
        np.testing.assert_array_equal(rows["ask"], [400, 400.10, 400.10])
        quotes, valid = Book.observed(rows).asof(START + np.array([149_999, 150_000, 299_999]), 1_000_000)
        np.testing.assert_array_equal(valid, [False, True, True])
        self.assertEqual(quotes["bid_size"][1], .25)
        self.assertEqual(quotes["ask"][2], 400)

    def test_new_snapshot_resets_book_and_update_chain(self):
        snapshot = (10_250_000_000, 10_110, 10_109, "snapshot", None, 18, None, 500)
        rows, _ = _hour([
            *seed(), delta(8),
            (*snapshot, "bid", "399", "1"), (*snapshot, "ask", "401", "1"),
            delta(19, sequence=501),
        ], START, None)
        np.testing.assert_array_equal(rows["ask"], [400, 401, 401])
        np.testing.assert_array_equal(rows["bid"], [399.90, 399, 399])

    def test_rejects_bad_sequences_clocks_and_depth(self):
        for bad, error in [
            ([delta(8), delta(9)], "snapshot"),
            ([*seed(), delta(9)], "sequence"),
            ([*seed(), delta(8, sequence=81)], "sequence"),
            ([*seed(), delta(8, "bid", "401", "1")], "crossed"),
            ([*seed(), delta(8, "bid", "399", "-1")], "price"),
            ([*seed(), delta(8), delta(8, "bid", "399", "1")], "level"),
            ([*seed(), (10_000_000_100, *delta(8)[1:])], "clock"),
        ]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                _hour(bad, START, None)

    def test_hours_must_be_contiguous_and_match_previous_checkpoint(self):
        for hours in ([], [14, 16], [15, 14], [14, 14], [24]):
            with self.assertRaises(ValueError):
                bybit_quotes(Path("data"), "2026-12-24", hours)
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            _hour(seed(), START, (6, 81))

    def test_loader_hashes_the_requested_bybit_files(self):
        with (
            patch("lane_z.tsla_bybit._parquet") as reader,
            patch("lane_z.tsla_bybit._rows") as rows,
            patch("lane_z.tsla_bybit._source") as source,
        ):
            start = 14 * US_PER_HOUR
            rows.return_value = [*seed(start), delta(8, start=start), delta(9, start=start)]
            filename = "bybit/1970-01-01/14/TSLAUSDT_orderbook.parquet"
            source.return_value = {"file": filename, "sha256": "digest"}
            quotes, hashes = bybit_quotes(Path("data"), "1970-01-01", [14])
            reader.assert_called_once_with(Path("data") / filename, "TSLAUSDT")
        self.assertEqual(len(quotes), 2)
        self.assertEqual(hashes, {filename: "digest"})
