"""TSLA opening range, cross-venue price checks and the frozen V2 control."""

from dataclasses import dataclass

import numpy as np

from .data import BPS, US_PER_MS
from .model import GRID_MS, delta_bps, relative_basis
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS, SPREAD_CAP_BPS
from .tsla_cadence import CADENCE_MS, LEADER_AGE_MS, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import MAX_AGE, Signals, confirms, polling_signals, visible_mid
from .tsla_execution import SYMBOL
from .tsla_liquidity import healthy_feed, liquidity_mask
from .tsla_robustness import CHECK_MS


@dataclass(frozen=True)
class Orders:
    signals: Signals
    cushion_bps: np.ndarray

    def __post_init__(self):
        if self.cushion_bps.shape != self.signals.times.shape or not np.all(
            (self.cushion_bps >= 0) & (self.cushion_bps <= EXIT_LIMIT_BPS)
        ):
            raise ValueError("invalid entry limit schedule")


def control(day, rows, books, bybit, execution, reference):
    warm, start, stop, _ = window_bounds(day, "open")
    poll = polling_signals(day, rows, reference, execution, warm, start, stop)
    return confirmed_orders(poll, books, bybit)


def confirmed_orders(poll, books, bybit):
    """Apply V2 size, feed health and Bybit gates to the original V1 signals."""
    take = poll.liquid & healthy_feed(books[BN_SYMBOL], poll.times) & confirms(bybit, poll.times, poll.direction)
    chosen = Signals(poll.times[take], poll.direction[take], poll.forecast[take],
                     np.ones(take.sum(), dtype=bool), poll.events, poll.usable)
    return Orders(chosen, np.full(take.sum(), ENTRY_LIMIT_BPS))


def adjusted_quotes(target_mid, leader, times):
    """Remove the preceding minute's mean log premium from each external price."""
    mid = visible_mid(leader, times)
    basis = delta_bps(mid, target_mid)
    centered = np.empty_like(basis)
    phases = GRID_MS // CADENCE_MS
    for i in range(phases):
        centered[i::phases] = relative_basis(target_mid[i::phases], mid[i::phases])
    factor = np.exp((centered - basis) / BPS)
    q, fresh = leader.asof(times, LEADER_AGE_MS * US_PER_MS)
    return q, fresh, factor


def fair_orders(day, rows, books, bybit, execution):
    """A model-free price gap. Both external venues must cover costs on their own."""
    warm, start, stop, _ = window_bounds(day, "open")
    times = np.arange(warm, stop, CADENCE_MS * US_PER_MS)
    target = books[SYMBOL]
    primary = books[BN_SYMBOL]
    q, valid = target.asof(times, MAX_AGE)
    mid = visible_mid(target, times)
    spread = BPS * (q["ask"] - q["bid"]) / mid
    eligible = (times >= start) & valid & (spread <= SPREAD_CAP_BPS)
    reserve = 2 * (execution.fee_bps + execution.slippage_bps) + spread / 2
    external = [(source, *adjusted_quotes(mid, source, times)) for source in (primary, bybit)]
    side = np.zeros(len(times), dtype=np.int8)
    room = np.zeros(len(times))
    for sign, touch, opposite in ((1, "ask", "bid"), (-1, "bid", "ask")):
        take = eligible.copy()
        margin = np.full(len(times), np.inf)
        for source, quote, fresh, factor in external:
            take &= fresh & confirms(source, times, sign)
            take &= quote[opposite] * quote[opposite + "_size"] >= execution.notional_usd
            normalized_price = quote[opposite] * factor
            edge = sign * BPS * (normalized_price / q[touch] - 1) - reserve
            margin = np.minimum(margin, edge)
        take &= margin > ENTRY_LIMIT_BPS
        side[take], room[take] = sign, margin[take]
    take = side != 0
    take &= liquidity_mask(rows, times, side, notional_usd=execution.notional_usd)
    i = np.flatnonzero(take)
    keep = healthy_feed(primary, times[i]) & healthy_feed(bybit, times[i])
    i = i[keep]
    candidate = Signals(times[i], side[i], side[i] * room[i], np.ones(len(i), dtype=bool),
                        int((times >= start).sum()), int(eligible.sum()))
    # Keep half the estimated surplus as a further buffer. The original
    # two-basis-point cushion remains the minimum for eligible gaps.
    return Orders(candidate, np.clip(room[i] / 2, ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS))


def matched(control_orders, value_orders):
    """Keep control signals only where the independent rule agrees."""
    a, b = control_orders.signals, value_orders.signals
    _, left, right = np.intersect1d(a.times, b.times, assume_unique=True, return_indices=True)
    i = left[a.direction[left] == b.direction[right]]
    return Orders(Signals(a.times[i], a.direction[i], a.forecast[i], a.liquid[i], a.events, a.usable),
                  control_orders.cushion_bps[i])


def opening_breakout(day, rows, books, bybit, execution, *, persistent=False, fade=False):
    """One attempt per side when all three midpoints leave their own first-minute ranges."""
    _, start, stop, _ = window_bounds(day, "open")
    step = CADENCE_MS * US_PER_MS
    initial = np.arange(start, start + 60_000 * US_PER_MS, step)
    times = np.arange(start + 60_000 * US_PER_MS, stop, step)
    primary, target = books[BN_SYMBOL], books[SYMBOL]
    above, below = np.ones(len(times), dtype=bool), np.ones(len(times), dtype=bool)
    for book in (target, primary, bybit):
        history = visible_mid(book, initial)
        now = visible_mid(book, times)
        if np.isfinite(history).sum() < 0.9 * len(history):
            above[:] = below[:] = False
            break
        above &= now > np.nanmax(history)
        below &= now < np.nanmin(history)
    side = above.astype(np.int8) - below.astype(np.int8)
    if persistent:
        # The whole interval, including both endpoints, must be outside.
        n = CHECK_MS // CADENCE_MS
        history = np.lib.stride_tricks.sliding_window_view(side, n + 1)
        stable = np.abs(history.sum(axis=1)) == n + 1
        side = np.where(np.r_[np.zeros(n, dtype=bool), stable], side, 0)
    if fade:
        side = -side
    q, valid = target.asof(times, MAX_AGE)
    spread = BPS * (q["ask"] - q["bid"]) / visible_mid(target, times)
    take = valid & (spread <= SPREAD_CAP_BPS)
    take &= liquidity_mask(rows, times, side, notional_usd=execution.notional_usd)
    _, fresh = bybit.asof(times, LEADER_AGE_MS * US_PER_MS)
    take &= fresh & healthy_feed(primary, times) & healthy_feed(bybit, times)
    # A previous signal consumes that side's opportunity, even on a miss.
    indices = sorted(int(j[0]) for sign in (-1, 1) if len(j := np.flatnonzero(take & (side == sign))))
    kept = Signals(times[indices], side[indices], np.zeros(len(indices)), np.ones(len(indices), dtype=bool),
                   len(times), int(take.sum()))
    return Orders(kept, np.full(len(indices), EXIT_LIMIT_BPS))
