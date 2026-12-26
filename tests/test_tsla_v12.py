"""V12 pairing, clock and position checks on synthetic tapes."""

import unittest
from dataclasses import replace

from lane_z.tsla_v11_replay import replay
from lane_z.tsla_v12 import cash, evaluate
from lane_z.tsla_v12_feeds import execution_states
from lane_z.tsla_v12_overlap import audit_entries
from test_tsla_v11_replay import T, U, state, tape


class ComparisonTests(unittest.TestCase):
    def test_repeated_delivery_is_one_exchange_state(self):
        first = state(T)
        repeated = replace(first, receipt=T + 100_000)
        last = state(T + 500_000)
        self.assertEqual(execution_states([first, repeated, last]), [first, last])
        with self.assertRaises(ValueError):
            execution_states([first, replace(repeated, bids=first.bids + ((249, 4),))])

    def test_exact_v11_terms_and_newer_quotes(self):
        log = []
        book, local = tape()
        result = replay(book, local, [(T, 1)], hold_s=30, flat_by=None, entry_log=log)
        for actual, expected in ((state(T+250_000, ask=251), "miss"),
                                 (state(T+250_000, lots=50), "partial"),
                                 (state(T+250_000), "full")):
            other, _ = tape(states=[state(T), actual, state(T + U)])
            paired = audit_entries(log, other, result["trades"])
            self.assertEqual(paired["outcomes"], {"full_to_" + expected: 1})
            self.assertEqual(paired["fills_and_changes"][0]["requested_lots"], 400)
        with self.assertRaises(ValueError):
            audit_entries(log, tape(delay=500)[0], result["trades"])
        with self.assertRaises(ValueError):
            audit_entries(log, book, [])

    def test_finer_match_can_also_improve_or_be_unknown(self):
        log = []
        book, local = tape(states=[state(T), state(T + 250_000, ask=251), state(T + 100*U)])
        result = replay(book, local, [(T, 1)], hold_s=30, flat_by=None, entry_log=log)
        self.assertEqual(len(result["trades"]), 0)
        self.assertEqual(audit_entries(log, tape()[0], [])["outcomes"], {"miss_to_full": 1})
        late, _ = tape(states=[state(T + U)])
        self.assertEqual(audit_entries(log, late, [])["outcomes"], {"miss_to_unknown": 1})

    def test_orders_use_only_their_own_inventory(self):
        book, local = tape()
        phases = {i: (local, local, [(T, 1), (T + 2 * U, -1)]) for i in (None, 0)}
        runs, trace, failures = evaluate(book.states, [], book.blocks, phases, T + 100 * U)
        self.assertFalse(failures)
        self.assertEqual(len(runs), 4)
        self.assertEqual(len(trace), 2)
        for name, run in runs.items():
            delay = int(name.split("_")[1]) * 1000
            self.assertEqual(run["counts"]["busy"], 1)
            self.assertEqual(run["trades"][0]["first_fill"], T + delay + 250_000 * name.startswith("extra"))
        runs, trace, failures = evaluate(book.states, [], [T, T + 2*U, T + 3*U], phases, T + 100 * U)
        self.assertEqual(len(failures), 6)
        for key in trace:
            self.assertNotIn("net_usd", trace[key][0])
        self.assertAlmostEqual(cash(1), 200 * (1.04 ** (1 / 365) - 1))
