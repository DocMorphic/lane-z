"""Offline TSLA post-only orders and cancels on the observed Hyperliquid block clock."""

from bisect import bisect_left

import numpy as np

from .data import US_PER_MS
from .tsla_events import MAX_AGE
from .tsla_passive import RestingOrder, _match
from .tsla_touch import _check_price
from .tsla_v5 import WAIT_MS


ACK_MS = 500


def _integer(value):
    return isinstance(value, (int, np.integer)) and not isinstance(value, bool)


class MakerBook:
    """Match one passive order at a time against validated, venue-sorted archive tapes.

    All timestamps are UTC microseconds. The caller must wait for acknowledgment
    of the rejection or cancellation before reusing the order slot. A visible
    queue is charged in full, with no credit for subsequent size reductions.
    """

    def __init__(self, states, prints, blocks, *, outbound_ms, skip_blocks=0,
                 through_only=False, include_cancel=False):
        if not _integer(outbound_ms) or outbound_ms not in (250, 500):
            raise ValueError("use 250 or 500 ms of outbound travel")
        if not _integer(skip_blocks) or skip_blocks not in (0, 1):
            raise ValueError("skip zero or one block")
        if not isinstance(through_only, bool) or not isinstance(include_cancel, bool):
            raise ValueError("expected boolean execution switches")
        clock = np.asarray(blocks)
        if (clock.ndim != 1 or not clock.size or clock.dtype.kind not in "iu" or clock[0] <= 0
                or np.any(clock[1:] <= clock[:-1])):
            raise ValueError("need a strictly increasing positive block clock in microseconds")
        self.states = states
        self.prints = prints
        self.blocks = clock
        self.outbound_ms = int(outbound_ms)
        self.skip_blocks = int(skip_blocks)
        self.through_only = through_only
        self.include_cancel = include_cancel

    def arrival(self, send: int) -> int | None:
        """Scalar BlockReplay timing, including its 500 ms total block-wait cap."""
        if not _integer(send) or send < 0:
            raise ValueError("expected a nonnegative microsecond timestamp")
        nominal = int(send) + self.outbound_ms * US_PER_MS
        if nominal < self.blocks[0]:
            return None
        index = bisect_left(self.blocks, nominal) + self.skip_blocks
        if index >= len(self.blocks):
            return None
        block = int(self.blocks[index])
        return block if block - nominal <= WAIT_MS * US_PER_MS else None

    def post(self, decision: int, side: int, limit: float, lots: int, *, rest_ms: int) -> RestingOrder:
        """Rest for rest_ms after the order acknowledgment, then send a cancel.

        A zero timestamp on an unknown order denotes an unobserved block.
        A rejection needs no cancellation. Its cancel_at equals its arrival.
        """
        if (not _integer(side) or side not in (-1, 1) or not _integer(lots) or lots <= 0
                or not _integer(rest_ms) or rest_ms < 0):
            raise ValueError("expected side ±1, positive lots and nonnegative rest milliseconds")
        _check_price(limit)
        arrival = self.arrival(decision)
        order = RestingOrder(int(decision), int(side), float(limit), int(lots), arrival or 0, 0)
        if arrival is None or not self.states or arrival > self.states[-1].venue:
            order.status = "unknown_book"
            return order

        cancel = self.arrival(arrival + (ACK_MS + int(rest_ms)) * US_PER_MS)
        covered = cancel is not None and cancel <= self.states[-1].venue
        # _match uses a strict upper bound. Add one microsecond only for the
        # cancel-block stress. If coverage ends early, check for a rejection
        # with an empty fill interval and suppress any apparent early fills.
        order.cancel_at = cancel + int(self.include_cancel) if covered else arrival
        _match(order, self.states, self.prints, MAX_AGE, self.through_only)
        if order.status == "post_only_reject":
            order.cancel_at = arrival
        else:
            order.cancel_at = cancel or 0
            if not covered:
                order.status = "unknown_book"
        return order
