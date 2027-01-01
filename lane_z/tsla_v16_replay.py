"""Full-session paired maker quotes with delayed reports, inventory limits and real print queues."""

from collections import Counter
from copy import copy
from dataclasses import dataclass
from itertools import groupby
from math import ceil, floor

import numpy as np

from .data import BPS, US_PER_HOUR
from .replay import SPREAD_CAP_BPS
from .tsla_events import MAX_AGE
from .tsla_v4 import EXEC
from .tsla_v10_replay import ACK, aggressive
from .tsla_v15_schedule import SECOND
from .tsla_v16_match import UnknownBook, consume, post


SIZE, STOP_LOTS, LIMIT = 50, 200, 300
HALF_WIDTH, TOLERANCE = 5, 2
GUARD, RESERVE = 30 * SECOND, 60 * SECOND
SIDES = (1, -1)


@dataclass(frozen=True)
class QuotePlan:
    """Independent decisions for the two sides. An unspecified side keeps normal pricing."""

    widen: tuple = ()
    pull: tuple = ()
    join: tuple = ()

    def __post_init__(self):
        sides = self.widen + self.pull + self.join
        if any(s not in SIDES for s in sides) or len(set(sides)) != len(sides):
            raise ValueError("choose at most one action for each quote")


def targets(bid, ask, inventory, skew=True):
    """Shift the center away from the long side. Use cents for this TSLA price range."""
    if not 100 <= bid < ask < 999:
        raise ValueError("outside supported cent price range")
    mid = (bid + ask) / 2
    adjustment = max(-4, min(4, inventory / SIZE)) if skew else 0
    low = floor(mid * (1 - (HALF_WIDTH + adjustment)/BPS) * 100 + 1e-8) / 100
    high = ceil(mid * (1 + (HALF_WIDTH - adjustment)/BPS) * 100 - 1e-8) / 100
    if min(low, bid) * SIZE * EXEC.lot_size < EXEC.min_order_usd:
        raise ValueError("quote below minimum order value")
    return {1: min(low, bid), -1: max(high, ask)}


def widen_target(desired, mid, side):
    """Move one rounded quote an extra half-width away, keeping both sides."""
    if side not in SIDES:
        raise ValueError("invalid warning side")
    price = desired[side] - side * mid * HALF_WIDTH / BPS
    widened = (floor(price * 100 + 1e-8) if side > 0 else ceil(price * 100 - 1e-8)) / 100
    if widened * SIZE * EXEC.lot_size < EXEC.min_order_usd:
        raise ValueError("quote below minimum order value")
    desired[side] = widened


def coverage(orders, start, stop):
    """Integrate actual resting time. Same-side intervals cannot overlap."""
    times = {1: [], -1: []}
    for o in orders:
        times[o["side"]].append((o["placed"], o["end"]))
    for intervals in times.values():
        intervals.sort()
        last = start
        for a, b in intervals:
            if not last <= a <= b <= stop:
                raise ValueError("invalid or overlapping quote lifetime")
            last = b
    bids, asks = times[1], times[-1]
    both = i = j = 0
    while i < len(bids) and j < len(asks):
        a, b = bids[i]
        c, d = asks[j]
        both += max(0, min(b, d) - max(a, c))
        if b <= d:
            i += 1
        else:
            j += 1
    bid, ask = (sum(b - a for a, b in intervals) - both for intervals in (bids, asks))
    return dict(both_us=both, bid_us=bid, ask_us=ask, idle_us=stop-start-both-bid-ask)


