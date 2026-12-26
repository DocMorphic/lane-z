"""Verify the V1 early decision clock, matched entry attribution, and weekly records."""

import json
import unittest

from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v11 import summary
from lane_z.tsla_v11_v1 import GROUPS, PHASES, PRIOR, dates, paired, trace_summary
from test_tsla_v11_replay import T, U, local, simulate, tape


class ComparisonTests(unittest.TestCase):
    def test_v1_uses_only_binance_quotes_received_by_the_check(self):
        fill = T + 250_000
        check = fill + 5 * U
        for direction, move, lag, timer in ((1, -1, 0, 5), (1, -1, 1, 30), (-1, 1, 0, 5),
                                            (-1, 1, 1, 30), (1, 0, 0, 30), (1, 1, 0, 30)):
            leader = local((fill, fill, 249, 250), (check, check + lag, 249 + move, 250 + move))
            result = simulate(*tape(), [(T, direction)], v1_leader=leader)
            trade, = result["trades"]
            self.assertEqual(trade["exit_time"], fill + timer * U + 250_000)
        with self.assertRaises(ValueError):
            simulate(*tape(), hold_s=180, v1_leader=leader)

    def test_matched_entries_require_identical_fills(self):
        trade = simulate(*tape())["trades"][0]
        old = {"scoreable": True, "trades": [trade, dict(trade, decision=T + 120 * U)]}
        other = {"scoreable": True, "trades": [dict(trade, net_usd=1)]}
        self.assertEqual(paired(old, other)["matched"], 1)
        self.assertEqual(paired(old, other)["improved"], 1)
        self.assertEqual(paired(old, other)["only_original"], 1)
        self.assertFalse(paired(old, {"scoreable": False})["scoreable"])
        other["trades"][0]["entry_lots"] -= 1
        with self.assertRaises(ValueError):
            paired(old, other)

    def test_entire_period_required(self):
        complete = [{"scoreable": True, "net_usd": 1}] * len(PHASES)
        broken = complete[:-1] + [{"scoreable": False}]
        self.assertNotIn("median_net_usd", trace_summary([complete, broken], 0))
        with self.assertRaises(ValueError):
            trace_summary([complete[:-1]], 0)

    def test_reconcile_archived_weeks(self):
        for group in GROUPS:
            report = json.loads((REPORTS / f"tsla-v11-v1-{group}.json").read_bytes())
            self.assertEqual(report["mode"], "paper_only_archive_exit_comparison")
            self.assertEqual(report["v11_verified_sha256"], PRIOR if group == "regular" else None)
            self.assertEqual(tuple(report["by_day"]), dates(group))
            self.assertEqual(tuple(report["phases"]), PHASES)
            self.assertAlmostEqual(report["cash_usd"], 200 * (1.04 ** ((3 if group == "regular" else 7) / 365) - 1))
            rows = list(report["by_day"].values())
            portfolios = {}
            for key, stats in report["summary"].items():
                ledgers = [r["runs"][key] for r in rows]
                paths = [{"trades": r["trades"], "counts": r["counts"],
                          "failure": next(iter(r["failures"]), None)} for r in ledgers]
                self.assertEqual(summary(paths), stats)
                portfolios[key] = {"scoreable": stats["scoreable"], "trades": [t for p in paths for t in p["trades"]]}
                for t in portfolios[key]["trades"]:
                    self.assertGreaterEqual(t["exit_time"] - t["first_fill"],
                                            5_000_000 if key.startswith("original") else 180_000_000)
                    self.assertAlmostEqual(t["net_usd"], t["side"] * (t["exit_usd"] - t["entry_usd"])
                                           - (t["entry_usd"] + t["exit_usd"]) * .00014)
            for key, stats in report["timing"].items():
                self.assertEqual(trace_summary([r["trace"][key] for r in rows], report["cash_usd"]), stats)
            for d, stats in report["matched"].items():
                self.assertEqual(paired(portfolios["original_" + d], portfolios["hold180_" + d]), stats)


if __name__ == "__main__":
    unittest.main()
