"""Reconcile the archived V16 paper ledgers without raw market data."""

import json
import unittest
from collections import Counter

from lane_z.data import US_PER_HOUR
from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_v11 import frozen
from lane_z.tsla_v15 import read_ledger
from lane_z.tsla_v16 import CASES, GROUPS, REPORTS, assess, summarize, totals
from lane_z.tsla_v16_review import pair_fills, review
from lane_z.tsla_v16_supplement import BOOKS, PRIMARY


class PersistentQuoteReports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = REPORTS / "tsla-v16"
        cls.report = json.loads((cls.folder / "summary.json").read_bytes())
        cls.daily = cls.report["daily"]

    def test_calendar_and_scenarios(self):
        self.assertEqual(self.report["mode"], "paper_only_archive_replay")
        self.assertEqual(self.report["dates"], {k: list(v) for k, v in GROUPS.items()})
        self.assertEqual(self.report["assessment"], assess(self.daily))
        for day, row in self.daily.items():
            _, start, stop, _ = window_bounds(day, "regular")
            self.assertEqual(stop - start, 380 * 60_000_000)
            self.assertEqual(set(row["intervals"]), set(CASES))
            self.assertEqual(set(row["summary"]), set(CASES))
            for case, paths in row["intervals"].items():
                self.assertEqual(len(paths), 7)
                cursor = start
                for path in paths:
                    self.assertEqual(path["start"], cursor)
                    cursor = min(stop, (cursor // US_PER_HOUR + 1) * US_PER_HOUR)
                    self.assertEqual(path["stop"], cursor)
                self.assertEqual(cursor, stop)
                self.check_totals(row["summary"][case], paths)
        for group, days in GROUPS.items():
            for case in CASES:
                paths = [p for d in days for p in self.daily[d]["intervals"][case]]
                self.check_totals(self.report["groups"][group][case], paths)

    def check_totals(self, result, paths):
        self.assertEqual(result, totals(paths))
        failures = [p["failure"] for p in paths if p["failure"]]
        if failures:
            self.assertEqual(result, dict(scoreable=False, failures=failures, intervals=len(paths)))
            return
        maker = sum(p["maker_usd"] for p in paths)
        taker = sum(p["taker_usd"] for p in paths)
        gross = sum(p["gross_usd"] for p in paths)
        fees = maker * .00003 + taker * .00009
        slip = (maker + taker) * .00005
        self.assertAlmostEqual(result["fees_usd"], fees)
        self.assertAlmostEqual(result["slippage_usd"], slip)
        self.assertAlmostEqual(result["net_usd"], gross - fees - slip)
        self.assertAlmostEqual(result["net_double_usd"], gross - fees - 2*slip)
        self.assertAlmostEqual(result["net_bps"], (gross - fees - slip) * 10000 / (maker + taker))
        duration = sum(p["stop"] - p["start"] for p in paths)
        for share, keys in (("both", ("both_us",)), ("one", ("bid_us", "ask_us")), ("idle", ("idle_us",))):
            self.assertAlmostEqual(result[share + "_share"], sum(p[k] for p in paths for k in keys) / duration)

    def test_supplement_is_separate_and_uses_same_parameters(self):
        folder = REPORTS / "tsla-v16-supplement"
        extra = json.loads((folder / "summary.json").read_bytes())
        self.assertTrue(extra["execution_cross_check_only"])
        self.assertEqual(extra["primary_sha256"], PRIMARY)
        self.assertEqual(frozen(self.folder / "summary.json", PRIMARY), self.report)
        self.assertEqual(extra["assumptions"], self.report["assumptions"])
        self.assertEqual(list(extra["daily"]), list(BOOKS))
        for day, row in extra["daily"].items():
            self.assertEqual(len(row["books_sha256"]), 7)
            for k in CASES:
                paths = row["intervals"][k]
                self.assertEqual([(p["start"], p["stop"]) for p in paths],
                                 [(p["start"], p["stop"]) for p in self.daily[day]["intervals"][k]])
                self.check_totals(row["summary"][k], paths)
        for k in CASES:
            self.check_totals(extra["summary"][k], [p for r in extra["daily"].values() for p in r["intervals"][k]])
        self.check_ledger(folder, extra["daily"])
        self.assertEqual(review(folder)["scored"], ["2026-05-01", "2026-06-01"])

    def test_fifo_partial_close_and_reversal(self):
        def fill(side, lots, value, maker=True):
            return dict(side=side, lots=lots, usd=value, maker=maker)

        fills = [fill(1, 10, 4), fill(1, 10, 5), fill(-1, 5, 3), fill(-1, 20, 10), fill(1, 5, 2, False)]
        costs = self.report["assumptions"]
        paired = pair_fills(fills, costs)
        self.assertEqual(paired["resting_lots"], 20)
        self.assertEqual(paired["forced_lots"], 5)
        self.assertAlmostEqual(paired["resting_net_usd"], 1.5 - 19.5*.00008)
        self.assertAlmostEqual(paired["forced_net_usd"], .5 - 2.5*.00008 - 2*.00014)
        with self.assertRaises(ValueError):
            pair_fills(fills[:-1], costs)

    def test_ledger_inventory_and_quote_lifetimes(self):
        self.check_ledger(self.folder, self.daily)
        self.assertEqual(review(self.folder)["scored"], list(GROUPS["comparison"]))

    def check_ledger(self, folder, daily):
        for day, row in daily.items():
            ledger = read_ledger(folder / f"{day}.json.gz", row["ledger_sha256"])
            self.assertEqual([summarize(p) for p in ledger], row["intervals"]["base_500"])
            for p, interval in zip(ledger, row["intervals"]["base_500"], strict=True):
                inventory = peak = 0
                cursor = p["start"]
                for f in p["fills"]:
                    self.assertTrue(cursor <= f["time"] < p["stop"])
                    cursor = f["time"]
                    self.assertIn(f["side"], (-1, 1))
                    self.assertGreater(f["lots"], 0)
                    inventory += f["side"] * f["lots"]
                    peak = max(peak, abs(inventory))
                    if not f["maker"]:
                        self.assertEqual(inventory, 0)
                self.assertEqual(peak, p["peak_lots"])
                self.assertLessEqual(peak, 300)
                if not p["failure"]:
                    self.assertEqual(inventory, 0)
                    buys = sum(f["usd"] for f in p["fills"] if f["side"] == 1)
                    sales = sum(f["usd"] for f in p["fills"] if f["side"] == -1)
                    self.assertAlmostEqual(interval["gross_usd"], sales - buys)
                    self.assertAlmostEqual(interval["maker_usd"] + interval["taker_usd"], sales + buys)
                    self.check_lifetimes(p)

    def check_lifetimes(self, path):
        # Process prints before retirement and reposts at the same timestamp.
        orders, counts = path["orders"], path["counts"]
        self.assertEqual(len(orders), counts["posted"] - counts.get("rejected", 0))
        events = [(o["placed"], 2, i) for i, o in enumerate(orders)]
        events.extend((o["end"], 1, i) for i, o in enumerate(orders))
        events.extend((f["time"], 0, i) for i, f in enumerate(path["fills"]))
        live, filled, elapsed = {}, Counter(), Counter()
        cursor = path["start"]
        for stamp, action, i in sorted(events):
            self.assertTrue(cursor <= stamp < path["stop"])
            elapsed[tuple(sorted(live))] += stamp - cursor
            cursor = stamp
            if action == 2:
                side = orders[i]["side"]
                self.assertNotIn(side, live)
                live[side] = i
                if len(live) == 2:
                    self.assertLess(orders[live[1]]["price"], orders[live[-1]]["price"])
            elif action == 1:
                self.assertEqual(live.pop(orders[i]["side"]), i)
                self.assertEqual(orders[i]["filled"], filled[i])
            else:
                f = path["fills"][i]
                if not f["maker"]:
                    self.assertFalse(live)
                    continue
                j = live[f["side"]]
                self.assertAlmostEqual(f["usd"], f["lots"] * orders[j]["price"] / 1000)
                filled[j] += f["lots"]
                self.assertLessEqual(filled[j], 50)
                self.assertEqual(filled[j] == 50, stamp == orders[j]["end"])
        self.assertFalse(live)
        elapsed[()] += path["stop"] - cursor
        for key, sides in (("idle", ()), ("bid", (1,)), ("ask", (-1,)), ("both", (-1, 1))):
            self.assertEqual(elapsed[sides], path[key + "_us"])