class _Portfolio:
    def __init__(self, book, start, through_only):
        self.book = book
        self.cursor = start - ACK
        self.through_only = through_only
        self.counts = Counter()
        self.inventory = self.peak = 0
        self.live, self.orders, self.fills = {}, [], []
        self.small_sizes = {}

    def fill(self, stamp, side, lots, usd, maker):
        self.inventory += side * lots
        self.peak = max(self.peak, abs(self.inventory))
        if self.peak > LIMIT:
            raise ValueError("inventory limit breached")
        self.fills.append(dict(time=stamp, side=side, lots=lots, usd=usd, maker=maker))

    def retire(self, side, stamp):
        order = self.live.pop(side)
        size = self.small_sizes.pop(side, SIZE)
        row = dict(placed=order.placed, end=stamp, side=side, price=order.price, filled=size-order.remaining)
        if size != SIZE:
            row["size"] = size
        self.orders.append(row)

    def advance(self, until, cancel=(), sent=None, include_cancel=False, pulls=()):
        """Apply each print once. At the action block only the old canceled sides exclude ties."""
        if until < self.cursor:
            raise ValueError("cannot go back in time")
        events = []
        for side, order in list(self.live.items()):
            last = until - int(side in cancel and not include_cancel)
            hits = consume(order, self.book.prints, self.cursor, last, through_only=self.through_only)
            for stamp, lots in hits:
                events.append((stamp, side, lots, order.price * lots * EXEC.lot_size))
                if side in cancel and stamp >= sent:
                    self.counts["late_fill_lots"] += lots
                    if side in pulls:
                        self.counts["pull_late_lots"] += lots
            if not order.remaining:
                self.retire(side, hits[-1][0])
            elif side in cancel:
                self.retire(side, until)
        # No within-block ordering is observable. Count the largest possible
        # peak first when both sides fill, then apply the offsetting trade.
        for _, group in groupby(sorted(events), key=lambda event: event[0]):
            for event in sorted(group, key=lambda e: abs(self.inventory + e[1] * e[2]), reverse=True):
                self.fill(*event, maker=True)
        self.cursor = until

    def send(self, t, changes, separate, include_cancel, pulls=(), exit_lots=None):
        """Send immutable instructions. No in-flight fill can alter a requested price or size."""
        cancel = tuple(s for s in changes if s in self.live)
        replacements = {s: px for s, px in changes.items() if px is not None}
        when = self.book.arrival(t)
        if when is None:
            return None
        self.counts["cancel_requests"] += len(cancel)
        self.advance(when, cancel, t, include_cancel, pulls)
        if separate and cancel and replacements:
            when = self.book.arrival(when + ACK)
            if when is None:
                return None
            self.advance(when)
        if exit_lots is not None and replacements and (self.live or len(replacements) != 1):
            raise ValueError("a protective replacement must be the only order")
        for side, price in replacements.items():
            self.counts["posted"] += 1
            size = SIZE if exit_lots is None else exit_lots
            # Only the simulated venue checks the actual position after in-flight fills.
            # Reject the entire request if it can reverse exposure. Never resize in transit.
            if exit_lots is not None and (size > -side * self.inventory or
                                          price * size * EXEC.lot_size < EXEC.min_order_usd):
                self.counts["protection_rejects"] += 1
                self.counts["rejected"] += 1
                continue
            q = post(self.book.states, when, side, price, size)
            if q is None:
                self.counts["rejected"] += 1
            else:
                self.live[side] = q
                if size != SIZE:
                    self.small_sizes[side] = size
        if len(self.live) == 2 and self.live[1].price >= self.live[-1].price:
            raise ValueError("crossed own quotes")
        return when + ACK


def reported(live):
    """Only acknowledged orders. Execution-only queue estimates stay inside the matcher."""
    return {side: (q.price, q.remaining, q.placed) for side, q in live.items()}


