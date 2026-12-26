"""One simultaneous bid and ask, with a timed cancellation and a delayed inventory exit."""

from collections import Counter
from math import ceil, floor, isfinite

from .data import BPS, US_PER_HOUR
from .replay import SPREAD_CAP_BPS
from .tsla_events import MAX_AGE
from .tsla_passive import MAKER_FEE_BPS, RestingOrder, _match
from .tsla_touch import _check_price
from .tsla_v4 import EXEC
from .tsla_v10_order import _integer
from .tsla_v10_replay import ACK, aggressive
from .tsla_v15_schedule import SECOND, SLOT_US


CADENCE = 15 * SECOND
REST = 10 * SECOND
# Even the refresh stress fits three trips, replies, rest and 30 s of exit retries.
RESERVE = 60 * SECOND
HALF_WIDTH = 2


def prices(bid, ask, join):
    """TSLA in the cent tick range. Round away from the midpoint on both sides."""
    if not 100 <= bid < ask < 1000:
        raise ValueError("expected TSLA in the cent tick range")
    _check_price(bid)
    _check_price(ask)
    if join:
        return bid, ask
    mid = (bid + ask) / 2
    buy = floor(mid * (1 - HALF_WIDTH / BPS) * 100 + 1e-8) / 100
    sell = ceil(mid * (1 + HALF_WIDTH / BPS) * 100 - 1e-8) / 100
    return min(bid, buy), max(ask, sell)


def settle(bid, ask, buy_lots, sell_lots, exit_usd):
    """Realize each lot once. The forced exit is absolute turnover on the net imbalance."""
    if (not 0 < bid < ask or not isfinite(ask) or not isfinite(exit_usd) or exit_usd < 0
            or any(not _integer(n) or n < 0 for n in (buy_lots, sell_lots))
            or (buy_lots == sell_lots) != (exit_usd == 0)):
        raise ValueError("invalid round trip")
    matched = min(buy_lots, sell_lots)
    inventory = buy_lots - sell_lots
    spread = matched * EXEC.lot_size * (ask - bid)
    unwind = (exit_usd - inventory * EXEC.lot_size * bid if inventory > 0
              else -inventory * EXEC.lot_size * ask - exit_usd)
    maker = (bid * buy_lots + ask * sell_lots) * EXEC.lot_size
    fees = (maker * MAKER_FEE_BPS + exit_usd * EXEC.fee_bps) / BPS
    slippage = (maker + exit_usd) * EXEC.slippage_bps / BPS
    net = spread + unwind - fees - slippage
    return dict(matched_lots=matched, inventory_lots=inventory, spread_usd=spread, unwind_usd=unwind,
                gross_usd=spread + unwind, fees_usd=fees, slippage_usd=slippage, net_usd=net,
                net_double_usd=net - slippage)


def run(book, local, start, stop, *, selected=None, join=False, through_only=False, include_cancel=False):
    """Only these two orders can coexist. Both are canceled before crossing out of inventory."""
    counts, trades, free = Counter(), [], start

    def result(failure=None):
        return {"counts": dict(counts), "trades": trades, "failure": failure}

    for t in range(start, stop, CADENCE):
        counts["checks"] += 1
        if selected is not None and (t - start) // SLOT_US not in selected:
            counts["outside"] += 1
            continue
        if t < free:
            counts["busy"] += 1
            continue
        offset = t % US_PER_HOUR
        if offset < 30*SECOND or offset + RESERVE >= US_PER_HOUR or t + RESERVE >= stop:
            counts["guarded"] += 1
            continue
        q = local.at(t, age=SECOND)
        if q is None:
            counts["stale"] += 1
            continue
        b, a = float(q["bid"]), float(q["ask"])
        if (a - b) * BPS > SPREAD_CAP_BPS * (a + b) / 2 + 1e-8:
            counts["wide"] += 1
            continue
        bid, ask = prices(b, a, join)
        lots = int(EXEC.notional_usd / ask / EXEC.lot_size)
        if lots * EXEC.lot_size * bid < EXEC.min_order_usd:
            counts["small"] += 1
            continue
        counts["pairs"] += 1
        arrival = book.arrival(t)
        if arrival is None:
            return result("unknown_placement")
        cancel_send = arrival + ACK + REST
        cancel = book.arrival(cancel_send)
        if cancel is None:
            return result("unknown_cancel")
        # Batch both sides at the same two blocks. Opposing trade signs are disjoint.
        orders = []
        for side, limit in ((1, bid), (-1, ask)):
            order = RestingOrder(t, side, limit, lots, arrival, cancel + int(include_cancel))
            _match(order, book.states, book.prints, MAX_AGE, through_only)
            counts[order.status] += 1
            if order.status == "unknown_book" or cancel > book.states[-1].venue:
                return result("unknown_book")
            if order.last_fill is not None and order.last_fill >= cancel_send:
                counts["late_filled_sides"] += 1
            orders.append(order)
        free = cancel + ACK
        buy, sell = orders
        if not (buy.filled or sell.filled):
            continue
        delta = buy.filled - sell.filled
        flat_at, exit_usd = cancel, 0.0
        if delta:
            closed = aggressive(book, local, free, -1 if delta > 0 else 1, abs(delta), counts)
            if closed is None:
                return result("unresolved_inventory")
            flat_at, exit_usd = closed
            free = flat_at + ACK
        if flat_at >= stop or t // US_PER_HOUR != flat_at // US_PER_HOUR:
            return result("late_close")
        trades.append(dict(
            decision=t, arrival=arrival, cancel_at=cancel, flat_at=flat_at, bid=bid, ask=ask,
            requested_lots=lots, buy_lots=buy.filled, sell_lots=sell.filled, exit_usd=exit_usd,
            bid_queue=buy.queue_ahead, ask_queue=sell.queue_ahead,
            first_buy=buy.first_fill, last_buy=buy.last_fill, first_sell=sell.first_fill, last_sell=sell.last_fill,
            **settle(bid, ask, buy.filled, sell.filled, exit_usd)))
    return result()
