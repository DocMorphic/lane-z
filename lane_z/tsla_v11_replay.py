"""Timed TSLA paper positions with one IOC entry and receipt-driven IOC exits."""

from bisect import bisect_right
from collections import Counter
from math import isfinite

from .data import BPS, US_PER_HOUR, US_PER_MS
from .replay import ENTRY_LIMIT_BPS, FUNDING_GUARD_MS, SPREAD_CAP_BPS, price_limit
from .tsla_depth import sweep_depth
from .tsla_events import MAX_AGE
from .tsla_v4 import EXEC
from .tsla_v10_order import _integer
from .tsla_v10_replay import ACK, VENUE, aggressive


HOLD_SECONDS = (30, 180, 300, 600)
# Two transports with block waits, acknowledgments and 30 seconds for exit retries.
BUFFER = 33_000 * US_PER_MS


def _entry(book, match, side, limit, requested):
    """Match only against venue data through the entry block. None means unknown."""
    if match is None or match > book.states[-1].venue:
        return None
    i = bisect_right(book.states, match, key=VENUE) - 1
    if i < 0:
        return None
    state = book.states[i]
    if (match - state.venue > MAX_AGE or not state.bids or not state.asks
            or not 0 < state.bids[0][0] < state.asks[0][0]):
        return None
    # The snapshot is post-update. Debit only opposing liquidity consumed since.
    lo = bisect_right(book.prints, state.venue, key=VENUE)
    hi = bisect_right(book.prints, match, lo=lo, key=VENUE)
    return sweep_depth(state, book.prints[lo:hi], side, limit, requested)


def replay(book, local, candidates, *, hold_s, flat_by, entry_limit_bps=ENTRY_LIMIT_BPS, v1_leader=None,
           entry_log=None):
    """Run ordered (decision_us, side) pairs on a V10 MakerBook and LocalQuotes.

    The decision window is supplied by the caller. flat_by is an exclusive UTC
    microsecond deadline, or None to use the tape and hourly funding guards.
    Passing v1_leader enables only the historical five-second reversal
    check on the 30-second exit. All other comparisons keep fixed timers.
    Optional entry_log records every submitted attempt for a separate, paired audit.
    A nonempty failure invalidates the run even if earlier positions closed.
    """
    if not _integer(hold_s) or hold_s not in HOLD_SECONDS:
        raise ValueError(f"expected a hold in seconds from {HOLD_SECONDS}")
    if not book.states or (flat_by is not None and (not _integer(flat_by) or flat_by <= 0)):
        raise ValueError("need a venue tape and an optional positive microsecond deadline")
    if not isfinite(entry_limit_bps) or not 0 <= entry_limit_bps < BPS:
        raise ValueError("invalid entry cushion")

    if v1_leader is not None and hold_s != 30:
        raise ValueError("the V1 early check only applies to the 30-second baseline")
    hold = int(hold_s) * 1_000_000
    # A slower transport can require more headroom on both legs.
    reserve = hold + max(BUFFER, getattr(book, 'exit_buffer_us', BUFFER))
    counts = Counter(entry_orders=0, entry_misses=0, entry_partial=0, entry_filled=0,
                     ioc_orders=0, stale_waits=0, exit_recoveries=0)
    previous, free, failure, trades = -1, 0, None, []
    for decision, side in candidates:
        if (not _integer(decision) or decision <= previous or not _integer(side) or side not in (-1, 1)):
            raise ValueError("expected strictly increasing microsecond timestamps and sides of ±1")
        previous = decision = int(decision)
        side = int(side)
        if decision < free:
            counts["busy"] += 1
            continue
        offset = decision % US_PER_HOUR
        if (offset < FUNDING_GUARD_MS * US_PER_MS or offset + reserve >= US_PER_HOUR
                or decision + reserve > book.states[-1].venue
                or (flat_by is not None and decision + reserve >= flat_by)):
            counts["guarded"] += 1
            continue

        quote = local.at(decision)
        if quote is None:
            counts["stale_entries"] += 1
            continue
        bid, ask = float(quote["bid"]), float(quote["ask"])
        if (ask - bid) * BPS > SPREAD_CAP_BPS * (ask + bid) / 2 + 1e-8:
            counts["wide_spread"] += 1
            continue
        reference = ask if side == 1 else bid
        requested = int(EXEC.notional_usd / reference / EXEC.lot_size)
        limit = price_limit(reference, side, entry_limit_bps)
        if requested * EXEC.lot_size * limit < EXEC.min_order_usd:
            counts["too_small"] += 1
            continue

        counts["entry_orders"] += 1
        match = book.arrival(decision)
        result = _entry(book, match, side, limit, requested)
        if entry_log is not None:
            entry_log.append((decision, side, limit, requested, match, result))
        if result is None:
            failure = "unknown_entry"
            break
        lots, price = result
        if not lots:
            counts["entry_misses"] += 1
            free = match + ACK
            continue
        counts["entry_partial" if lots < requested else "entry_filled"] += 1

        # All supported holds exceed the acknowledgment delay. The hold clock
        # starts at the actual entry match, independent of the block wait.
        waits, orders = counts["stale_waits"], counts["ioc_orders"]
        exit_at = match + hold
        if v1_leader is not None:
            initial, current = v1_leader.at(match), v1_leader.at(match + 5_000_000)
            if initial is not None and current is not None:
                move = (current["bid"] + current["ask"]) - (initial["bid"] + initial["ask"])
                if side * move < 0:
                    exit_at = match + 5_000_000
                    counts["early_exits"] += 1
        closed = aggressive(book, local, exit_at, -side, lots, counts)
        if closed is None:
            failure = "unresolved_position"
            break
        counts["exit_recoveries"] += int(counts["stale_waits"] > waits or counts["ioc_orders"] > orders + 1)
        leave, exit_usd = closed
        free = leave + ACK
        if decision // US_PER_HOUR != leave // US_PER_HOUR:
            failure = "funding_crossing"
            break
        if flat_by is not None and leave >= flat_by:
            failure = "late_close"
            break
        size = lots * EXEC.lot_size
        entry_usd = price * size
        gross = side * (exit_usd - entry_usd)
        fees = (entry_usd + exit_usd) * EXEC.fee_bps / BPS
        slippage = (entry_usd + exit_usd) * EXEC.slippage_bps / BPS
        trades.append({
            "decision": decision, "side": side, "first_fill": match, "exit_time": leave,
            "entry_lots": int(lots), "entry_price": float(price), "exit_price": float(exit_usd / size),
            "entry_usd": float(entry_usd), "exit_usd": float(exit_usd), "gross_usd": float(gross),
            "fees_usd": float(fees), "slippage_usd": float(slippage), "net_usd": float(gross - fees - slippage),
        })
    return {"failure": failure, "counts": dict(counts), "trades": trades}
