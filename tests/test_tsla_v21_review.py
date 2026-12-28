"""Public V21 results can be checked without downloads, user files or credentials."""

import json
import unittest
from collections import Counter

from lane_z.tsla_v21 import BASE, FOLDER, MAIN
from lane_z.tsla_v21_review import breakdown, common, review


class ReviewTests(unittest.TestCase):
    def test_idle_interval_is_real_and_a_missing_interval_is_not(self):
        def idle(start):
            return dict(start=start, stop=start+1000, failure=None, gross_usd=0, peak_lots=0,
                        maker_usd=0, taker_usd=0, both_us=0, bid_us=0, ask_us=0,
                        idle_us=1000, filled_orders=0, counts={})
        first, second = idle(0), idle(1000)
        daily = {"d": {"intervals": {MAIN: [first, second], BASE: [first, dict(second, failure="unknown_book")]}}}
        exits = {"d": {MAIN: [Counter(), Counter()], BASE: [Counter(), None]}}
        result = common(daily, exits, ("d",), (MAIN, BASE))
        self.assertEqual(result["full"], {})
        self.assertEqual(result["complete_dates"], [])
        self.assertEqual(result["matched"][MAIN]["intervals"], 1)
        self.assertIsNone(result["matched"][MAIN]["net_bps"])
        self.assertEqual(result["matched"][BASE]["net_usd"], 0)
        with self.assertRaises(ValueError):
            breakdown([first], [Counter(forced_net_usd=-1)])

    def test_published_replay(self):
        result = review(FOLDER / "replay")
        published = json.loads((FOLDER / "review.json").read_bytes())
        self.assertEqual(result, published)
        self.assertEqual(result["paired"]["matched"][BASE]["intervals"],
                         result["paired"]["matched"][MAIN]["intervals"])
        self.assertGreaterEqual(len(result["primary"]["complete_dates"]), len(result["paired"]["complete_dates"]))