def run(book, local, start, stop, *, skew=True, through_only=False, include_cancel=False, separate=False,
        widen=None, keep_exit=False, audit_warnings=False, choose=None, samples=None, branch=None, protect=False,
        exit_events=None, decide_exit=None, exit_samples=None):
    """Replay one independent interval between funding boundaries, initially and finally flat."""
    if start >= stop or start // US_PER_HOUR != (stop - 1) // US_PER_HOUR:
        raise ValueError("split at hourly funding boundaries")
    account = _Portfolio(book, start, through_only)
    counts, live = account.counts, account.live
    if branch is not None:
        inventory, initial, pull = branch
        account.inventory, account.peak = inventory, abs(inventory)
        live.update({side: copy(q) for side, q in initial.items()})
    ready = start
    grid = np.arange(start, stop, SECOND, dtype=np.int64)
    rows, valid = local.book.asof(grid, MAX_AGE)

    def result(failure=None):
        data = dict(start=start, stop=stop, counts=dict(counts), failure=failure, peak_lots=account.peak,
                    orders=account.orders, fills=account.fills)
        if not failure:
            if live or account.inventory:
                raise ValueError("open position at session boundary")
            if branch is None:
                data.update(coverage(account.orders, start, stop))
        return data

    for idx, t in enumerate(range(start, stop, SECOND)):
        if t < ready:
            continue
        # The local inventory clock trails the venue. Only acknowledged fills can change intent.
        account.advance(t - ACK)
        boundary = t + RESERVE >= stop
        bid, ask = float(rows["bid"][idx]), float(rows["ask"][idx])
        exit_lots = None
        if boundary or t % US_PER_HOUR < GUARD:
            reason = "boundary"
        elif abs(account.inventory) >= STOP_LOTS:
            reason = "inventory"
        elif not valid[idx] or (ask - bid) * BPS > SPREAD_CAP_BPS * (ask + bid) / 2 + 1e-8:
            reason = "feed"
        else:
            reason = None
            desired = targets(bid, ask, account.inventory, skew)
            if protect and account.inventory:
                adding = 1 if account.inventory > 0 else -1
                size = min(SIZE, abs(account.inventory))
                if min(bid, desired[-adding]) * size * EXEC.lot_size < EXEC.min_order_usd:
                    reason = "residual"
                else:
                    exit_lots = size
        if reason is None and account.inventory and decide_exit is not None:
            # advance() has processed only prints confirmed by t. Queue estimates
            # belong to retrospective matching and never enter the exit callback.
            if decide_exit(t, bid, ask, account.inventory, reported(live), tuple(map(copy, account.fills))):
                reason = "early"
            if exit_samples is not None:
                exit_samples[t] = {s: copy(q) for s, q in live.items()}
        pulls = ()
        if reason:
            changes = {side: None for side in live}
        else:
            if samples is not None:
                samples.append((t, bid, ask, account.inventory, {s: copy(q) for s, q in live.items()}))
            if choose is not None:
                counts["eligible_checks"] += 1
                sides = choose(t, bid, ask, account.inventory, reported(live))
                if isinstance(sides, QuotePlan):
                    if sides.join and account.inventory:
                        raise ValueError("joining the received best price requires confirmed flat inventory")
                    for side in sides.join:
                        price = bid if side > 0 else ask
                        if price * SIZE * EXEC.lot_size < EXEC.min_order_usd:
                            raise ValueError("join below minimum order value")
                        desired[side] = price
                        counts["join_bid" if side > 0 else "join_ask"] += 1
                    pulls, sides = sides.pull, sides.widen
                for side in sides:
                    widen_target(desired, (bid + ask) / 2, side)
                    counts["widen_bid" if side > 0 else "widen_ask"] += 1
            if exit_lots is not None:
                if pulls != (adding,):
                    raise ValueError("protected inventory requires pulling only the adding side")
                counts["protected_checks"] += 1
            if widen is not None:
                counts["eligible_checks"] += 1
                side = widen.get(t, 0)
                if side * account.inventory < 0:
                    if audit_warnings:
                        counts["reducing_warnings"] += 1
                    if keep_exit:
                        side = 0
                if side != 0:
                    widen_target(desired, (bid + ask) / 2, side)
                    counts["widen_bid" if side > 0 else "widen_ask"] += 1
            changes = {side: price for side, price in desired.items() if side not in live or
                       (exit_lots is not None and live[side].remaining > exit_lots) or
                       abs(live[side].price - price) * BPS > TOLERANCE * (bid + ask) / 2 + 1e-8}
            if pulls:
                if len(pulls) == 2:
                    counts["pull_both"] += 1
                for side in pulls:
                    counts["pull_bid" if side > 0 else "pull_ask"] += 1
                    if side in live:
                        counts["pull_requests"] += 1
            # Share the withdrawal mechanics with V18's one-check training alternatives.
            for side in ((pull,) if branch is not None and t == start and pull else pulls):
                changes.pop(side, None)
                if side in live:
                    changes[side] = None
        if changes:
            try:
                ready = account.send(t, changes, separate, include_cancel, pulls, exit_lots)
            except UnknownBook:
                return result("unknown_book")
            if ready is None:
                return result("unknown_order")
        if reason and account.inventory:
            # Both sides have been canceled. The final inventory is known only after confirmation.
            side = -1 if account.inventory > 0 else 1
            lots = abs(account.inventory)
            requested = max(t, ready)
            close = aggressive(book, local, requested, side, lots, counts)
            if close is None:
                return result("unresolved_inventory")
            when, usd = close
            if when >= stop:
                return result("late_close")
            counts[reason + "_exits"] += 1
            account.fill(when, side, lots, float(usd), maker=False)
            if exit_events is not None:
                # Classify at the trigger, even if the feed recovered during cancellation.
                cause = reason
                if reason == "feed":
                    if valid[idx]:
                        cause = "spread"
                    elif rows["receive"][idx] <= t and t - rows["venue"][idx] > MAX_AGE:
                        cause = "stale"
                    else:
                        cause = "invalid"
                exit_events.append(dict(trigger=t, requested=int(requested), time=int(when), reason=reason,
                                        cause=cause, lots=int(lots), side=side))
            account.cursor = when
            ready = when + ACK
        if boundary:
            break
    return result()
