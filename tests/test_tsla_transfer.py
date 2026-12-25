import csv
import gzip
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from lane_z.data import BINANCE, HYPERLIQUID, sample_path, timestamp
from lane_z.tsla_depth_data import BOOK_FIELDS, CLOCK_FIELDS, SNAPSHOT_FIELDS, TRADE_FIELDS
from lane_z.tsla_execution import REPLAY_FEATURES
from lane_z.tsla_transfer import nvda_inputs, nvda_model


DAY = "2026-09-01"
START = timestamp(DAY, 9, 30)


def write_rows(path, fields, records):
    with gzip.open(path, "wt", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(CLOCK_FIELDS + fields)
        writer.writerows(records)


def write_tapes(root, *, trade_symbol="XYZ:NVDA", trade_time=START):
    quotes, depth = root / "tardis", root / "tsla-depth"
    quotes.mkdir()
    depth.mkdir()
    for symbol in ("NVDA", "MSFT", "AAPL", "XYZ100", "NVDAUSDT"):
        venue = BINANCE if symbol == "NVDAUSDT" else HYPERLIQUID
        instrument = symbol if venue == BINANCE else f"XYZ:{symbol}"
        path = sample_path(quotes, DAY, symbol.removesuffix("USDT"), venue)
        bid = 230 if venue == BINANCE else 229
        write_rows(path, ("ask_amount", "ask_price", "bid_price", "bid_amount"), [
            (venue, instrument, time, time + 10, .201, bid + .01, bid, .300)
            for time in (START, START + 1_000)
        ])
    prefix = f"{DAY}-XYZ-NVDA"
    message = (HYPERLIQUID, "XYZ:NVDA", START, START + 10)
    write_rows(depth / f"{prefix}-incremental_book_L2.csv.gz", BOOK_FIELDS, [
        (*message, "true", "ask", 229.01, .201),
        (*message, "true", "bid", 229, .300),
    ])
    write_rows(depth / f"{prefix}-book_snapshot_5.csv.gz", SNAPSHOT_FIELDS, [
        (*message, 229.01, .201, 229, .300, *(("",) * 16)),
    ])
    write_rows(depth / f"{prefix}-trades.csv.gz", TRADE_FIELDS, [
        (HYPERLIQUID, trade_symbol, trade_time, trade_time + 50, "1", "buy", 229.01, .003),
    ])


class TransferTest(unittest.TestCase):
    def test_pinned_nvda_five_second_model_at_matched_costs(self):
        raw = (Path(__file__).resolve().parents[1] / "results/binance.json").read_bytes()
        execution, reference = nvda_model(raw)
        self.assertEqual((execution.hold_ms, execution.delay_ms), (30_000, 500))
        self.assertEqual((execution.lot_size, execution.fee_bps, execution.slippage_bps), (.001, .9, .5))
        model = json.loads(raw)["model_parameters"]["NVDA"]["5000"]["cross"]
        weights = model["standardized_weights_bps"]
        np.testing.assert_array_equal(reference.weights, [weights[feature] for feature in REPLAY_FEATURES])
        with self.assertRaisesRegex(ValueError, "frozen"):
            nvda_model(raw + b" ")

    def test_nvda_sources_mapped_only_after_instrument_validation(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_tapes(root)
            rows, states, trades, audit = nvda_inputs(root, DAY)
        self.assertEqual(set(rows), {"TSLA", "TSLAUSDT", "XYZ100", "AAPL", "MSFT"})
        self.assertEqual(rows["TSLA"]["bid"][0], 229)
        self.assertEqual(rows["TSLAUSDT"]["bid"][0], 230)
        self.assertEqual(states[0].asks, ((229.01, 201),))
        self.assertEqual(trades[0].lots, 3)
        self.assertEqual(len(audit["files"]), 8)
        self.assertFalse(any("TSLA" in f["file"] for f in audit["files"]))

    def test_rejects_mixed_market_or_wrong_day_prints(self):
        for kwargs, error in (({"trade_symbol": "XYZ:TSLA"}, "unexpected instrument"),
                              ({"trade_time": timestamp("2026-09-02", 9, 30)}, "UTC receipt date")):
            with self.subTest(**kwargs), TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_tapes(root, **kwargs)
                with self.assertRaisesRegex(ValueError, error):
                    nvda_inputs(root, DAY)
