"""Offline checks for overlapping L4 execution probes, independent of raw archives."""

import json
import unittest

import numpy as np

from lane_z.data import QUOTE_DTYPE
from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_queue_audit import DIGESTS, audit
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v12_l4 import AWS_SHA, BINANCE_SHA, Probe, paired, probes, samples, summarize
from test_tsla_queue_audit import fixture


T = 10_000_000


def state(time, bid=249.98, ask=250, size=1_000):
    return DepthState(time, time, ((bid, size),), ((ask, size),))


def binance(*rows):
    return np.array([(venue, receipt, mid - .01, mid + .01, 1, 1) for venue, receipt, mid in rows],
                    dtype=QUOTE_DTYPE)


class L4ProbeTests(unittest.TestCase):
    def test_complete_order_blocks_only(self):
        observed = []
        points, changes = fixture()
        report = audit(points, changes, on_state=lambda t, b: observed.append((t, b["A"].get(100, 0))))
        self.assertEqual(observed, [(0, 0), (550, 100), (1001, 200)])
        self.assertEqual(audit(points, changes), report)
        with self.assertRaisesRegex(ValueError, "checkpoint mismatch"):
            audit(points, [*changes[:-1], {**changes[-1], "new_size": .199}], on_state=lambda *_: None)

    def test_delivered_sample_uses_all_tied_blocks_and_no_future_orders(self):
        full = [state(T - 1), state(T, size=95), state(T, size=44), state(T + 1), state(T + 500_000)]
        first, second = samples(full)
        self.assertEqual(first.asks, ((250, 44),))
        self.assertEqual(first.receipt, T + 419_000)
        self.assertEqual(second.asks, ((250, 1_000),))

    def test_both_quote_clocks_and_inclusive_move_threshold(self):
        target = samples([state(T), state(T + 500_000)])
        old = (T - 800_000, T - 800_000, 100)
        fresh = (T + 294_000, T + 300_000, 100.03)
        orders = probes(target, binance(old, fresh), T + 500_000)
        self.assertEqual(orders, [Probe(T + 450_000, 1, 250 * 1.0002, 400, True)])
        # Receipt behind the floor, or a floor one microsecond beyond the cut.
        for event in [(fresh[0], T + 450_001, 100.03), (fresh[0] + 1, fresh[1], 100.03),
                      (fresh[0], fresh[1], 100)]:
            self.assertFalse(probes(target, binance(old, event), T + 500_000))
        stale = (T - 3_000_000, T - 3_000_000, 100)
        self.assertFalse(probes(target, binance(stale, fresh), T + 500_000))
        sell, = probes(target, binance(old, (*fresh[:2], 99.99)), T + 500_000)
        self.assertEqual((sell.side, sell.strong), (-1, False))
        wide = samples([state(T, ask=251), state(T + 500_000)])
        self.assertFalse(probes(wide, binance(old, fresh), T + 500_000))

    def test_exact_book_counts_each_trade_once_and_preserves_partial_size(self):
        after = T + 120_000
        order = Probe(T - 200_000, 1, 250.05, 400, True)
        full = [state(T, size=450), state(after, size=150), state(T + 500_000)]
        prints = [AggressiveTrade(t, t, 1, 250, 200) for t in (T, after, after + 1)]
        obs = samples(full)
        self.assertEqual(paired(order, after, obs, prints, full), ((250, 250.), (150, 250.)))
        self.assertIsNone(paired(order, T + 500_001, obs, prints, full))
        self.assertIsNone(paired(order, None, obs, prints, full))

    def test_l4_is_full_depth_and_unknown_is_not_a_miss(self):
        asks = tuple((250 + i / 100, 60) for i in range(6))
        full = [DepthState(T, T, ((249.98, 1_000),), asks)]
        sample = samples(full)
        self.assertEqual(len(sample[0].asks), 5)
        order = Probe(T - 300_000, 1, 250.05, 360, False)
        result = paired(order, T, sample, (), full)
        stats = summarize([(order, result), (order, None)])
        self.assertEqual(stats["sample_rows_l4_columns"]["partial"]["full"], 1)
        self.assertEqual((stats["sampled_lots"], stats["l4_lots"]), (300, 360))
        self.assertEqual((stats["unknown"], stats["probes"]), (1, 2))

    def test_published_digest_and_matrix_accounting(self):
        report = json.loads((REPORTS / "tsla-v12-l4.json").read_bytes())
        self.assertEqual(report["order_book"]["sha256"], DIGESTS)
        self.assertEqual(report["order_book"]["verified_endpoints"], 2)
        self.assertEqual(report["binance"]["sha256"], BINANCE_SHA)
        self.assertEqual(report["aws"]["sha256"], AWS_SHA)
        self.assertEqual(set(report["runs"]), {"250", "500"})
        for result in report["runs"].values():
            for key, stats in result.items():
                self.assertEqual(stats["probes"], report["runs"]["250"][key]["probes"])
                matrix = stats["sample_rows_l4_columns"]
                self.assertEqual(stats["probes"], stats["unknown"] + sum(sum(x.values()) for x in matrix.values()))
                for row, counts in matrix.items():
                    for col, n in counts.items():
                        self.assertLessEqual(n, result["all"]["sample_rows_l4_columns"][row][col])


if __name__ == "__main__":
    unittest.main()
