import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE, US_PER_HOUR, timestamp
from lane_z.model import GRID_MS
from lane_z.replay import run_interleaved
from lane_z.tsla_depth import cryptohft_session, top_quote
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_events import (
    EventReplay, Signals, confirms, event_basis, event_features, price_events, signals,
)
from lane_z.tsla_execution import EXECUTION, REPLAY_FEATURES
from lane_z.tsla_liquidity import healthy_feed, support_holds
from lane_z.tsla_v2 import HALF_DAY, bounds, run_policies, study
from test_replay import START, STEP, quote
from test_tsla_depth import depth


EXEC = replace(EXECUTION, hold_ms=30_000)
MARKETS = ("TSLA", "AAPL", "MSFT", "XYZ100", "TSLAUSDT")
FIRST = START + 13_987


def make_book(rows):
    return Book.observed(np.array(rows, dtype=QUOTE_DTYPE))


def candidates(offsets):
    times = FIRST + np.array(offsets, dtype=np.int64)
    return Signals(times, np.ones(len(times), dtype=np.int8), np.ones(len(times)) * 10,
                   np.ones(len(times), dtype=bool), len(times), len(times))


def paper(tape, *, leader=None, prints=(), execution=EXEC, flat_by=None, first=FIRST):
    states = [depth(int(t - START), [(250, 500)], [(250.01, 500)])
              for t in first + np.arange(240) * STEP]
    target = make_book([top_quote(state) for state in states])
    books = {"TSLA": target, "TSLAUSDT": leader or target}
    return EventReplay("2026-12-03", books, tape, first + 15_000_000, flat_by, execution, states, prints)


class EventFeaturesTests(unittest.TestCase):
    def test_irregular_decisions_match_separately_anchored_training_grid(self):
        rows = {}
        for j, symbol in enumerate(MARKETS):
            records = []
            for i, t in enumerate(np.arange(START, START + 80_000_000, 113_000 + j * 7_000)):
                p = 100 + j + np.sin(i * 0.3 + j) / 10
                records.append(quote(t, t + 39_999, p, p + 0.01, 0.5 + i % 4, 1 + i % 5))
            rows[symbol] = np.array(records, dtype=QUOTE_DTYPE)
        books = {k: Book.observed(v) for k, v in rows.items()}
        times = START + np.array([63_145_222, 63_145_223, 65_563_775, 75_321_002])
        observed = event_features(books, times)
        for i, t in enumerate(times):
            session = cryptohft_session("2026-12-03", rows, window=(t - 60_000_000, t + 1))
            index = 60_000 // GRID_MS
            self.assertEqual(t, session.grid[index])
            self.assertTrue(np.isfinite(observed.cross[i]).all())
            np.testing.assert_allclose(observed.cross[i], session.features.cross[index], atol=1e-10)
            self.assertEqual(observed.quote[i], session.features.quote[index])

    def test_basis_requires_180_past_samples_excluding_current(self):
        t = FIRST + 60_000_000
        target = make_book([quote(k, k) for k in range(FIRST, t + 1, STEP)])
        for missing in (60, 61):
            leader = make_book([quote(k, k) for k in range(FIRST + missing * STEP, t, STEP)]
                               + [quote(t, t, 100.99, 101.01)])
            basis = event_basis(target, leader, np.array([t]))[0]
            if missing == 60:
                self.assertAlmostEqual(basis, 10_000 * np.log(1.01))
            else:
                self.assertTrue(np.isnan(basis))

    def test_only_price_changes_trigger_and_simultaneous_receipts_are_coalesced(self):
        book = make_book([quote(1, 2), quote(2, 3, bid_size=5), quote(3, 5, bid=99.98),
                          quote(4, 5), quote(5, 9, ask=100.02), quote(6, 10, bid=99.97)])
        np.testing.assert_array_equal(price_events(book, 2, 10), [9])

    def test_receipt_latency_shifts_actual_signal_and_confirmation_is_causal(self):
        t = FIRST + 60_000_000
        base = np.array([quote(i, i) for i in range(FIRST, t + 1, STEP)], dtype=QUOTE_DTYPE)
        rows = {k: base for k in MARKETS}
        for lag in (1, 128_999):
            leader = base.copy()
            leader[-1] = quote(t, t + lag, 100.99, 101.01)
            rows["TSLAUSDT"] = leader
            books = {k: Book.observed(v) for k, v in rows.items()}

            class Forecast:
                def predict(self, x):
                    return x[:, REPLAY_FEATURES.index("binance_ret_5s")]

            result = signals("2026-12-03", rows, books, Forecast(), EXEC, FIRST, t, t + STEP)
            np.testing.assert_array_equal(result.times, [t + lag])
            np.testing.assert_array_equal(result.direction, [1])
            confirmed = confirms(books["TSLAUSDT"], np.array([t, t + lag, t + lag]), np.array([1, 1, -1]))
            np.testing.assert_array_equal(confirmed, [False, True, False])

    def test_feed_health_needs_majority_and_ignores_present_update(self):
        t = FIRST + 5_000_000
        for n in (10, 11):
            book = make_book([quote(t - k * STEP - 1, t - k * STEP) for k in reversed(range(1, n + 1))]
                             + [quote(t, t)])
            self.assertEqual(healthy_feed(book, np.array([t]))[0], n > 10)

    def test_support_looks_back_one_distinct_receipt(self):
        book = make_book([quote(1, 1), quote(2, 3, bid_size=4), quote(3, 3, bid_size=6),
                          quote(4, 4, bid=100, ask=100.03), quote(5, 7, bid=99.98, ask=100)])
        result = support_holds(book, np.array([1, 3, 3, 4, 4, 6, 7]), np.array([1, 1, -1, 1, -1, -1, -1]))
        np.testing.assert_array_equal(result, [False, False, True, True, False, False, True])


