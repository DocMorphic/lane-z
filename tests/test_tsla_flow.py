import gzip
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE, timestamp
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_flow import flow_signals, received_pressure
from lane_z.tsla_v5 import EXEC
from lane_z.tsla_v5_data import equity_day, native_clock
from test_tsla_transfer import write_tapes


DAY = "2026-09-01"
START = timestamp(DAY, 9, 35)
EVENT = START + 61_000_000


def book(offset=0, lag=0, size=1, premium=0):
    times = np.arange(START, EVENT + 2_000_000, 50_000)
    prices = np.where(times >= EVENT, 400 + premium + offset, 400 + premium)
    rows = np.empty(len(times), dtype=QUOTE_DTYPE)
    rows["venue"], rows["receive"] = times, times + lag
    rows["bid"], rows["ask"] = prices - .01, prices + .01
    rows["bid_size"], rows["ask_size"] = size, size
    return Book.observed(rows)


def trade(side=-1, venue=EVENT, lag=1):
    return AggressiveTrade(venue, venue + lag, side, 400, 300)


def decisions(hl, bn, prints, stop=EVENT + 1_500_000):
    data = flow_signals({"TSLA": hl, "TSLAUSDT": bn}, prints, START, stop, EXEC)
    return {k: list(zip(v.times, v.direction)) for k, v in data.items()}


class TradeSignalTests(unittest.TestCase):
    def test_expire_by_exchange_time_and_do_not_use_late_reports(self):
        times = EVENT + np.array([0, 1, 200_000, 400_000, 500_000, 1_000_000, 1_100_000])
        delayed = trade(1, EVENT - 500_000, 900_000)
        stale = trade(1, EVENT - 1_000_000, 1_200_000)
        flow, latest = received_pressure(times, [delayed, trade(), stale])
        np.testing.assert_array_equal(flow, [0, -120, -120, 0, -120, 0, 0])
        np.testing.assert_array_equal(latest, [0] + [EVENT] * 6)
        with self.assertRaisesRegex(ValueError, "receipt"):
            received_pressure(times, [trade(lag=-1)])

    def test_reversion_and_continuation_use_one_chance_per_trade_timestamp(self):
        for direction in (1, -1):
            target = book(-direction)
            for name, sign in (("fade", -direction), ("follow", direction)):
                out = decisions(target, book(), [trade(sign), trade(sign, lag=80_000)])
                self.assertEqual(out[name], [(EVENT + 50_000, direction)])
                self.assertEqual(sum(map(len, out.values())), 1)

    def test_wait_for_new_book_and_check_received_prefix(self):
        target = book(-1, lag=200_000)
        original = decisions(target, book(), [trade()])
        self.assertEqual(original["fade"], [(EVENT + 200_000, 1)])
        late = trade(1, EVENT + 50_000, 200_000)
        self.assertEqual(decisions(target, book(), [trade(), late], EVENT + 250_000), original)
        self.assertEqual(decisions(book(lag=200_000), book(1), [trade()])["fade"],
                         [(EVENT + 200_000, 1)])

    def test_ignore_permanent_premium_stale_quotes_and_small_flow(self):
        cases = [
            (book(), book(premium=2), [trade()]),
            (book(-1), book(lag=251_000), [trade()]),
            (book(-1, size=.01), book(), [trade()]),
            (book(-1), book(), [replace(trade(), lots=100)]),
            (book(-1), book(), [trade(), trade(1)]),
            (book(-1), book(), []),
        ]
        for args in cases:
            self.assertEqual(decisions(*args), {"fade": [], "follow": []})

    def test_wrong_market_or_sample_rejected_before_remapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_tapes(root)
            with self.assertRaisesRegex(ValueError, "unsupported"):
                equity_day(root, DAY, "MSFT")
            with self.assertRaisesRegex(ValueError, "unsupported"):
                equity_day(root, "2026-07-01", "META")
            _, _, _, hashes = equity_day(root, DAY, "NVDA")
            self.assertTrue(all("TSLA" not in name for name in hashes))

    def test_native_clock_is_venue_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for sym in ("BTC", "ETH"):
                with gzip.open(root / f"{DAY}-{sym}.csv.gz", "wt") as stream:
                    stream.write("exchange,symbol,timestamp,local_timestamp,ask_amount\n")
                    for t in (START, START + (100 if sym == "BTC" else 200)):
                        stream.write(f"hyperliquid,{sym},{t},{t + 3},99\n")
            times, hashes = native_clock(root, DAY)
            np.testing.assert_array_equal(times, START + np.array([0, 100, 200]))
            self.assertEqual(len(hashes), 2)


if __name__ == "__main__":
    unittest.main()
