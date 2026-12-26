"""Reconcile the archived V14 TSLA portfolios without fetching market files."""

import unittest

from lane_z.data import US_PER_HOUR
from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v11 import frozen
from lane_z.tsla_v13_days import _digest
from lane_z.tsla_v13_order import DELAYS
from lane_z.tsla_v14 import CASES
from lane_z.tsla_v14_days import BYBIT, DIGEST, FINE, MANIFEST, OVERLAP, RESERVED, WEEKLY
from lane_z.tsla_v14_review import combine, review


class LedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report, cls.daily = review(REPORTS / "tsla-v14")
        cls.pins = frozen(MANIFEST, DIGEST)

    def test_calendar_sources_gaps_and_freshness(self):
        for g, days in self.daily.items():
            for day, row in days.items():
                source = row["inputs"]
                if g in RESERVED:
                    self.assertEqual(_digest(day, source), self.pins["weekly"][day])
                if g in BYBIT:
                    self.assertEqual(source["bybit"]["sha256"], self.pins["bybit"][day])
                self.assertEqual(row["filter_counts"]["signals"], len(row["signals"]))
                self.assertEqual(row["filter_counts"]["checks"], 380 * 60)
                _, start, stop, _ = window_bounds(day, "regular")
                for key in ("signals", "lag_signals"):
                    previous = 0
                    for event in row[key]:
                        self.assertGreaterEqual(event["decision"] - previous, 30_000_000)
                        previous = event["decision"]
                        self.assertTrue(start + 305_000_000 <= previous < stop)
                        self.assertTrue(240 <= event["pairs"] <= 300)
                        self.assertGreaterEqual(min(event["gap_bps"], event["previous_bps"]), 8 - 1e-8)
                        self.assertTrue(419_000 <= event["hl_age_us"] <= 1_500_000)
                        floor = 656_000 if key == "lag_signals" else 156_000
                        self.assertTrue(floor <= event["ref_age_us"] <= 1_000_000)
                        self.assertGreater(event["side"] * (event["ref_mid"]/event["ratio"] - event["hl_mid"]), 0)

    def test_reconstruct_every_trade_and_its_costs(self):
        for days in self.daily.values():
            for day, row in days.items():
                _, start, stop, _ = window_bounds(day, "regular")
                signals = {k: {s["decision"]: s for s in row[k]} for k in ("signals", "lag_signals")}
                for key, path in row["runs"].items():
                    case, delay = key.split("_")
                    rule = CASES["base" if case == "lag" else case]
                    events = signals["lag_signals" if case == "lag" else "signals"]
                    free = start
                    for trade in path["trades"]:
                        sent, fill, close = (trade[k] for k in ("decision", "first_fill", "exit_time"))
                        self.assertEqual(trade["side"], events[sent]["side"] * rule.direction)
                        self.assertGreaterEqual(sent, free)
                        self.assertGreaterEqual(fill - sent, int(delay)*1000)
                        self.assertGreaterEqual(close - fill, rule.hold_s*1_000_000 + int(delay)*1000)
                        self.assertEqual(sent // US_PER_HOUR, close // US_PER_HOUR)
                        self.assertLess(close, stop)
                        free = close + 500_000
                        entry = trade["entry_price"] * trade["entry_lots"] / 1000
                        exit_value = trade["exit_price"] * trade["entry_lots"] / 1000
                        # The lot count uses the observed touch. An improved short sale can
                        # collect more than 100 USDC. Bound both sides using the spread cap.
                        mid = events[sent]["hl_mid"]
                        lo, hi = mid * (1 - .00025), mid * (1 + .00025)
                        self.assertLessEqual(trade["entry_lots"] * lo / 1000, 100 + 1e-8)
                        if trade["side"] == 1:
                            self.assertLessEqual(entry, 100 * (1 + rule.cushion_bps/10000) + 1e-8)
                            self.assertLessEqual(trade["entry_price"], hi * (1 + rule.cushion_bps/10000) + 1e-8)
                        else:
                            self.assertGreaterEqual(trade["entry_price"], lo * (1 - rule.cushion_bps/10000) - 1e-8)
                        self.assertAlmostEqual(trade["entry_usd"], entry)
                        self.assertAlmostEqual(trade["exit_usd"], exit_value)
                        turnover = entry + exit_value
                        gross = trade["side"] * (exit_value - entry)
                        self.assertAlmostEqual(trade["fees_usd"], turnover * .00009)
                        self.assertAlmostEqual(trade["slippage_usd"], turnover * .00005)
                        self.assertAlmostEqual(trade["gross_usd"], gross)
                        self.assertAlmostEqual(trade["net_usd"], gross - turnover * .00014)
                    if path["scoreable"]:
                        n = path["counts"]
                        self.assertEqual(n["entry_orders"] - n["entry_misses"], len(path["trades"]))
                        self.assertAlmostEqual(path["net_usd"], sum(t["net_usd"] for t in path["trades"]))
                    else:
                        self.assertNotIn("net_usd", path)

    def test_convergence_and_execution_only_changes(self):
        matched_days = []
        for g, days in self.daily.items():
            for day, row in days.items():
                if row["overlap"]:
                    self.assertIn(g, WEEKLY)
                    matched_days.append(day)
                    self.assertEqual(row["inputs"]["finer"]["sha256"], self.pins["execution_only"][day])
                for d in map(str, DELAYS):
                    path = row["runs"]["base_" + d]
                    self.assertEqual([m["decision"] for m in row["marks"][d]],
                                     [t["decision"] for t in path["trades"]])
                    for mark in row["marks"][d]:
                        if mark["observed"]:
                            self.assertAlmostEqual(mark["end_gap_bps"], mark["start_gap_bps"]
                                                   - mark["hl_bps"] + mark["ref_bps"])
                            self.assertEqual(mark["narrowed"], abs(mark["end_gap_bps"]) < mark["start_gap_bps"] - 1e-8)
                    if row["overlap"] and path["scoreable"]:
                        check = row["overlap"][d]["matched"]
                        self.assertEqual(sum(check["outcomes"].values()), path["counts"]["entry_orders"])
                        self.assertEqual(sum(n for k, n in check["outcomes"].items() if k.startswith("miss_to")),
                                         path["counts"]["entry_misses"])
        self.assertEqual(sorted(matched_days), list(OVERLAP))

    def test_only_disjoint_sessions_can_be_added(self):
        with self.assertRaises(ValueError):
            combine(self.daily, FINE, 500)
        with self.assertRaises(ValueError):
            combine(self.daily, [*WEEKLY, "fine_binance"], 500)
        for d in DELAYS:
            combined = combine(self.daily, WEEKLY, d)
            weeks = [self.report["groups"][g]["summary"][f"base_{d}"] for g in WEEKLY]
            self.assertEqual(combined["scoreable"], all(w["scoreable"] for w in weeks))
            if combined["scoreable"]:
                self.assertEqual(combined["sessions"], 25)
                self.assertEqual(combined["fills"], combined["marks"]["trades"])
                for key in ("net_usd", "fees_usd", "slippage_usd", "gross_usd"):
                    self.assertAlmostEqual(combined[key], sum(w[key] for w in weeks))

    def test_orders_reconcile_with_limits_and_observed_liquidity(self):
        import json
        from lane_z.tsla_v14_orders import transitions

        audit = json.loads((REPORTS / "tsla-v14/orders.json").read_bytes())
        self.assertEqual((audit["mode"], audit["version"], audit["delay_ms"]),
                         ("paper_only_archive_replay", 14, 500))
        self.assertEqual(set(audit["groups"]), set(self.daily))
        for g, group in audit["groups"].items():
            self.assertEqual(group["ledger_sha256"], self.report["groups"][g]["ledger_sha256"])
            self.assertEqual(tuple(group["by_day"]), tuple(self.daily[g]))
            all_orders = []
            for day, orders in group["by_day"].items():
                all_orders.extend(orders)
                record = self.daily[g][day]
                signals = {s["decision"]: s for s in record["signals"]}
                run = record["runs"]["base_500"]
                trades = {t["decision"]: t for t in run["trades"]}
                self.assertEqual(len(orders), run["counts"]["entry_orders"])
                self.assertEqual(len(set(o["decision"] for o in orders)), len(orders))
                for o in orders:
                    sent, match, side = o["decision"], o["match"], o["side"]
                    self.assertEqual(signals[sent]["side"], side)
                    self.assertEqual(sent - o["local_venue_us"], signals[sent]["hl_age_us"])
                    self.assertAlmostEqual(o["limit"], o["local_touch"] * (1 + side * .0005))
                    self.assertEqual(o["requested_lots"], int(100 / o["local_touch"] / .001))
                    if match is not None:
                        self.assertTrue(500_000 <= match - sent <= 1_000_000)
                    for key, stamp in (("at_send", sent), ("at_match", match)):
                        view = o[key]
                        if view["status"] == "unknown":
                            continue
                        self.assertTrue(0 <= stamp - view["snapshot_us"] <= 2_000_000)
                        outside = (view["touch"] - o["limit"]) * side > 0
                        self.assertEqual(outside, view["status"] == "outside_limit")
                        self.assertEqual(view["lots"] > 0, view["status"] == "filled")
                    if run["scoreable"]:
                        self.assertEqual(o["at_match"]["status"] == "filled", sent in trades)
                    if sent in trades:
                        t = trades[sent]
                        self.assertEqual(t["entry_lots"], o["at_match"]["lots"])
                        self.assertEqual(t["first_fill"], match)
                        self.assertLessEqual(side * (t["entry_price"] - o["limit"]), 1e-8)
            self.assertEqual(group["transitions"], transitions(all_orders))
