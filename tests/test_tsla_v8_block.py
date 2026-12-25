"""One historical V7 submission, without optional archive decoding dependencies."""

import json
import unittest

from lane_z.tsla_v8_block import ASSET, SHARDS, V7, V7_SHA256, study, verified


def block(height, second, *transactions):
    return {"header": {"height": height, "block_time": "2026-12-01T14:37:" + second},
            "txs": transactions}


def tx(*actions, error=None):
    return {"user": "synthetic", "actions": actions, "error": error}


def order(tif, asset=ASSET):
    return {"a": asset, "t": {"limit": {"tif": tif}}}


class BlockCaseTests(unittest.TestCase):
    def setUp(self):
        self.ledger = json.loads(verified(V7, V7_SHA256))
        self.cancel = {"type": "cancel", "cancels": [{"a": ASSET}]}
        self.blocks = [
            block(1, "28.650", tx(self.cancel)),
            block(2, "28.749999999", tx({"type": "order", "orders": [order("Alo"), order("Gtc", 1)]})),
            block(3, "28.801224442", tx(
                {"type": "modify", "order": order("Gtc")},
                {"type": "batchModify", "modifies": [{"order": order("Ioc")}, {"order": order("Alo")}]},
                {"type": "cancelByCloid", "f": True, "cancels": [{"asset": ASSET}, {"asset": 1}]},
                self.cancel), tx(self.cancel, error="rejected")),
            block(4, "29.125", tx(dict(self.cancel, f=False))),
            block(5, "29.213731508"),
        ]

    def test_intervals_count_individual_requests_and_exclude_errors(self):
        report = study(self.ledger, self.blocks)
        fast, slow = (report["through_match_by_delay_ms"][key] for key in ("100", "500"))
        self.assertEqual((fast["blocks"], fast["first_height"], fast["last_height"]), (2, 2, 3))
        self.assertEqual((fast["new"], fast["modify"]), (1, 3))
        self.assertEqual(fast["new_and_modified_tif"], {"Alo": 2, "Gtc": 1, "Ioc": 1})
        self.assertEqual((fast["cancel_by_numeric_id"], fast["cancel_by_client_id"]), (1, 1))
        self.assertEqual(fast["excluded_items_in_errored_transactions"], 1)
        self.assertEqual(fast["distinct_users"], 1)
        self.assertEqual(fast["cancel_f_by_action"]["cancel"]["absent"], 1)
        self.assertEqual(fast["cancel_f_by_action"]["cancelByCloid"]["true"], 1)
        self.assertEqual(slow["cancel_f_by_action"]["cancel"]["false"], 1)
        self.assertNotIn("synthetic", json.dumps(report))
        self.assertEqual(slow["cancel_requests"], 3)
        self.assertEqual(slow["last_height"], 5)

    def test_first_eligible_block_must_match_v7_time(self):
        self.blocks[1] = block(2, "28.750")
        with self.assertRaisesRegex(ValueError, "first eligible"):
            study(self.ledger, self.blocks)

    def test_both_paper_trades_must_agree_with_fixed_orders(self):
        day = self.ledger["by_day"]["2026-12-01"]
        day["runs"]["v1"]["500"]["trades"][0]["entry_time"] += 1000
        with self.assertRaisesRegex(ValueError, "sequential paper trade"):
            study(self.ledger, self.blocks)

    def test_missing_coverage_and_discontinuous_heights_fail(self):
        for invalid in (self.blocks[1:], self.blocks[:-1], self.blocks[:1] + self.blocks[2:]):
            with self.assertRaises(ValueError):
                study(self.ledger, invalid)

    def test_rejects_unexpected_archive_before_decoding(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            verified(V7, next(iter(SHARDS.values())))

    def test_published_counts_reconcile(self):
        data = json.loads(V7.with_name("tsla-v8-block.json").read_bytes())
        self.assertEqual([o["sha256"] for o in data["shards"]], list(SHARDS.values()))
        self.assertEqual(data["v7_sha256"], V7_SHA256)
        for key, height, cancels in (("100", 1241652695, 163), ("500", 1241652701, 471)):
            row = data["through_match_by_delay_ms"][key]
            self.assertEqual(row["last_height"], height)
            self.assertEqual(row["arrival_ms"], data["decision_ms"] + int(key))
            self.assertEqual(row["cancel_requests"], cancels)
            self.assertEqual(row["cancel_by_numeric_id"] + row["cancel_by_client_id"], cancels)
            self.assertEqual(row["new"] + row["modify"], sum(row["new_and_modified_tif"].values()))
            flags = row["cancel_f_by_action"]
            self.assertEqual(sum(f["true"] for f in flags.values()), cancels - 1)
            self.assertEqual(flags["cancelByCloid"]["absent"], 1)


if __name__ == "__main__":
    unittest.main()
