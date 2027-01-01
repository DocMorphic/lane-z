"""Synthetic immediate-exit branches from confirmed V16 paper inventory."""

import unittest
from copy import copy, deepcopy

from lane_z.tsla_v13_order import TimedBook
from lane_z.tsla_v16_match import Quote
from lane_z.tsla_v16_replay import QuotePlan, run
from lane_z.tsla_v24_branch import flatten
from test_tsla_v11_replay import T, U, local, state, tape
from test_tsla_v16_replay import trade


AT, STOP = T+2*U, T+80*U


def snapshot(prints=()):
    source, feed = tape(seconds=80)
    return TimedBook(source.states, prints, source.blocks, outbound_ms=500), feed


def resting(side, ahead=0):
    return Quote(side, 249.98 if side == 1 else 250., 50, ahead, T+500_000)


class FlattenTests(unittest.TestCase):
    def test_flat_and_idle_needs_no_block_and_unquoted_inventory_exits_immediately(self):
        book, feed = snapshot()
        for inventory in (50, -50):
            close, = flatten(book, feed, AT, STOP, inventory, {})
            self.assertEqual((close["time"], close["maker"], close["lots"]), (AT+500_000, False, 50))
            self.assertEqual(close["side"], -1 if inventory > 0 else 1)
            self.assertAlmostEqual(close["usd"], .05 * (249.98 if inventory > 0 else 250.))
        book.blocks = book.blocks[:1]
        self.assertEqual(flatten(book, feed, AT, STOP, 0, {}), [])
        self.assertIsNone(flatten(book, feed, AT, STOP, 0, {1: resting(1)}))

    def test_unreported_fill_and_late_fill_before_cancel_ack_match_feed_exit(self):
        # Ignore the already reported 1.5s trade and trades at or after the 2.5s cancel block.
        prints = [trade(1500, -1, 100), trade(1750, -1, 20, 249.98), trade(2250, 1, 20, 250.),
                  trade(2500, 1, 50), trade(2750, -1, 50)]
        book, _ = snapshot(prints)
        feed = local((AT, AT, 249.85, 250.10), (AT+U, AT+U, 249.98, 250.))
        live = {1: resting(1, ahead=10), -1: resting(-1)}
        original = deepcopy(live)
        expected = run(copy(book), feed, AT, STOP, branch=(50, live, 0),
                       choose=lambda *args: QuotePlan(pull=(1, -1)))
        self.assertIsNone(expected["failure"])
        self.assertEqual(expected["counts"]["feed_exits"], 1)
        fills = flatten(book, feed, AT, STOP, 50, live)
        self.assertEqual(fills, expected["fills"])
        self.assertEqual([(f["time"], f["side"], f["lots"], f["maker"]) for f in fills],
                         [(AT-250_000, 1, 10, True), (AT+250_000, -1, 20, True),
                          (AT+1_500_000, -1, 40, False)])
        self.assertEqual(live, original)
        self.assertEqual(flatten(book, feed, AT, STOP, 50, live), fills)

    def test_no_taker_order_if_maker_fill_flattens_during_cancel(self):
        book, feed = snapshot([trade(2250, 1, 50)])
        book.blocks = book.blocks[book.blocks <= AT+500_000]
        fill, = flatten(book, feed, AT, STOP, 50, {-1: resting(-1)})
        self.assertEqual((fill["maker"], fill["side"], fill["lots"]), (True, -1, 50))

    def test_cancel_and_close_each_wait_for_an_observed_block(self):
        book, feed = snapshot()
        book.blocks = book.blocks[(book.blocks != AT+500_000) & (book.blocks != AT+1_750_000)]
        live = {-1: resting(-1)}
        # Cancel at +750ms, acknowledgment at +1250ms, close at the first block after +1750ms.
        close, = flatten(book, feed, AT, STOP, 50, live)
        self.assertEqual(close["time"], AT+2*U)
        self.assertIsNone(flatten(book, feed, AT, AT+750_000, 0, live))

    def test_late_fill_can_create_or_reverse_inventory_before_close(self):
        for side in (-1, 1):
            book, feed = snapshot([trade(2250, -side, 30)])
            for initial in (0, -10*side):
                maker, close = flatten(book, feed, AT, STOP, initial, {side: resting(side)})
                self.assertEqual((maker["side"], maker["lots"], maker["maker"]), (side, 30, True))
                self.assertEqual((close["side"], close["lots"], close["maker"]),
                                 (-side, 30-abs(initial), False))
                self.assertEqual(close["time"], AT+1_500_000)

    def test_unknown_cancel_or_exit_discards_partial_results_and_preserves_input_book(self):
        for send in (AT, AT+U):
            book, feed = snapshot([trade(2250, 1, 20)])
            book.blocks = book.blocks[(book.blocks < send+500_000) | (book.blocks > send+U)]
            book.failed, book.missing_refresh = (T, 0), True
            live = {-1: resting(-1)}
            self.assertIsNone(flatten(book, feed, AT, STOP, 50, live))
            self.assertEqual((book.failed, book.missing_refresh), ((T, 0), True))
            self.assertEqual(live[-1], resting(-1))

    def test_retry_uses_fresh_depth_and_must_finish_strictly_before_stop(self):
        book, feed = snapshot()
        book.states[10] = state(AT+500_000, bid=249.97, lots=20)
        final = AT+1_500_000
        self.assertIsNone(flatten(book, feed, AT, final, 50, {}))
        close, = flatten(book, feed, AT, final+1, 50, {})
        self.assertEqual((close["time"], close["lots"], close["maker"]), (final, 50, False))
        self.assertAlmostEqual(close["usd"], .02 * 249.97 + .03 * 249.98)


if __name__ == "__main__":
    unittest.main()
