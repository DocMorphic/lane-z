"""Reconcile session forecasts, simulated lots, costs and simultaneous orders offline."""

import json
import unittest

from lane_z.data import US_PER_HOUR
from lane_z.tsla_cadence import TARDIS_CHECK, window_bounds
from lane_z.tsla_v10_replay import ACK
from lane_z.tsla_v15 import POLICIES, REPORTS, STRESS, assess, read_ledger, totals
from lane_z.tsla_v15_replay import CADENCE, REST
from lane_z.tsla_v15_schedule import SLOT_US, assessment, schedule


class QuoteReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = REPORTS / "tsla-v15"
        cls.report = json.loads((folder / "summary.json").read_bytes())
        cls.daily = cls.report["daily"]
        cls.runs = {d: read_ledger(folder / f"{d}.json.gz", r["ledger_sha256"]) for d, r in cls.daily.items()}

    def test_schedule_and_coverage(self):
        self.assertEqual(self.report["mode"], "paper_only_archive_replay")
        self.assertEqual(tuple(self.daily), TARDIS_CHECK)
        selected = schedule(self.report["training"])
        self.assertEqual(selected, self.report["selected"])
        for row in self.daily.values():
            profile = row["profile"]
            self.assertEqual(row["forecast"], assessment(profile, selected))
            for key in ("valid", "wide"):
                self.assertEqual(profile[key], sum(r[key] for r in profile["slots"]))
            self.assertEqual(profile["checks"], 380 * 60)

    def test_each_cycle_balances_and_pays_on_both_orders_and_the_unwind(self):
        for d, runs in self.runs.items():
            _, start, stop, _ = window_bounds(d, "regular")
            for name, run in runs.items():
                free = start
                delay = int(name.split("_")[-1]) * 1000
                for t in run["trades"]:
                    sent, match, cancel, flat = (t[k] for k in ("decision", "arrival", "cancel_at", "flat_at"))
                    self.assertGreaterEqual(sent, free)
                    self.assertEqual((sent - start) % CADENCE, 0)
                    if name.startswith("planned_"):
                        self.assertIn((sent - start) // SLOT_US, self.report["selected"])
                    self.assertGreaterEqual(match - sent, delay)
                    self.assertGreaterEqual(cancel - match, ACK + REST + delay)
                    self.assertEqual(sent // US_PER_HOUR, flat // US_PER_HOUR)
                    self.assertLess(flat, stop)
                    free = flat + ACK
                    buy, sell = t["buy_lots"], t["sell_lots"]
                    self.assertGreater(buy + sell, 0)
                    self.assertLessEqual(max(buy, sell), t["requested_lots"])
                    self.assertLessEqual(t["requested_lots"] * t["ask"] / 1000, 100 + 1e-8)
                    for key in ("buy", "sell"):
                        first, last = t["first_" + key], t["last_" + key]
                        if t[key + "_lots"]:
                            self.assertTrue(match < first <= last < cancel + int("_cancel_" in name))
                        else:
                            self.assertIsNone(first)
                            self.assertIsNone(last)
                    self.assertEqual(t["matched_lots"], min(buy, sell))
                    self.assertEqual(t["inventory_lots"], buy - sell)
                    exit_usd = t["exit_usd"]
                    if buy == sell:
                        self.assertEqual(flat, cancel)
                        self.assertEqual(exit_usd, 0)
                    else:
                        self.assertGreaterEqual(flat - cancel, ACK + delay)
                        self.assertGreater(exit_usd, 0)
                    spent, received = buy * t["bid"] / 1000, sell * t["ask"] / 1000
                    gross = received - spent + (exit_usd if buy > sell else -exit_usd)
                    fees = (spent + received) * .00003 + exit_usd * .00009
                    slip = (spent + received + exit_usd) * .00005
                    self.assertAlmostEqual(gross, t["gross_usd"])
                    self.assertAlmostEqual(gross, t["spread_usd"] + t["unwind_usd"])
                    self.assertAlmostEqual(fees, t["fees_usd"])
                    self.assertAlmostEqual(slip, t["slippage_usd"])
                    self.assertAlmostEqual(gross - fees - slip, t["net_usd"])
                    self.assertAlmostEqual(gross - fees - 2*slip, t["net_double_usd"])

    def test_summaries_and_failure_handling(self):
        keys = {f"{p}_{d}" for p in POLICIES for d in (500, 1000, 2000)}
        keys.update(f"{p}_{s}_500" for p in POLICIES for s in STRESS)
        self.assertEqual(set(self.report["summary"]), keys)
        for day, runs in self.runs.items():
            self.assertEqual(set(runs), keys)
            for k, run in runs.items():
                self.assertEqual(totals([run]), self.daily[day]["summary"][k])
                if not run["failure"]:
                    c = run["counts"]
                    self.assertEqual(c["checks"], 1520)
                    self.assertEqual(2*c["pairs"], sum(c.get(f, 0) for f in
                                                        ("post_only_reject", "partial", "filled", "expired")))
                    self.assertEqual(c.get("filled", 0) + c.get("partial", 0),
                                     sum((t["buy_lots"] > 0) + (t["sell_lots"] > 0) for t in run["trades"]))
        for key in keys:
            self.assertEqual(totals([r[key] for r in self.runs.values()]), self.report["summary"][key])
        self.assertEqual(assess(self.daily), self.report["assessment"])
        incomplete = totals([{"counts": {}, "trades": [], "failure": "unknown_cancel"}])
        self.assertFalse(incomplete["scoreable"])
        self.assertNotIn("net_usd", incomplete)
