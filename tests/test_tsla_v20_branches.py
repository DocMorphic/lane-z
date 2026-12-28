"""Synthetic V20 training checks with side-specific withdrawals and delayed reports."""

import unittest
from copy import deepcopy

from lane_z.tsla_v16_match import Quote
from lane_z.tsla_v16_replay import QuotePlan
from lane_z.tsla_v20_train import outcomes
from test_tsla_v11_replay import T, U
from test_tsla_v16_replay import trade
from test_tsla_v18_branches import cash, market


def withdraw(*_):
    return QuotePlan(pull=(1, -1))


class TeacherBranchTests(unittest.TestCase):
    def labels(self, prints, teacher=withdraw, *, inventory=0, live=None, seconds=100):
        labels, failures = outcomes(*market(prints), T, T + seconds*U, inventory, live or {}, teacher)
        self.assertFalse(failures)
        return labels

    def test_change_only_one_side_then_resume_withdrawals(self):
        seen = []

        def teacher(t, bid, ask, inventory, known):
            if t == T + U:
                seen.append((known.get(1, (None,))[0], known.get(-1, (None,))[0]))
            return QuotePlan(widen=(1,), pull=(-1,)) if t == T else withdraw()

        # All first-check quotes have been canceled by +1.5 s. A fallback to normal
        # on the following checks would buy at +1.75 s.
        self.assertEqual(self.labels([trade(1750, -1, 50)], teacher), [[0, 0], [0, 0]])
        self.assertCountEqual(seen, [(249.73, None), (249.86, None), (None, None),
                                     (249.73, 250.12), (249.73, 250.25)])

    def test_opposite_teacher_order_changes_the_cash_reference(self):
        def teacher(t, *_):
            return QuotePlan(pull=(1,), widen=(-1,)) if t == T else withdraw()

        # A normal bid offsets the teacher's wide ask. Pulling that bid instead
        # requires buying back the same short at the aggressive exit price.
        bid, ask = self.labels([trade(750, -1, 50, 249.80), trade(750, 1, 50)], teacher)
        cover = cash(1, 50, 250, maker=False)
        self.assertAlmostEqual(bid[0], cash(1, 50, 249.86) - cover)
        self.assertAlmostEqual(bid[1], 0)
        self.assertAlmostEqual(ask[0], cash(-1, 50, 250.12) + cover)
        self.assertAlmostEqual(ask[1], cash(-1, 50, 250.25) + cover)

    def test_followup_orders_use_each_branch_own_confirmed_inventory(self):
        positions = []

        def teacher(t, bid, ask, inventory, known):
            positions.append((t, inventory))
            return QuotePlan(pull=(1,)) if inventory > 0 else withdraw()

        labels = self.labels([trade(750, -1, 50, 249.80), trade(2750, 1, 50, 250.15)], teacher)
        self.assertNotIn((T + U, 50), positions)
        self.assertIn((T + 2*U, 50), positions)
        self.assertIn((T + 2*U, 0), positions)
        self.assertAlmostEqual(labels[0][0], cash(1, 50, 249.86) + cash(-1, 50, 250.09))
        self.assertEqual((labels[0][1], labels[1]), (0, [0, 0]))

    def test_prior_queue_unreported_and_in_flight_fills_are_preserved(self):
        live = {1: Quote(1, 249.86, 9, 7, T - U)}
        original = deepcopy(live)
        first = []

        def teacher(t, bid, ask, inventory, known):
            if t == T:
                first.append((inventory, dict(known)))
            return withdraw()

        # Seven lots are ahead. Three lots fill before the decision but after
        # the report cutoff, four more before cancellation arrives. Only a
        # retained bid gets the last two lots at +750 ms.
        prints = [trade(ms, -1, lots, 249.86) for ms, lots in
                  ((-500, 60), (-250, 10), (250, 4), (750, 50))]
        bid, ask = self.labels(prints, teacher, live=live)
        self.assertTrue(first)
        self.assertTrue(all(row == (0, {1: (249.86, 9, T-U)}) for row in first))
        self.assertEqual(live, original)
        self.assertAlmostEqual(bid[0], cash(1, 2, 249.86) + cash(-1, 2, 249.98, maker=False))
        self.assertAlmostEqual(bid[1], 0)
        self.assertEqual(ask, [0, 0])

    def test_common_inventory_value_cancels_but_maker_exit_changes_net(self):
        bid, ask = self.labels([trade(750, 1, 50, 250.15)], inventory=50)
        self.assertEqual(bid, [0, 0])
        self.assertAlmostEqual(ask[0], cash(-1, 50, 250.09) - cash(-1, 50, 249.98, maker=False))
        self.assertEqual(ask[1], 0)

    def test_close_request_keeps_cancel_latency_and_respects_boundary(self):
        def teacher(t, bid, ask, inventory, known):
            if 1 in known and known[1][0] == 249.86:
                return QuotePlan(pull=(-1,))
            return withdraw()

        prints = [trade(5250, -1, 20), trade(5500, -1, 30)]
        bid, ask = self.labels(prints, teacher)
        self.assertAlmostEqual(bid[0], cash(1, 20, 249.86) + cash(-1, 20, 249.98, maker=False))
        self.assertEqual((bid[1], ask), (0, [0, 0]))
        self.assertEqual(self.labels(prints, teacher, seconds=61), [[0, 0], [0, 0]])

    def test_incomplete_block_evidence_excludes_the_whole_comparison(self):
        book, local = market()
        # With both sides withdrawn, the unchanged teacher needs no arrival.
        book.blocks = book.blocks[(book.blocks < T + 500_000) | (book.blocks > T + U)]
        labels, failures = outcomes(book, local, T, T + 100*U, 0, {}, withdraw)
        self.assertIsNone(labels)
        self.assertEqual(len(failures), 4)
        self.assertEqual(set(failures.values()), {"unknown_order"})
        self.assertIsNone(book.failed)
