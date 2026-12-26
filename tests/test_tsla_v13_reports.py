"""Reconcile published V13 orders, costs, delivery phases and per-week decisions offline."""

import json
import unittest

from lane_z.data import US_PER_HOUR
from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v11 import frozen, summary
from lane_z.tsla_v11_v1 import PHASES, trace_summary
from lane_z.tsla_v13 import CASES, DELAYS, GROUPS, RESERVED, grade, verdict
from lane_z.tsla_v13_days import INPUT_SHA256, _digest


FOLDER = REPORTS / "tsla-v13"


def read_period(group, info):
    report = frozen(FOLDER / f"{group}.json", info["ledger_sha256"])
    if report["mode"] != "paper_only_archive_replay" or report["group"] != group:
        raise ValueError("unexpected paper ledger")
    return report["by_day"]


class LedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((FOLDER / "summary.json").read_bytes())
        cls.groups = cls.report["groups"]
        cls.daily = {g: read_period(g, info) for g, info in cls.groups.items()}

    def test_calendar_archives_and_setups(self):
        self.assertEqual(self.report["mode"], "paper_only_archive_replay")
        self.assertEqual(set(self.groups), set(GROUPS))
        self.assertEqual(self.report["decision"], verdict(self.groups))
        self.assertEqual(tuple(self.report["assumptions"]["phases"]), PHASES)
        self.assertEqual(tuple(self.report["assumptions"]["delays_ms"]), DELAYS)
        for group, info in self.groups.items():
            self.assertEqual(info["reserved"], group in RESERVED)
            self.assertEqual(tuple(self.daily[group]), GROUPS[group])
            self.assertEqual(tuple(info["days"]), GROUPS[group])
            days = 3 if group == "regular" else 7
            self.assertAlmostEqual(info["cash_usd"], 200 * (1.04 ** (days/365) - 1))
            for day, row in self.daily[group].items():
                if group in RESERVED:
                    self.assertEqual(_digest(day, row["inputs"]), INPUT_SHA256[day])
                counts = row["filter_counts"]
                chain = [counts[k] for k in ("checks", "fresh", "tight", "trending", "pulled_back")]
                self.assertEqual(chain[0], 360)
                self.assertEqual(chain, sorted(chain, reverse=True))
                self.assertLessEqual(len(row["signals"]), chain[-1])
                for s in row["signals"]:
                    self.assertGreaterEqual(s["side"] * s["trend_bps"], 30 - 1e-8)
                    self.assertGreaterEqual(s["pullback_bps"], 5 - 1e-8)
                    self.assertLessEqual(s["pullback_bps"] * 2, abs(s["trend_bps"]) + 1e-8)
                    self.assertGreaterEqual(s["recovery_bps"] * 2, s["pullback_bps"] - 1e-8)

    def test_orders_do_not_overlap_or_cross_funding(self):
        for daily in self.daily.values():
            for day, row in daily.items():
                signals = {s["decision"]: s["side"] for s in row["signals"]}
                self.assertEqual(len(signals), len(row["signals"]))
                _, start, stop, _ = window_bounds(day, "regular")
                for name, run in row["runs"].items():
                    case, speed = name.rsplit("_", 1)
                    rule, travel = CASES[case], int(speed) * 1_000
                    free = start + 20 * 60_000_000
                    for trade in run["trades"]:
                        sent, fill, exit_at = (trade[k] for k in ("decision", "first_fill", "exit_time"))
                        self.assertEqual(signals[sent] * rule.direction, trade["side"])
                        self.assertGreaterEqual(sent, free)
                        self.assertGreaterEqual(fill - sent, travel)
                        self.assertGreaterEqual(exit_at - fill, rule.hold_s * 1_000_000 + travel)
                        self.assertLess(exit_at, stop)
                        self.assertEqual(sent // US_PER_HOUR, exit_at // US_PER_HOUR)
                        self.assertGreaterEqual(sent % US_PER_HOUR, 30_000_000)
                        self.assertLess(sent % US_PER_HOUR + (rule.hold_s + 39) * 1_000_000, US_PER_HOUR)
                        free = exit_at + 500_000
                        entry, close = trade["entry_usd"], trade["exit_usd"]
                        self.assertLessEqual(entry, 100.05 + 1e-8)
                        self.assertAlmostEqual(entry, trade["entry_lots"] * .001 * trade["entry_price"])
                        self.assertAlmostEqual(close, trade["entry_lots"] * .001 * trade["exit_price"])
                        self.assertAlmostEqual(trade["gross_usd"], trade["side"] * (close - entry))
                        self.assertAlmostEqual(trade["fees_usd"], (entry + close) * .00009)
                        self.assertAlmostEqual(trade["slippage_usd"], (entry + close) * .00005)
                        self.assertAlmostEqual(trade["net_usd"], trade["gross_usd"] - (entry + close) * .00014)
                    if run["scoreable"]:
                        n = run["counts"]
                        self.assertEqual(n["entry_orders"] - n["entry_misses"], len(run["trades"]))
                        self.assertAlmostEqual(run["net_usd"], sum(t["net_usd"] for t in run["trades"]))
                    else:
                        self.assertNotIn("net_usd", run)

    def test_totals_and_assessments_rebuilt_from_daily_paths(self):
        for group, info in self.groups.items():
            daily = self.daily[group]
            total = info["summary"]
            self.assertEqual(set(total), {f"{c}_{d}" for c in CASES for d in DELAYS})
            for name, stats in total.items():
                parts = [row["runs"][name] for row in daily.values()]
                self.assertEqual(summary([{"counts": r["counts"], "trades": r["trades"],
                                           "failure": next(iter(r["failures"]), None)} for r in parts]), stats)
            for d in map(str, DELAYS):
                timing = trace_summary([row["trace"][d] for row in daily.values()], info["cash_usd"])
                self.assertEqual(timing, info["timing"][d])
                self.assertEqual(info["grades"][d], grade(total["base_" + d], total["extra_" + d],
                                                         total["refresh_" + d], timing, info["cash_usd"]))


class ComparisonTests(unittest.TestCase):
    def test_paired_differences_equal_published_pnl_changes(self):
        from lane_z.tsla_v13_review import review

        report, compare = review(FOLDER)
        for group, names in (("reserved", RESERVED), ("all", GROUPS)):
            for key, attribution in compare[group].items():
                stats = [report["groups"][n]["summary"] for n in names]
                before, after = ([g[k] for g in stats] for k in ("base_500", key))
                self.assertEqual(attribution["scoreable"], all(p["scoreable"] for p in before + after))
                if not attribution["scoreable"]:
                    continue
                common = attribution["equal_size"] + attribution["different_size"]
                self.assertEqual(sum(r["round_trips"] for r in before), common + attribution["only_500"])
                self.assertEqual(sum(r["round_trips"] for r in after), common + attribution["only_alternative"])
                diff = sum(a["net_usd"] - b["net_usd"] for b, a in zip(before, after, strict=True))
                self.assertAlmostEqual(attribution["total_delta_usd"], diff)
                self.assertAlmostEqual(attribution["matched_alternative_usd"] - attribution["matched_500_usd"],
                                       diff - attribution["other_trades_delta_usd"])

    def test_partial_size_and_unresolved_positions_are_separate(self):
        from lane_z.tsla_v13_review import attribute

        trade = {"decision": 1, "side": 1, "entry_lots": 200, "net_usd": 1}
        base = {"scoreable": True, "trades": [trade]}
        other = {"scoreable": True, "trades": [dict(trade, entry_lots=100, net_usd=.4)]}
        ledgers = [{"runs": {"base_500": base, "test": other}}]
        diff = attribute(ledgers, "test")
        self.assertEqual(diff["different_size"], 1)
        self.assertEqual(diff["equal_size"], 0)
        self.assertAlmostEqual(diff["other_trades_delta_usd"], -.6)
        other["trades"][0]["side"] = -1
        with self.assertRaises(ValueError):
            attribute(ledgers, "test")
        other["scoreable"] = False
        self.assertEqual(attribute(ledgers, "test"), {"scoreable": False})
