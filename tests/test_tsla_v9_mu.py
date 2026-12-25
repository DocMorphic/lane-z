"""Instrument identity, timing and execution-only clocks on the MU transfer data."""

import csv
import gzip
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v9_mu as transfer
from lane_z.data import BINANCE, HYPERLIQUID, sample_path, timestamp
from lane_z.tsla_depth_data import BOOK_FIELDS, CLOCK_FIELDS, EQUITY_TARGETS, SNAPSHOT_FIELDS, TRADE_FIELDS


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.day = "2026-09-01"
        self.start = timestamp(self.day, 9, 35)
        self.stop = timestamp(self.day, 15, 55)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.prior = json.loads((transfer.REPORTS / "tsla-v6-check.json").read_bytes())["by_day"][self.day]
        self.native = np.array([self.start - 20, self.start + 700, self.stop + 69_000_000])
        self.aws = np.array([self.start - 10, self.start + 800, self.stop + 66_000_000])
        self.times = (self.start - 100, self.start + 300, self.start + 400, self.stop + 65_000_000)
        (self.root / "tardis").mkdir()
        (self.root / "tsla-depth").mkdir()
        self.write_quotes(HYPERLIQUID, "XYZ:MU")
        self.write_quotes(BINANCE, "MUUSDT")
        self.write_tape("incremental_book_L2", BOOK_FIELDS, [
            (self.start + 50, self.start + 60, "true", "ask", 501, 2),
            (self.start + 50, self.start + 60, "true", "bid", 500, 3),
        ])
        self.write_tape("book_snapshot_5", SNAPSHOT_FIELDS, [
            (self.start + 50, self.start + 60, 501, 2, 500, 3, *(("",) * 16)),
        ])
        self.write_tape("trades", TRADE_FIELDS, [(self.start + 650, self.start + 660, "a", "buy", 501, .04)])

    def write_quotes(self, exchange, symbol, lag=10):
        path = sample_path(self.root / "tardis", self.day, "MU", exchange)
        with gzip.open(path, "wt", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(CLOCK_FIELDS + ("ask_amount", "ask_price", "bid_price", "bid_amount"))
            for t in self.times:
                venue = t + (5 if exchange == BINANCE else 0)
                writer.writerow((exchange, symbol, venue, venue + lag, 2, 501, 500, 3))

    def write_tape(self, kind, fields, records):
        path = self.root / "tsla-depth" / f"{self.day}-XYZ-MU-{kind}.csv.gz"
        with gzip.open(path, "wt", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(CLOCK_FIELDS + fields)
            writer.writerows((HYPERLIQUID, "XYZ:MU", *row) for row in records)

    def load(self, changed=False):
        hashes = {} if changed else self.prior["clock_sha256"]
        with (patch.object(transfer, "native_clock", return_value=(self.native, hashes)),
              patch.object(transfer, "aws_clock", return_value=(self.aws, self.prior["aws"]))):
            return transfer.load_mu(self.root, self.root, self.root, self.day)

    def test_only_mu_feeds_enter_the_two_target_slots(self):
        rows, states, prints, blocks, source = self.load()
        self.assertNotIn("MU", EQUITY_TARGETS)
        self.assertEqual(set(rows), {"TSLA", "TSLAUSDT"})
        self.assertEqual((source["market"], source["leader"]), ("xyz:MU", "MUUSDT"))
        self.assertEqual(source["depth"]["snapshots_verified"], 1)
        self.assertEqual(len(source["sha256"]), 5)
        self.assertTrue(all("MU" in key for key in source["sha256"]))
        self.assertEqual(len(prints), 1)
        self.assertIn(self.start + 50, [s.venue for s in states])
        for offset in (300, 400, 650, 700, 800):
            self.assertIn(self.start + offset, blocks)
        for offset in (50, 305, 405):
            self.assertNotIn(self.start + offset, blocks)
        json.dumps(source, allow_nan=False)

    def test_reject_substituted_symbols_future_receipts_and_unrelated_dates(self):
        with self.assertRaises(ValueError):
            transfer.load_mu(self.root, self.root, self.root, "2026-04-01")
        self.write_quotes(BINANCE, "TSLAUSDT")
        with self.assertRaisesRegex(ValueError, "different market"):
            self.load()
        self.write_quotes(BINANCE, "MUUSDT", lag=-1)
        with self.assertRaises(ValueError):
            self.load()

    def test_reject_changed_clock_and_early_end(self):
        with self.assertRaisesRegex(ValueError, "reuse the V6"):
            self.load(changed=True)
        self.aws[-1] = self.stop + 61_000_000
        with self.assertRaisesRegex(ValueError, "clock coverage"):
            self.load()


if __name__ == "__main__":
    unittest.main()