class EventReplayTests(unittest.TestCase):
    def test_adaptive_checks_use_fill_as_anchor_and_never_see_late_reversal(self):
        tape = candidates([0, 5, 70_000])
        fill = FIRST + 500_000
        for delay, expected in ((0, 11), (1, 16)):
            leader = make_book([quote(fill, fill), quote(fill + 5_000_000, fill + 5_000_000),
                                quote(fill + 10_000_000, fill + 10_000_000 + delay, 99.49, 99.51),
                                quote(fill + 15_000_000, fill + 15_000_000, 99.49, 99.51)])
            sim = paper(tape, leader=leader)
            for adaptive, seconds in ((True, expected), (False, 31)):
                result = run_interleaved([sim.policy(tape, adaptive=adaptive)])
                self.assertEqual(result.attempts, 1)
                self.assertEqual(result.trades[0].entry_time, fill)
                self.assertEqual(result.trades[0].exit_time, FIRST + seconds * 1_000_000)

    def test_sparse_retries_at_both_delays_and_costs_use_actual_turnover(self):
        for delay in (500_000, 750_000):
            tape = candidates([0, 3_222, 7_777_777])
            due = FIRST + 30_000_000 + 2 * delay
            # Put the competing print just after the snapshot, before arrival.
            states_shift = 10
            tape = replace(tape, times=tape.times + states_shift)
            prints = [AggressiveTrade(due + 1, due + 10, -1, 249.99, 500)]
            sim = paper(tape, prints=prints, execution=replace(EXEC, delay_ms=delay // 1_000))
            result = run_interleaved([sim.policy(tape)])
            self.assertEqual(result.delayed_exits, 1)
            t = result.trades[0]
            self.assertEqual(t.exit_time, due + states_shift + 2 * delay)
            self.assertAlmostEqual(t.net_usd, t.gross_usd - (2 * t.entry_usd + t.gross_usd) * .00014)

    def test_unknown_exit_cannot_turn_into_a_later_profitable_retry(self):
        tape = candidates([0, 1_000_000])
        sim = paper(tape)
        sim.valid[sim.exit_send_index(sim.entries[0], 1)] = False
        result = run_interleaved([sim.policy(tape)])
        self.assertEqual(result.unresolved_positions, 1)
        self.assertEqual(result.attempts, 1)
        self.assertFalse(result.trades)

    def test_clock_guards_block_funding_and_last_possible_retry_at_deadline(self):
        tape = candidates([0, 1])
        sim = paper(tape, flat_by=FIRST + 41_000_001)
        np.testing.assert_array_equal(sim.selection, [True, False])
        boundary = 3 * US_PER_HOUR - 41_000_000
        tape = replace(tape, times=np.array([boundary - 1, boundary]))
        sim = paper(tape, first=boundary - 1)
        np.testing.assert_array_equal(sim.selection, [True, False])
        empty = candidates([])
        self.assertEqual(run_interleaved([paper(empty).policy(empty)]).attempts, 0)

    def test_premarket_and_half_day_cutoffs(self):
        _, _, stop, deadline = bounds(HALF_DAY, "regular")
        self.assertEqual(stop, timestamp(HALF_DAY, 12, 55))
        self.assertEqual(deadline, timestamp(HALF_DAY, 13, 0))
        self.assertEqual(bounds(HALF_DAY, "premarket")[3], bounds(HALF_DAY, "open")[0])

    def test_reject_modified_model_and_duplicates_before_loading(self):
        raw = Path("results/tsla-execution-500ms.json").read_bytes()
        for model, days in ((raw, [HALF_DAY, HALF_DAY]), (raw + b" ", [HALF_DAY])):
            with self.assertRaises(ValueError):
                study(None, model, "cryptohft", days)

    def test_v2_stands_down_on_late_feed_without_altering_v1(self):
        day = "2026-12-03"
        start = timestamp(day, 9, 30)
        grid = np.arange(start - 60_000_000, start + 310_000_000, STEP)
        states = [depth(int(t - START), [(250, 500)], [(250.01, 500)]) for t in grid]
        quotes = np.array([top_quote(state) for state in states], dtype=QUOTE_DTYPE)
        rows = {k: quotes for k in MARKETS}
        leader = quotes.copy()
        leader["receive"] += 150_000
        rows["TSLAUSDT"] = leader

        class Forecast:
            def predict(self, x):
                return np.full(len(x), 10.)

        results, _ = run_policies(day, rows, states, [], Forecast(), EXEC, "open", delayed=True)
        self.assertGreater(results["v1"].attempts, 0)
        self.assertEqual(results["v2"].attempts, 0)
        self.assertEqual(leader["receive"][0] - grid[0], 150_000)

    def test_bybit_is_an_optional_veto_on_normal_slow_and_delayed_orders(self):
        day = "2026-12-03"
        start = timestamp(day, 9, 30)
        grid = np.arange(start - 60_000_000, start + 310_000_000, 100_000)
        states = [depth(int(t - START), [(250, 500)], [(250.01, 500)]) for t in grid]
        quotes = np.array([top_quote(state) for state in states], dtype=QUOTE_DTYPE)
        rows = {k: quotes for k in MARKETS}

        class Forecast:
            def predict(self, x):
                return np.full(len(x), 10.)

        for delayed in (False, True):
            results, _ = run_policies(day, rows, states, [], Forecast(), EXEC, "open",
                                      delayed=delayed, bybit=Book.observed(quotes))
            self.assertGreater(results["v2"].attempts, 0)
            self.assertEqual(results["v2_bybit"].attempts, 0)
            if not delayed:
                self.assertGreater(results["v2_slower"].attempts, 0)
                self.assertEqual(results["v2_bybit_slower"].attempts, 0)



if __name__ == "__main__":
    unittest.main()
