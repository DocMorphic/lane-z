"""Offline unit tests for Bybit TSLAUSDT reference clocks and depth."""

import hashlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

from lane_z import tsla_v14_bybit as bybit
from lane_z.data import Book, QUOTE_DTYPE, timestamp


DAY = "2026-05-04"
START = timestamp(DAY, 9, 35) // 1_000
STOP = timestamp(DAY, 15, 55) // 1_000
MEMBER = f"{DAY}_TSLAUSDT_ob200.data"


def event(offset, update, bids=(), asks=(), *, kind="delta", lag=10, seq=None):
    return json.dumps({
        "topic": "orderbook.200.TSLAUSDT", "type": kind, "ts": START + offset,
        "cts": START + offset - lag,
        "data": {"s": "TSLAUSDT", "b": bids, "a": asks, "u": update,
                 "seq": update * 100 if seq is None else seq},
    }).encode() + b"\n"


def seed(offset=-8_000, update=7):
    return event(offset, update, [["351.2", "2"], ["351", "1"]], [["352", "3"]], kind="snapshot")


def archive(rows, name=MEMBER):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as z:
        z.writestr(name, b"".join(rows))
    return stream.getvalue()


class BybitTests(unittest.TestCase):
    def test_book_rebuilds_outside_window_and_resets_on_snapshots(self):
        rows = [seed(), event(-6_000, 8, [["351.2", "0"]]), event(-5_000, 9),
                event(0, 10, [["351", "8"]]), event(100, 11, asks=[["351.5", "2"]], lag=-1),
                seed(200, 1), event(STOP - START + 5_000, 2), event(STOP - START + 5_001, 3)]
        quotes, audit = bybit._book(rows, START, STOP)
        self.assertEqual(quotes.dtype, QUOTE_DTYPE)
        self.assertEqual(audit["session_rows"], 3)
        self.assertEqual(audit["snapshots"], 2)
        self.assertEqual(audit["late_engine"], 1)
        self.assertEqual(audit["sequence_gaps"], 0)
        np.testing.assert_array_equal(quotes["receive"] // 1000, [START - 5000, START, START+101, START+200, STOP+5000])
        self.assertEqual(quotes["venue"][1], (START - 10) * 1000)
        self.assertEqual(quotes["venue"][2], quotes["receive"][2])
        np.testing.assert_array_equal(quotes["bid_size"], [1, 8, 8, 2, 2])
        np.testing.assert_array_equal(quotes["ask"], [352, 352, 351.5, 352, 352])

    def test_missing_delta_blocks_use_until_new_snapshot(self):
        rows = [seed(0), event(100, 9), event(200, 10), seed(300, 11), event(400, 12, seq=19)]
        quotes, audit = bybit._book(rows, START, STOP)
        self.assertEqual(audit["sequence_gaps"], 2)
        self.assertEqual(audit["unsynced"], 3)
        _, ok = Book.observed(quotes).asof(quotes["receive"], 2_000_000)
        np.testing.assert_array_equal(ok, [True, False, False, True, False])

    def test_empty_and_crossed_books_invalidate_previous_quote(self):
        rows = [seed(0), event(100, 8, asks=[["352", "0"]]), event(200, 9, asks=[["351", "1"]]),
                event(300, 10, asks=[["351", "0"], ["352", "1"]])]
        quotes, audit = bybit._book(rows, START, STOP)
        self.assertEqual((audit["empty"], audit["crossed"]), (1, 1))
        _, ok = Book.observed(quotes).asof(quotes["receive"], 2_000_000)
        np.testing.assert_array_equal(ok, [True, False, False, True])

    def test_invalid_tapes(self):
        for rows in ([event(0, 2), event(100, 3)], [seed(0), event(-1, 8, lag=0)],
                     [seed(0), event(10, 8, lag=100)], [seed(0), event(10, 8, [["0", "1"]])],
                     [seed(0), event(10, 8, [["351", "nan"]])],
                     [seed(0), event(10, 8).replace(b"TSLAUSDT", b"XYZUSDT")],
                     [seed(-5000), event(-1000, 8)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                bybit._book(rows, START, STOP)

    def test_download_opt_in_cache_and_hash(self):
        raw = archive([seed(0), event(100, 8)])
        with TemporaryDirectory() as folder, patch.object(bybit, "urlopen") as get:
            root = Path(folder)
            with self.assertRaises(FileNotFoundError):
                bybit.load(root, DAY)
            get.assert_not_called()
            response = get.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = raw
            quotes, audit = bybit.load(root, DAY, download=True)
            self.assertEqual(audit["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual((root / audit["file"]).read_bytes(), raw)
            repeat, checked = bybit.load(root, DAY, download=True)
            get.assert_called_once_with(audit["url"], timeout=90)
            np.testing.assert_array_equal(quotes, repeat)
            self.assertEqual(checked, audit)

    def test_rejects_unexpected_or_partial_downloads_before_caching(self):
        with TemporaryDirectory() as folder, patch.object(bybit, "urlopen") as get:
            response = get.return_value.__enter__.return_value
            for status, name in ((200, "other.data"), (206, MEMBER)):
                response.status = status
                response.read.return_value = archive([seed(0), event(100, 8)], name)
                with self.assertRaises(ValueError):
                    bybit.load(Path(folder), DAY, download=True)
                self.assertFalse((Path(folder) / bybit.DIRECTORY / (MEMBER + ".zip")).exists())
