"""TSLA maker timing, queue, evidence and cancellation boundary tests."""

import unittest

import numpy as np

from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_v10_order import MakerBook


START = 5_000_000


def state(offset, *, bid=250, ask=250.03, lots=100):
    time = START + offset
    return DepthState(time, time + 20, ((bid, lots),), ((ask, lots),))


def trade(offset, lots, *, price=250, side=-1):
    time = START + offset
    return AggressiveTrade(time, time + 20, side, price, lots)


def book(prints=(), *, states=None, blocks=None, delay=250, **kwargs):
    if states is None:
        states = [state(0), state(5_000_000)]
    if blocks is None:
        blocks = START + np.arange(0, 5_000_001, 250_000)
    return MakerBook(states, prints, blocks, outbound_ms=delay, **kwargs)


class MakerBookTests(unittest.TestCase):
    def test_arrival_brackets_exact_match_and_wait_boundary(self):
        for delay in (250, 500):
            nominal = START + delay * 1000
            sim = book(delay=delay, blocks=[nominal, nominal + 500_001])
            self.assertEqual(sim.arrival(START), nominal)
            self.assertIsNone(sim.arrival(START - 1))
            self.assertEqual(sim.arrival(START + 1), nominal + 500_001)
            self.assertIsNone(sim.arrival(START + 500_002))
            extra = book(delay=delay, blocks=sim.blocks, skip_blocks=1)
            self.assertIsNone(extra.arrival(START))

    def test_cancel_clock_includes_ack_rest_travel_and_block_wait(self):
        # Entry effective at +450 ms, cancel request sent at +1,050,
        # cancel effective at +1,500 after skipping the +1,300 block.
        blocks = START + np.array([0, 250, 450, 1300, 1500]) * 1000
        prints = [trade(450_000, 10), trade(1_499_999, 3), trade(1_500_000, 5), trade(1_500_001, 1)]
        for ties, amount in ((False, 3), (True, 8)):
            sim = book(prints, blocks=blocks, skip_blocks=1, include_cancel=ties)
            order = sim.post(START, 1, 250.01, 20, rest_ms=100)
            self.assertEqual(order.status, "partial")
            self.assertEqual(order.queue_ahead, 0)
            self.assertEqual(order.filled, amount)
            self.assertEqual(order.first_fill, START + 1_499_999)
            self.assertEqual(order.arrival, START + 450_000)
            self.assertEqual(order.cancel_at, START + 1_500_000)

    def test_rejection_uses_book_on_arrival_and_needs_no_cancel(self):
        for side, limit in ((1, 250.02), (-1, 250.01)):
            states = [state(0), state(250_000, bid=250.01, ask=250.02)]
            sim = book(states=states, blocks=[START, START + 250_000])
            order = sim.post(START, side, limit, 10, rest_ms=500)
            self.assertEqual(order.status, "post_only_reject")
            self.assertEqual(order.cancel_at, order.arrival)

    def test_missing_arrival_or_cancel_never_scores_even_an_early_full_fill(self):
        fill = [trade(300_000, 300)]
        cases = [
            book(fill, blocks=[START, START + 750_001]),
            book(fill, blocks=[START, START + 250_000, START + 1_500_001]),
            book(fill, states=[state(0), state(999_999)]),
            book(fill, states=[state(0)]),
            book(fill, states=[]),
        ]
        for sim in cases:
            order = sim.post(START, 1, 250, 10, rest_ms=0)
            self.assertEqual(order.status, "unknown_book")
            self.assertEqual(order.filled, 0)

    def test_age_limit_and_unknown_touch_are_enforced(self):
        for initial, status in (
            (state(-1_750_000), "expired"), (state(-1_750_001), "unknown_book"),
            (state(0, ask=250), "unknown_book"), (DepthState(START, START, (), ()), "unknown_book"),
        ):
            sim = book(states=[initial, state(1_000_000)])
            self.assertEqual(sim.post(START, 1, 250, 5, rest_ms=0).status, status)

    def test_shrink_no_free_queue_credit_and_exact_price_before_through(self):
        states = [state(0), state(505_000, lots=1), state(3_000_000)]
        prints = [trade(510_000, 1_000, side=1), trade(520_000, 3, price=249.99),
                  trade(520_000, 110), trade(530_000, 15)]
        for strict, filled in ((False, 20), (True, 3)):
            sim = book(prints, states=states, delay=500, through_only=strict)
            order = sim.post(START, 1, 250, 20, rest_ms=0)
            self.assertEqual(order.queue_ahead, 100)
            self.assertEqual(order.through_lots, 3)
            self.assertEqual(order.filled, filled)
            self.assertEqual(order.status, "partial" if strict else "filled")
            self.assertEqual(order.last_fill, START + (520_000 if strict else 530_000))
            self.assertEqual(order.cancel_at, START + 1_500_000)

    def test_prices_beyond_observed_depth_need_trade_through(self):
        for side, price in ((1, 249.99), (-1, 250.04)):
            prints = [trade(300_000, 500, price=price, side=-side),
                      trade(400_000, 7, price=price - side * .01, side=-side)]
            order = book(prints).post(START, side, price, 40, rest_ms=0)
            self.assertIsNone(order.queue_ahead)
            self.assertEqual(order.filled, 7)
            self.assertEqual(order.at_price_lots, 0)
            self.assertEqual(order.through_lots, 7)

    def test_input_validation(self):
        for options in ({"delay": 100}, {"skip_blocks": 2}, {"through_only": 1}, {"include_cancel": 0},
                        {"blocks": []}, {"blocks": [3, 3]}, {"blocks": [1.5]}, {"blocks": [0, 1]}):
            with self.assertRaises(ValueError):
                book(**options)
        sim = book()
        for side, limit, lots, rest in ((0, 250, 10, 0), (1, 250.001, 10, 0), (1, 250, 0, 0),
                                         (1, 250, 1, -1), (1, 250, 1.5, 0)):
            with self.assertRaises(ValueError):
                sim.post(START, side, limit, lots, rest_ms=rest)


if __name__ == "__main__":
    unittest.main()
