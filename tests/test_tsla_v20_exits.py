"""Diagnostic exit reasons must reconcile to unchanged replay fills and net cash."""

import hashlib
import json
import unittest

from lane_z.tsla_v15 import read_ledger
from lane_z.tsla_v20 import MAIN, FOLDER
from lane_z.tsla_v20_exits import attribute, breakdown
from lane_z.tsla_v20_review import review


class TriggerTests(unittest.TestCase):
    def test_partial_resting_exit_before_an_aggressive_close(self):
        costs = dict(slippage_bps=.5, maker_fee_bps=.3, taker_fee_bps=.9)
        path = dict(failure=None, start=0, stop=8, counts={"feed_exits": 1}, fills=[
            dict(time=1, lots=30, side=1, maker=True, usd=12),
            dict(time=2, lots=20, side=-1, maker=True, usd=8.1),
            dict(time=5, lots=10, side=-1, maker=False, usd=3.9)])
        event = dict(trigger=3, requested=4, time=5, side=-1, lots=10, reason="feed", cause="stale")
        result = attribute([path], [event], costs)
        self.assertAlmostEqual(result[0]["gross_usd"], -.1)
        self.assertAlmostEqual(result[0]["net_usd"], -.1 - 4*.00008 - 3.9*.00014)
        for events in ([], [event, event], [dict(event, lots=30)], [dict(event, cause="residual")]):
            with self.assertRaises(ValueError):
                attribute([path], events, costs)


class PublishedExits(unittest.TestCase):
    def test_all_complete_dates_and_only_forced_lots(self):
        raw = (FOLDER / "summary.json").read_bytes()
        report = json.loads(raw)
        audit = json.loads((FOLDER.parent / "exits.json").read_bytes())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), audit["replay_sha256"])
        days = audit["complete_days"]
        self.assertEqual(set(days), {d for d, r in report["daily"].items() if r["summary"][MAIN]["scoreable"]})
        for d, events in days.items():
            ledger = read_ledger(FOLDER / f"{d}.json.gz", report["daily"][d]["ledger_sha256"])
            stamps = [{k: v for k, v in e.items() if k not in ("net_usd", "gross_usd")} for e in events]
            self.assertEqual(attribute(ledger["runs"][MAIN], stamps, report["assumptions"]), events)
        self.assertEqual(breakdown(days), audit["causes"])
        closed = review()["by_close"]
        for field in ("lots", "gross_usd", "net_usd"):
            self.assertAlmostEqual(sum(c[field] for c in audit["causes"].values()), closed["forced_" + field])
