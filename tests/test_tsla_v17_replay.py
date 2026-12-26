"""One-sided warnings on a synthetic TSLA tape with delayed order and fill clocks."""

import unittest

from test_tsla_v11_replay import T, U, local
from test_tsla_v16_replay import orders, replay, trade


class WarningReplayTests(unittest.TestCase):
    def test_silence_replays_v16_exactly(self):
        prints = [trade(750, -1, 25), trade(3000, 1, 50)]
        baseline = replay(prints)
        for signals in ({}, {T: 0, T + U: 0}, {T + 21*U: -1}):
            trial = replay(prints, widen=signals)
            self.assertEqual(trial["counts"].pop("eligible_checks"), 20)
            self.assertEqual(trial, baseline)

    def test_warning_changes_only_one_quote_until_next_clear_decision(self):
        for side, normal, wider, opposite in ((1, 249.86, 249.73, 250.12), (-1, 250.12, 250.25, 249.86)):
            r = replay(widen={T + U: side, T + 2*U: side, T + 3*U: 0})
            self.assertIsNone(r["failure"])
            self.assertEqual(r["counts"]["widen_bid" if side == 1 else "widen_ask"], 2)
            active = orders(r, side)
            self.assertEqual([o["price"] for o in active], [normal, wider, normal])
            self.assertEqual([o["placed"] - T for o in active], [500_000, 1_500_000, 3_500_000])
            other, = orders(r, -side)
            self.assertEqual((other["price"], r["both_us"]), (opposite, 20*U))

    def test_existing_order_can_fill_in_transit_but_new_price_is_frozen(self):
        # The old bid fills before the cancel reaches the venue. A second sale at
        # the same price falls short of the widened bid once it has arrived.
        prints = [trade(1250, -1, 50, 249.80), trade(1750, -1, 50, 249.80)]
        r = replay(prints, widen={T + U: 1})
        original, warned, reset = orders(r, 1)
        self.assertEqual((original["filled"], original["end"]), (50, T + 1_250_000))
        self.assertEqual((warned["price"], warned["filled"]), (249.73, 0))
        self.assertEqual((reset["price"], reset["placed"]), (249.84, T + 2_500_000))
        self.assertEqual(r["counts"]["late_fill_lots"], 50)
        self.assertEqual(r["ask_us"], 250_000)
        self.assertEqual([(f["maker"], f["side"], f["lots"]) for f in r["fills"]],
                         [(True, 1, 50), (False, -1, 50)])

    def test_busy_or_stale_decisions_do_not_queue_a_warning(self):
        # At one second the original pair is awaiting acknowledgment.
        self.assertEqual(replay(delay=1000, widen={T + U: -1}), replay(delay=1000, widen={}))
        feed = local((T, T, 249.98, 250), (T + 4*U, T + 4*U, 249.98, 250))
        self.assertEqual(replay(feed=feed, widen={T + 3*U: 1}), replay(feed=feed, widen={}))

    def test_widening_still_respects_two_basis_point_replacement_tolerance(self):
        # The market rises ten cents. A warned bid is now only three cents
        # from its original price, so it should keep its queue position.
        feed = local((T, T, 249.98, 250), (T + U, T + U, 250.08, 250.10))
        r = replay(feed=feed, widen={T + U: 1, T + 2*U: 1, T + 3*U: 1})
        bid, = orders(r, 1)
        self.assertEqual((bid["price"], bid["end"]), (249.86, T + 4_500_000))
        self.assertEqual([o["price"] for o in orders(r, -1)], [250.12, 250.22])

    def test_warning_cannot_override_inventory_or_session_stop(self):
        prints = [trade(ms, -1, 50) for ms in (750, 2750, 4750, 6750)]
        result = replay(prints, widen={T + 8*U: -1, T + 20*U: 1})
        self.assertEqual(result, replay(prints, widen={}))
        self.assertEqual(result["counts"]["inventory_exits"], 1)

    def test_widening_uses_received_midpoint_before_in_flight_move(self):
        feed = local((T, T, 249.98, 250), (T + U, T + U + 1, 250.08, 250.10))
        r = replay(feed=feed, widen={T + U: 1, T + 2*U: 1})
        self.assertEqual([o["price"] for o in orders(r, 1)], [249.86, 249.73, 249.83, 249.96])

    def test_unsupported_side_and_too_small_widened_quote(self):
        for side in (-2, 2):
            with self.assertRaises(ValueError):
                replay(widen={T: side})
        with self.assertRaises(ValueError):
            replay(feed=local((T, T, 200.15, 200.17)), widen={T: 1})

    def test_inventory_diagnostic_waits_for_confirmed_position(self):
        for side in (-1, 1):
            # A trade at 750 ms is unknown at 1s, so both versions widen.
            tape = [trade(750, -side, 20)]
            first = {T + U: -side}
            self.assertEqual(replay(tape, widen=first, keep_exit=True), replay(tape, widen=first))
            later = {T + 2*U: -side}
            baseline = replay(tape, widen=later)
            audited = replay(tape, widen=later, audit_warnings=True)
            self.assertEqual(audited["counts"].pop("reducing_warnings"), 1)
            self.assertEqual(audited, baseline)
            protected = replay(tape, widen=later, keep_exit=True)
            self.assertEqual(protected, replay(tape, widen={}))
            self.assertNotEqual(protected["orders"], baseline["orders"])
            risk = {T + 2*U: side}
            self.assertEqual(replay(tape, widen=risk, keep_exit=True), replay(tape, widen=risk))
