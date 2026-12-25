"""Merge exchange-time Hyperliquid best quotes and depth for paper execution only."""

from heapq import merge
from math import isfinite

from .data import QUOTE_DTYPE
from .tsla_depth_data import DepthState, LOTS_PER_UNIT


def _check_price(price):
    # For the supported equity perps szDecimals=3. Hyperliquid accepts up to
    # five significant figures, three fractional digits, or any integer.
    decimals = 3 if price < 100 else 2 if price < 1_000 else 1 if price < 10_000 else 0
    if not isfinite(price) or price <= 0 or round(price, decimals) != price:
        raise ValueError("invalid or off-grid Hyperliquid price")


def _lots(size):
    scaled = size * LOTS_PER_UNIT
    if not isfinite(scaled) or round(scaled) < 1 or abs(scaled - round(scaled)) > 1e-7:
        raise ValueError("invalid touch size or outside the 0.001 lot grid")
    return round(scaled)


def _touches(quotes):
    for venue, receipt, bid, ask, bid_size, ask_size in zip(*(quotes[k] for k in QUOTE_DTYPE.names)):
        venue, receipt = int(venue), int(receipt)
        bid, ask, bid_size, ask_size = float(bid), float(ask), float(bid_size), float(ask_size)
        if (not all(map(isfinite, (bid, ask, bid_size, ask_size)))
                or not 0 < bid < ask or min(bid_size, ask_size) <= 0):
            # Preserve the event as unknown. Skipping it would resurrect
            # old liquidity while the current book is unavailable.
            yield DepthState(venue, receipt, (), ())
            continue
        _check_price(bid)
        _check_price(ask)
        yield DepthState(venue, receipt, ((bid, _lots(bid_size)),), ((ask, _lots(ask_size)),))


def _depth(states):
    for state in states:
        for side, sign in ((state.bids, -1), (state.asks, 1)):
            previous = -float("inf")
            for price, lots in side:
                _check_price(price)
                if sign * price <= previous or not isfinite(lots) or lots < 1 or lots != int(lots):
                    raise ValueError("bad depth ordering or quantity")
                previous = sign * price
        if not state.bids or not state.asks or state.bids[0][0] >= state.asks[0][0]:
            yield DepthState(state.venue, state.receipt, (), ())
        else:
            yield state


def touch_states(states, quotes):
    """Build the latest executable state at each venue timestamp.

    Both sources must already be in venue order for the same instrument.
    An empty depth list yields BBO-only execution with no inferred levels.
    Newer BBO updates replace both sides entirely, including all deeper size.
    A same-time depth snapshot survives only if its best prices and sizes
    agree with the quote. Conflicting states are unknown until a new message.
    Use the original local quotes separately for signals and limit prices.
    """
    if not len(quotes) or quotes.ndim != 1 or quotes.dtype != QUOTE_DTYPE:
        raise ValueError("need best quotes in the standard format")
    result = []
    # merge is stable, so matching depth precedes the BBO at a shared clock.
    for state in merge(_depth(states), _touches(quotes), key=lambda s: s.venue):
        if not 0 < state.venue <= state.receipt or (result and state.venue < result[-1].venue):
            raise ValueError("invalid or reversed exchange clock")
        if result and state.venue == result[-1].venue:
            prior = result[-1]
            if prior.bids[:1] != state.bids[:1] or prior.asks[:1] != state.asks[:1]:
                result[-1] = DepthState(state.venue, max(prior.receipt, state.receipt), (), ())
            continue
        result.append(state)
    return result
