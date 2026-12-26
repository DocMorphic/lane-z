"""Audit exactly the published entries, including partial, stale and missing observations."""

import json
import unittest

from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v11 import frozen
from lane_z.tsla_v11_december import DAYS
from lane_z.tsla_v11_fills import REFERENCES, inspect_fill, summarize, totals
from test_tsla_v11_replay import T, U, simulate, state, tape


class FillAuditTests(unittest.TestCase):
    def test_following_snapshot_does_not_change_fill(self):
        for later, expected in ((state(T + U // 2, lots=210), 210),
                                (state(T + U // 2, ask=251), 0),
                                (state(T + U // 2), 400),
                                (state(T + U * 3), None)):
            states = [state(T), later, state(T + 30 * U), state(T + 70 * U)]
            fast, feed = tape(states=states)
            slow, _ = tape(states=states, delay=500)
            trade, = simulate(fast, feed)["trades"]
            audit = inspect_fill(trade, feed, fast, slow)
            self.assertTrue(audit["book_at_or_before_decision"])
            self.assertEqual(audit["entry_lots"], 400)
            self.assertEqual(audit["next_lots"], expected)
            self.assertEqual(audit["at_500ms_lots"], expected if expected is not None else 400)
            with self.assertRaises(ValueError):
                inspect_fill(dict(trade, entry_lots=399), feed, fast)

    def test_missing_block_is_unknown_even_if_next_book_is_good(self):
        fast, feed = tape()
        slow, _ = tape(delay=500, blocks=[T, T + 2 * U])
        trade, = simulate(fast, feed, [(T, -1)])["trades"]
        audit = inspect_fill(trade, feed, fast, slow)
        self.assertFalse(audit["book_at_or_before_decision"])
        self.assertEqual(audit["next_lots"], 400)
        self.assertIsNone(audit["at_500ms_lots"])
        self.assertEqual(summarize([audit], "at_500ms_lots")["unknown"]["count"], 1)

    def test_reconcile_every_published_fill(self):
        report = json.loads((REPORTS / "tsla-v11-fills.json").read_bytes())
        self.assertEqual(report["sha256"], REFERENCES)
        self.assertEqual(tuple(report["by_day"]), DAYS)
        self.assertEqual(totals(report["by_day"]), report["summary"])
        for group, digest in REFERENCES.items():
            previous = frozen(REPORTS / f"tsla-v11-v1-{group}.json", digest)
            for day, record in previous["by_day"].items():
                for speed in ("250", "500"):
                    trades = record["runs"][f"original_{speed}"]["trades"]
                    rows = report["by_day"][day][speed]
                    for r, t in zip(rows, trades, strict=True):
                        for key in ("entry_lots", "decision", "net_usd"):
                            self.assertEqual(r[key], t[key])
                        self.assertGreaterEqual(r["book_age_us"], 0)
                        self.assertEqual(r["book_at_or_before_decision"],
                                         t["first_fill"] - r["book_age_us"] <= t["decision"])
                        self.assertEqual("at_500ms_lots" in r, speed == "250")


if __name__ == "__main__":
    unittest.main()
