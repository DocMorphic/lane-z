"""Paired order-value labels on an artificial tape with known queue and cash flows."""

import unittest
from copy import deepcopy

from lane_z.tsla_depth_data import DepthState
from lane_z.tsla_v13_order import TimedBook
from lane_z.tsla_v16_match import Quote
from lane_z.tsla_v18_branches import differences, outcomes
from test_tsla_v11_replay import T, U, state, tape
from test_tsla_v16_replay import replay, trade


ACTIONS = {"normal", "wide_bid", "wide_ask", "pull_bid", "pull_ask"}


def market(prints=()):
    source, local = tape()
    return TimedBook(source.states, prints, source.blocks, outbound_ms=500), local


def cash(side, lots, price, *, maker=True):
    """Signed sale or purchase less fee and slippage on this leg."""
    return (-side - (.00008 if maker else .00014)) * lots / 1000 * price


class BranchTests(unittest.TestCase):
    def replay(self, prints=(), *, inventory=0, live=None, seconds=100):
        values, failures = outcomes(*market(prints), T, T + seconds*U, inventory, live or {})
        self.assertFalse(failures)
        self.assertEqual(set(values), ACTIONS)
        return values

    def test_differences_pair_against_the_same_side_and_cancel_common_cash(self):
        values = dict(normal=50, wide_bid=47, pull_bid=49, wide_ask=52, pull_ask=53)
        self.assertEqual(differences(values), [[1, -2], [-3, -1]])
        self.assertEqual(differences({k: v - 50 for k, v in values.items()}), differences(values))

    def test_sample_snapshot_precedes_reports_and_cannot_change_baseline(self):
        seen, samples = {}, []

        def observe(t, bid, ask, inventory, live):
            seen[t] = inventory, live.copy()
            live.clear()  # Policy gets a copy without execution-only queue state.
            return ()

        prints = [trade(750, -1, 20)]
        trial = replay(prints, samples=samples, choose=observe)
        self.assertEqual(trial["counts"].pop("eligible_checks"), len(samples))
        self.assertEqual(trial, replay(prints))
        self.assertEqual(seen[T + U][0], 0)
        self.assertEqual(seen[T + U][1][1], (249.86, 50, T + 500_000))
        self.assertEqual(seen[T + 2*U][0], 20)
        t, _, _, inventory, live = samples[1]
        self.assertEqual((t, inventory, live[1].remaining), (T + U, 0, 50))
        # The +750 ms fill is still unreported at +1s but must affect every branch.
        values, failures = outcomes(*market(prints), t, T + 80*U, inventory, live)
        self.assertFalse(failures)
        for value in values.values():
            self.assertAlmostEqual(value, cash(1, 20, 249.86) + cash(-1, 20, 249.98, maker=False))

    def test_existing_inventory_is_closed_even_without_new_fills(self):
        for inventory, px in ((40, 249.98), (-40, 250), (0, 0)):
            values = self.replay(inventory=inventory)
            expected = cash(-1 if inventory > 0 else 1, abs(inventory), px, maker=False)
            for value in values.values():
                self.assertAlmostEqual(value, expected)

    def test_first_action_changes_only_selected_quote_and_charges_both_legs(self):
        for side, name, print_px, quote_px, exit_px in ((1, "bid", 249.80, 249.86, 249.98),
                                                        (-1, "ask", 250.20, 250.12, 250)):
            values = self.replay([trade(750, -side, 35, print_px)])
            net = cash(side, 35, quote_px) + cash(-side, 35, exit_px, maker=False)
            for action, value in values.items():
                self.assertAlmostEqual(value, 0 if action.endswith(name) else net)

    def test_wide_and_pull_have_different_fills_then_resume_normal_pricing(self):
        values = self.replay([trade(750, -1, 50)])
        exit_cash = cash(-1, 50, 249.98, maker=False)
        self.assertAlmostEqual(values["normal"], cash(1, 50, 249.86) + exit_cash)
        self.assertAlmostEqual(values["wide_bid"], cash(1, 50, 249.73) + exit_cash)
        self.assertEqual(values["pull_bid"], 0)
        later = self.replay([trade(1750, -1, 50, 249.80)])
        for net in later.values():
            self.assertAlmostEqual(net, values["normal"])

    def test_preserving_a_maker_exit_changes_taker_turnover(self):
        values = self.replay([trade(750, 1, 50, 250.15)], inventory=50)
        self.assertAlmostEqual(values["normal"], cash(-1, 50, 250.09))
        for action in ("pull_ask", "wide_ask"):
            self.assertAlmostEqual(values[action], cash(-1, 50, 249.98, maker=False))

    def test_late_reports_queue_priority_and_remaining_size_are_independent(self):
        live = {1: Quote(1, 249.86, 9, 7, T - U)}
        before = deepcopy(live)
        # The first print has already been processed at the acknowledgment cutoff.
        # Ten more lots remove seven ahead, then four trade in transit. Two
        # remaining lots fill only if the original bid stayed in the queue.
        prints = [trade(ms, -1, lots, 249.86) for ms, lots in
                  ((-500, 60), (-250, 10), (250, 4), (750, 50))]
        book, local = market(prints)
        for _ in range(2):
            values, failures = outcomes(book, local, T, T + 100*U, 0, live)
            self.assertFalse(failures)
            self.assertEqual(live, before)
            for action, value in values.items():
                lots = 7 if action.endswith("bid") else 9
                self.assertAlmostEqual(value, cash(1, lots, 249.86) + cash(-1, lots, 249.98, maker=False))

    def test_cancellation_latency_and_earlier_reserve(self):
        prints = [trade(5250, -1, 20), trade(5500, -1, 30), trade(5750, -1, 50)]
        expected = cash(1, 20, 249.86) + cash(-1, 20, 249.98, maker=False)
        for value in self.replay(prints).values():
            self.assertAlmostEqual(value, expected)
        self.assertEqual(set(self.replay(prints, seconds=61).values()), {0})

    def test_unseen_arrival_stays_unknown_and_cannot_poison_other_paths(self):
        book, local = market()
        live = {1: Quote(1, 249.86, 50, 0, T - U), -1: Quote(-1, 250.12, 50, 0, T - U)}
        # The unmodified portfolio sends no orders at T, unlike every alternative.
        book.blocks = book.blocks[(book.blocks < T + 500_000) | (book.blocks > T + U)]
        values, failures = outcomes(book, local, T, T + 100*U, 0, live)
        self.assertEqual(values["normal"], 0)
        self.assertEqual(set(failures), ACTIONS - {"normal"})
        for key in failures:
            self.assertIsNone(values[key])
        self.assertIsNone(book.failed)

    def test_unresolved_close_is_not_a_zero_fill(self):
        book, local = market([trade(750, -1, 20, 249.80)])
        book.states[26] = DepthState(T + 6_500_000, T + 6_500_000, (), ())
        values, failures = outcomes(book, local, T, T + 100*U, 0, {})
        self.assertEqual(set(failures), {"normal", "wide_ask", "pull_ask"})
        for key, value in values.items():
            if key in failures:
                self.assertIsNone(value)
            else:
                self.assertEqual(value, 0)

    def test_partial_aggressive_close_accounts_for_both_executions(self):
        book, local = market()
        book.states[26] = state(T + 6_500_000, bid=249.97, lots=10)
        values, failures = outcomes(book, local, T, T + 100*U, 40, {})
        self.assertFalse(failures)
        expected = cash(-1, 10, 249.97, maker=False) + cash(-1, 30, 249.98, maker=False)
        for value in values.values():
            self.assertAlmostEqual(value, expected)
