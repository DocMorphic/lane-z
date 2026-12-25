"""Receipt-time displayed liquidity screen for TSLA paper entries."""

import numpy as np

from .data import US_PER_MS, Book
from .model import MAX_AGE_MS
from .tsla_cadence import LEADER_AGE_MS
from .tsla_cryptohft import BN_SYMBOL
from .tsla_execution import EXECUTION, SYMBOL


def liquidity_mask(rows, decision_us, sides, *, notional_usd=EXECUTION.notional_usd):
    """Require one order's value at the Hyperliquid touch and on the leader.

    Buying uses the Hyperliquid ask and checks for supporting Binance bids.
    Selling uses the Hyperliquid bid and checks for supporting Binance asks.
    Both observations use only messages received by decision time. Aggregate
    displayed quotes neither identify makers nor guarantee size on arrival.
    """
    decision_us, sides = np.asarray(decision_us), np.asarray(sides)
    if decision_us.ndim != 1 or sides.shape != decision_us.shape or not np.isin(sides, (-1, 0, 1)).all():
        raise ValueError("expected aligned decision times and sides in {-1, 0, 1}")
    if not np.isfinite(notional_usd) or notional_usd <= 0:
        raise ValueError("expected a positive, finite order value")

    allowed = np.zeros(len(sides), dtype=bool)
    active = sides != 0
    if not active.any():
        return allowed
    times = decision_us[active]
    buying = sides[active] > 0
    target, target_valid = Book.observed(rows[SYMBOL]).asof(times, MAX_AGE_MS * US_PER_MS)
    leader, leader_valid = Book.observed(rows[BN_SYMBOL]).asof(times, LEADER_AGE_MS * US_PER_MS)
    touch = np.where(buying, target["ask"] * target["ask_size"], target["bid"] * target["bid_size"])
    support = np.where(buying, leader["bid"] * leader["bid_size"], leader["ask"] * leader["ask_size"])
    allowed[active] = target_valid & leader_valid & (touch >= notional_usd) & (support >= notional_usd)
    return allowed


def support_holds(book, times, direction):
    """Has displayed support held up since the prior distinct local update?

    Falling bids hurt a long, rising asks hurt a short. At the same price,
    losing size also counts as a withdrawal. The aggregate feed cannot
    distinguish cancellations from trades.
    """
    now, valid = book.asof(times, MAX_AGE_MS * US_PER_MS)
    prior, known = book.asof(now["receive"] - 1, MAX_AGE_MS * US_PER_MS)
    known &= times - prior["venue"] <= MAX_AGE_MS * US_PER_MS

    def support(quote, suffix):
        return np.where(direction > 0, quote["bid" + suffix], quote["ask" + suffix])

    move = direction * (support(now, "") - support(prior, ""))
    retained = support(now, "_size") >= support(prior, "_size")
    return valid & known & ((move > 0) | ((move == 0) & retained))


def healthy_feed(leader, times):
    """Require a majority of timely samples in the preceding five seconds."""
    history = times[:, None] - np.arange(250, 5_001, 250) * US_PER_MS
    _, timely = leader.asof(history.ravel(), LEADER_AGE_MS * US_PER_MS)
    return timely.reshape(history.shape).sum(axis=1) > history.shape[1] // 2
