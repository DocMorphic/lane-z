import json
import unittest
from collections import Counter

from lane_z.tsla_queue_audit import COIN, audit, checkpoint, compare, ioc_audit, paired_prints, visible_lots


def change(block, ms, seq, action, order, px, size, side="A"):
    return {"coin": COIN, "block_number": block, "block_time": ms, "seq": seq,
            "diff_type": action, "oid": order, "price": px, "new_size": size, "side": side}


def fixture():
    # Order 1 disappears after the 500 ms poll. An ask then moves down to
    # its old price. Until the next poll, sampled bids miss that rejection.
    start = {1: ("B", 100, 100), 2: ("A", 101, 100), 3: ("B", 99, 50)}
    end = {2: ("A", 101, 100), 3: ("B", 99, 50), 4: ("A", 100, 200)}
    points = [{"last_block_number": 10, "timestamp": 0, "orders": start},
              {"last_block_number": 12, "timestamp": 1_001, "orders": end}]
    events = [
        change(11, 550, 1, "update", 1, 100, 0, "B"),
        change(11, 550, 2, "remove", 1, 100, None, "B"),
        change(11, 550, 3, "new", 4, 100, .1),
        change(12, 1_001, 4, "update", 4, 100, .2),
    ]
    return points, events


class QueueAuditTests(unittest.TestCase):
    def test_orders_have_exact_lot_sizes_and_unique_ids(self):
        order = {"coin": COIN, "oid": 1, "side": "B", "limitPx": "100", "sz": ".123"}
        self.assertEqual(checkpoint(json.dumps([[[None, order]], []])), {1: ("B", 100, 123)})
        for rows in ([order, order], [{**order, "sz": ".1234"}], [{**order, "side": "A"}]):
            with self.assertRaises(ValueError):
                checkpoint(json.dumps([[[None, row] for row in rows], []]))

    def test_same_time_block_is_complete_and_future_blocks_are_excluded(self):
        report = audit(*fixture())
        self.assertEqual(report["verified_endpoints"], 1)
        self.assertEqual(report["all"]["probes"], 22)
        self.assertEqual(report["all"]["missed_rejections"], 9)
        self.assertEqual(report["by_snapshot_age_ms"]["0"]["missed_rejections"], 0)
        self.assertEqual(report["by_snapshot_age_ms"]["50"]["missed_rejections"], 1)
        self.assertEqual(report["all"]["false_rejections"], 0)

    def test_checkpoint_mismatch_or_duplicate_updates_fail(self):
        points, events = fixture()
        with self.assertRaisesRegex(ValueError, "checkpoint mismatch"):
            audit(points, [*events[:-1], {**events[-1], "new_size": .201}])
        with self.assertRaisesRegex(ValueError, "sequence"):
            audit(points, [events[0], *events])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            audit(points, events[:-1])

    def test_missing_levels_are_distinct_from_zero_size_and_rejections(self):
        sample = {"A": {101: 100, 103: 200}, "B": {100: 100}}
        full = {"A": {101: 50, 102: 50}, "B": {99: 100}}
        stats = Counter()
        for limit in (100, 101, 102, 104):
            compare("A", limit, sample, full, stats)
        self.assertEqual(stats["false_rejections"], 1)
        self.assertEqual(stats["queue_beyond_five_levels"], 1)
        self.assertEqual(stats["comparable_queues"], 2)
        self.assertEqual(stats["queue_underestimates"], 1)
        self.assertEqual(stats["queue_overestimates"], 1)
        self.assertEqual(stats["absolute_queue_error_lots"], 100)

    def test_paired_trade_consumes_bid_once_at_venue_time(self):
        points, events = fixture()
        maker = {"timestamp": 550, "price": 100, "size": .1, "coin": COIN, "trade_id": 1,
                 "side": "B", "crossed": False, "order_id": 1}
        taker = {**maker, "side": "A", "crossed": True, "order_id": 9}
        prints = paired_prints([maker, taker], events, 0, 1001)
        ioc = audit(points, events, prints)["ioc"]
        self.assertEqual(ioc["verified_prints"], 1)
        self.assertEqual(ioc["sample_only"]["false_marketable"], 9)
        self.assertEqual(ioc["sample_with_prints"]["false_marketable"], 0)
        # All eleven buys and the sale at 500 ms still cross the book.
        self.assertEqual(ioc["sample_with_prints"]["sample_marketable"], 12)
        for bad in ([maker], [maker, maker], [maker, {**taker, "size": .09}],
                    [{**maker, "order_id": 5}, taker]):
            with self.assertRaises(ValueError):
                paired_prints(bad, events, 0, 1001)

    def test_partial_depth_differs_from_marketability(self):
        snapshot = {"B": {99: 1}, "A": {100: 1000}}
        book = {"B": {98: 5}, "A": {100: 30, 100.01: 20, 100.03: 2000}}
        sizes = visible_lots(snapshot, book)
        self.assertEqual(sizes, {1: 50, -1: 0})
        stats = ioc_audit({0: snapshot, 500: snapshot, 600: snapshot}, {500: sizes}, ())["sample_only"]
        self.assertEqual(stats["false_full"], 1)
        self.assertEqual(stats["false_marketable"], 1)
        self.assertEqual(stats["size_overstated"], 2)

    def test_ioc_compares_both_sides_against_the_decision_limit(self):
        initial = {"B": {99: 1}, "A": {100: 1}}
        wider = {"B": {98: 1}, "A": {101: 1}}
        report = ioc_audit({0: initial, 500: wider, 600: initial},
                           {500: visible_lots(initial, wider),
                            550: visible_lots(initial, {"B": {99: 1}, "A": {100.02: 1}})}, ())
        self.assertEqual(report["sample_only"]["missed_marketable"], 2)
        self.assertEqual(report["sample_only"]["sample_marketable"], 0)
        self.assertEqual(report["sample_only"], report["sample_with_prints"])


if __name__ == "__main__":
    unittest.main()
