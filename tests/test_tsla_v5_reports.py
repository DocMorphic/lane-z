"""Reconcile the archived V5 comparisons without access to the market tapes."""

import hashlib
import json
import unittest
from collections import defaultdict

from lane_z.data import US_PER_HOUR
from lane_z.tsla_execution import execution_summary
from lane_z.tsla_v4 import summary
from lane_z.tsla_v5 import GROUPS
from lane_z.tsla_v5_compare import compare, comparison
from lane_z.tsla_v5_data import gap_times
from test_tsla_v2_reports import REPORTS, RESULTS, reconstruct


def published(group):
    return json.loads((REPORTS / f"tsla-v5-{group}.json").read_bytes())


class ArchivedBlockTests(unittest.TestCase):
    def test_control_clock_reproduces_earlier_trades(self):
        for group in ("tsla", "nvda"):
            original = "tardis" if group == "tsla" else group
            prior = json.loads((REPORTS / f"tsla-touch-{original}.json").read_bytes())
            for day, obs in published(group)["by_day"].items():
                before = prior["by_day"][day]
                self.assertLessEqual(obs["sha256"].items(), before["sha256"].items())
                v1 = before["scenarios"]["regular"]["rules"]["v1"]
                nominal = obs["runs"]["v1"]["nominal"]
                self.assertEqual(reconstruct(v1), reconstruct({**nominal["stats"], "trades": nominal["trades"]}))

    def test_reports_use_the_expected_markets_and_clocks(self):
        clocks = {}
        for group, (target, dates) in GROUPS.items():
            result = published(group)
            self.assertEqual(result["mode"], "paper_only_archive_replay")
            self.assertEqual(result["symbol"], "xyz:" + target)
            self.assertEqual(tuple(result["by_day"]), dates)
            if group == "early":
                self.assertIsNone(result["v1_source"])
            else:
                model = "binance.json" if target == "NVDA" else "tsla-execution-500ms.json"
                self.assertEqual(result["v1_sha256"], hashlib.sha256((RESULTS / model).read_bytes()).hexdigest())
            for day, daily in result["by_day"].items():
                self.assertIn(f"tardis/{day}-XYZ-{target}.csv.gz", daily["sha256"])
                self.assertIn(f"tardis/{day}-{target}USDT.csv.gz", daily["sha256"])
                self.assertIn(f"tsla-depth/{day}-XYZ-{target}-trades.csv.gz", daily["sha256"])
                self.assertEqual(set(daily["clock_sha256"]), {f"{day}-{s}.csv.gz" for s in ("BTC", "ETH")})
                self.assertEqual(clocks.setdefault(day, daily["clock_sha256"]), daily["clock_sha256"])
                self.assertEqual("v1" in daily["runs"], group != "early")

    def test_order_times_costs_and_unknown_arrivals(self):
        for group in GROUPS:
            result = published(group)
            aggregates = defaultdict(list)
            for day, daily in result["by_day"].items():
                for name, runs in daily["runs"].items():
                    for case, row in runs.items():
                        with self.subTest(group=group, day=day, name=name, case=case):
                            order = reconstruct({**row["stats"], "trades": row["trades"]})
                            self.assertEqual(execution_summary([order]), row["stats"])
                            self.assertLessEqual(order.attempts, row["eligible"])
                            self.assertLessEqual(row.get("unknown_block_attempts", 0), order.unknown_entries)
                            aggregates[name, case].append(order)
                            self.check_trades(name, case, row)
            for (name, case), days in aggregates.items():
                period = summary(days)
                self.assertEqual(result["summary"][name][case], period)
                self.assertEqual("net_usd" in period, period["scoreable"])

    def test_december_crosscheck_keeps_signal_inputs_and_reprices_both_legs(self):
        raw = (REPORTS / "tsla-v5-clock.json").read_bytes()
        info = json.loads(raw)
        day = info["day"]
        self.assertEqual(len(gap_times(info)), 10)
        for group in GROUPS.keys() - {"early"}:
            prior = published(group)
            checked = published(f"{group}-check")
            self.assertEqual(checked["block_evidence_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(checked["v1_sha256"], prior["v1_sha256"])
            self.assertEqual(list(checked["by_day"]), [day])
            sources = checked["additional_execution_sha256"]
            self.assertEqual(set(sources), {
                f"hyperliquid_futures/{day}/{hour}/{checked['symbol']}_orderbook.parquet"
                for hour in range(14, 21)})
            daily = checked["by_day"][day]
            for key in ("sha256", "clock_sha256", "signals"):
                self.assertEqual(daily[key], prior["by_day"][day][key])
            for name, runs in daily["runs"].items():
                for case, row in runs.items():
                    with self.subTest(group=group, name=name, case=case):
                        self.check_trades(name, case, row)
                        result = reconstruct({**row["stats"], "trades": row["trades"]})
                        self.assertEqual(execution_summary([result]), row["stats"])
                        self.assertEqual(summary([result]), checked["summary"][name][case])

    def test_explorer_pairs_cannot_skip_a_height_or_exclude_the_arrival(self):
        pair = {"arrival_ms": 150, "before": {"height": 9, "blockTime": 110},
                "after": {"height": 10, "blockTime": 150}}
        self.assertEqual(gap_times({"day": "1970-01-01", "brackets": [pair]}).tolist(), [110_000, 150_000])
        for bad in ([pair, pair], [{**pair, "arrival_ms": 110}],
                    [{**pair, "after": {"height": 11, "blockTime": 150}}]):
            with self.assertRaises(ValueError):
                gap_times({"day": "1970-01-01", "brackets": bad})

        with self.assertRaises(ValueError):
            gap_times({"day": "2026-12-01", "brackets": [pair]})

    def test_comparison_replaces_december_once_and_fails_closed(self):
        raw = (REPORTS / "tsla-v5-clock.json").read_bytes()
        original = published("tsla")
        checked = published("tsla-check")
        self.assertFalse(original["summary"]["v1"]["block"]["scoreable"])
        self.assertTrue(checked["summary"]["v1"]["block"]["scoreable"])
        for target, methods in comparison(REPORTS):
            prior = published(target.lower())
            rerun = published(target.lower() + "-check")
            for rule, cases in methods.items():
                for case, period in cases.items():
                    rows = []
                    for day in GROUPS[target.lower()][1]:
                        daily = rerun["by_day"].get(day, prior["by_day"][day])
                        r = daily["runs"][rule][case]
                        rows.append(reconstruct({**r["stats"], "trades": r["trades"]}))
                    self.assertEqual(period, summary(rows))
        for bad in ({"symbol": "xyz:NVDA"}, {"by_day": original["by_day"]}, {"cadence_ms": 100}):
            with self.assertRaises(ValueError):
                compare(original, {**checked, **bad}, raw)
        checked["by_day"]["2026-12-01"]["signals"]["0"]["v1"] += 1
        with self.assertRaises(ValueError):
            compare(original, checked, raw)

    def check_trades(self, name, case, row):
        delay = 750_000 if case == "slow" else 500_000
        cap = {"extended": 2_000, "nominal": 0}.get(case, 500)
        available = 0
        for t in row["trades"]:
            self.assertLessEqual(available, t["decision"])
            self.assertTrue(0 <= t["entry_wait_ms"] <= cap)
            self.assertEqual(t["entry_time"], t["decision"] + delay + t["entry_wait_ms"] * 1000)
            self.assertEqual(t["entry_time"] // US_PER_HOUR, t["exit_time"] // US_PER_HOUR)
            duration = t["exit_time"] - t["entry_time"] - delay
            checkpoints = (5, 30) if name == "v1" else (5,)
            self.assertTrue(any(0 <= duration - hold * 1_000_000 <= 10_000_000 + cap * 1000 for hold in checkpoints))
            turnover = 2 * t["entry_usd"] + t["side"] * t["gross_usd"]
            self.assertAlmostEqual(t["net_usd"], t["gross_usd"] - 0.00014 * turnover)
            available = t["exit_time"] + delay


if __name__ == "__main__":
    unittest.main()
