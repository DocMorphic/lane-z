"""Integrity checks for the receipt-time Binance trade source."""

import csv
import gzip
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np

from lane_z.data import timestamp
from lane_z.tsla_v9_trades import TRADE_DTYPE, load_trades


DAY = "2026-09-01"
START = timestamp(DAY, 9, 35)
STOP = timestamp(DAY, 15, 55)


def trade(venue, identifier, *, receive=None, side="buy", symbol="TSLA", amount="2.4"):
    return ["binance-futures", symbol + "USDT", venue, receive or venue + 100, identifier, side, "250.1", amount]


class TradeDataTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.rows = [trade(START - 1000, 20), trade(START, 21), trade(START + 1000, 23, side="sell"),
                     trade(STOP, 24)]

    def write(self, rows, symbol="TSLA", columns="exchange,symbol,timestamp,local_timestamp,id,side,price,amount"):
        path = self.root / f"{DAY}-{symbol}USDT-trades.csv.gz"
        with gzip.open(path, "wt", newline="") as out:
            out.write(columns + "\n")
            csv.writer(out).writerows(rows)
        return path

    def official(self, rows):
        path = self.root / f"TSLAUSDT-trades-{DAY}.zip"
        stream = io.StringIO()
        stream.write("id,price,qty,quote_qty,time,is_buyer_maker\n")
        csv.writer(stream).writerows((r[4], r[6], r[7], "0", r[2] // 1000, str(r[5] == "sell").lower())
                                     for r in rows)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(path.stem + ".csv", stream.getvalue())
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        Path(str(path) + ".CHECKSUM").write_text(f"{digest}  {path.name}\n")
        return path

    def test_microseconds_aggressor_side_and_day_digest(self):
        path = self.write(self.rows)
        tape, audit = load_trades(self.root, DAY)
        self.assertEqual(tape.dtype, TRADE_DTYPE)
        np.testing.assert_array_equal(tape["receive"], tape["venue"] + 100)
        np.testing.assert_array_equal(tape["side"], [1, 1, -1, 1])
        np.testing.assert_array_equal(tape["price"], 250.1)
        np.testing.assert_array_equal(tape["size"], 2.4)
        self.assertEqual(audit["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(audit["regular"]["prints"], 2)
        self.assertEqual(audit["regular"]["id_gaps"], 1)
        self.assertEqual(audit["regular"]["median_age_ms"], .1)
        self.assertNotIn(str(self.root), json.dumps(audit, allow_nan=False))

    def test_keep_first_receipt_and_never_resort_late_items(self):
        rows = [*self.rows[:3], trade(START, 22, receive=START + 1200),
                trade(START, 21, receive=START + 1300), self.rows[-1]]
        self.write(rows)
        tape, audit = load_trades(self.root, DAY)
        self.assertEqual(audit["duplicate_prints"], 1)
        self.assertEqual(audit["regular"]["backwards_ids"], 1)
        self.assertEqual(audit["regular"]["backwards_venue"], 1)
        self.assertEqual(audit["regular"]["unobserved_ids"], 0)
        np.testing.assert_array_equal(tape["receive"][1:-1] - START, [100, 1100, 1200])
        rows[-2][5] = "sell"
        self.write(rows)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            load_trades(self.root, DAY)

    def test_refuse_wrong_market_or_malformed_trades(self):
        for index, value in ((0, "binance"), (1, "MUUSDT"), (2, START + 101), (3, STOP + 1),
                             (4, 0), (5, "unknown"), (6, "inf"), (7, "0"), (7, "nan")):
            with self.subTest(field=index, value=value):
                changed = [r[:] for r in self.rows]
                changed[1][index] = value
                self.write(changed)
                with self.assertRaises(ValueError):
                    load_trades(self.root, DAY)
        for incomplete in ([], self.rows[1:], self.rows[:-1], [self.rows[0], self.rows[-1]]):
            self.write(incomplete)
            with self.assertRaises(ValueError):
                load_trades(self.root, DAY)
        self.write(self.rows, columns="unexpected")
        with self.assertRaisesRegex(ValueError, "columns"):
            load_trades(self.root, DAY)

    def test_separate_transfer_instrument(self):
        rows = [r[:] for r in self.rows]
        for row in rows:
            row[1] = "MUUSDT"
        self.write(rows, symbol="MU")
        tape, info = load_trades(self.root, DAY, symbol="MU")
        self.assertEqual(len(tape), 4)
        self.assertTrue(info["source"].endswith("/MUUSDT.csv.gz"))
        with self.assertRaises(ValueError):
            load_trades(self.root, DAY, symbol="OTHER")

    def test_official_zip_is_audit_only_and_cannot_supply_a_missing_receipt(self):
        self.write(self.rows)
        archive_rows = self.rows[:2] + [trade(START + 1000, 22)] + self.rows[2:]
        path = self.official(archive_rows)
        ordinary, _ = load_trades(self.root, DAY)
        checked, audit = load_trades(self.root, DAY, binance_root=self.root)
        np.testing.assert_array_equal(ordinary, checked)
        self.assertEqual(audit["binance"]["archive_only_regular"], 1)
        self.assertEqual(audit["binance"]["matched"], 4)
        path.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "checksum"):
            load_trades(self.root, DAY, binance_root=self.root)
        for field in (2, 4, 5, 6, 7):
            changed = [r[:] for r in self.rows]
            changed[1][field] = {2: START + 1000, 4: 22, 5: "sell", 6: "250.2", 7: "3.1"}[field]
            self.official(changed)
            with self.assertRaisesRegex(ValueError, "disagrees"):
                load_trades(self.root, DAY, binance_root=self.root)


if __name__ == "__main__":
    unittest.main()
