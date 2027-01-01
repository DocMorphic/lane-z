"""Confirmed FIFO inventory and a separate retrospective label for its exit proceeds."""

from collections import deque
from math import fsum, isfinite
from numbers import Real

from .data import BPS
from .tsla_v10_order import _integer
from .tsla_v10_replay import ACK


def _amount(value):
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def _legs(fills, costs, earliest=0, latest=None):
    """Yield per-lot notional and net cash in ledger order, including tied timestamps."""
    maker, taker, slip = (costs.get(k) for k in ("maker_fee_bps", "taker_fee_bps", "slippage_bps"))
    if not all(_amount(v) and v >= 0 for v in (maker, taker, slip)):
        raise ValueError("invalid fee or slippage assumptions")
    for fill in fills:
        time, side, lots, usd, passive = (fill.get(k) for k in ("time", "side", "lots", "usd", "maker"))
        if (not _integer(time) or time < earliest or (latest is not None and time > latest)
                or not _integer(side) or side not in (-1, 1) or not _integer(lots) or lots <= 0
                or not _amount(usd) or usd <= 0 or not isinstance(passive, bool)):
            raise ValueError("invalid fill, ledger order or acknowledgment time")
        earliest = int(time)
        value = float(usd) / int(lots)
        fee = maker if passive else taker
        cash = value * (-int(side) - float(fee + slip) / BPS)
        yield int(time), int(side), int(lots), value, cash


def position(fills, inventory, t, costs):
    """Reconstruct only the lots remaining after all fills confirmed by decision time t."""
    if not _integer(t) or t < ACK or not _integer(inventory) or not inventory:
        raise ValueError("expected a decision time and nonzero signed inventory")
    opened = deque()
    side = 0
    for time, direction, lots, value, cash in _legs(fills, costs, latest=int(t)-ACK):
        while lots and opened and direction != side:
            stamp, quantity, gross, net = opened.popleft()
            if quantity > lots:
                opened.appendleft((stamp, quantity-lots, gross, net))
            lots -= min(quantity, lots)
        if lots:
            side = direction
            opened.append((time, lots, value, cash))
    balance = sum(q for _, q, _, _ in opened)
    if side * balance != inventory:
        raise ValueError("confirmed fills disagree with inventory")
    return dict(side=side, lots=balance, first_us=opened[0][0], last_us=opened[-1][0],
                notional_usd=fsum(q * value for _, q, value, _ in opened),
                entry_cash_usd=fsum(q * cash for _, q, _, cash in opened))


def outcome(pos, future_fills, costs):
    """Realized net USD on the original lots only. New additions rank behind them in FIFO."""
    side, left, first, last, gross, cash = (pos.get(k) for k in
        ("side", "lots", "first_us", "last_us", "notional_usd", "entry_cash_usd"))
    if (not _integer(side) or side not in (-1, 1) or not _integer(left) or left <= 0
            or not _integer(first) or not _integer(last) or not 0 <= first <= last
            or not _amount(gross) or gross <= 0 or not _amount(cash) or side * cash >= 0):
        raise ValueError("invalid open position")
    proceeds = [cash]
    for _, direction, lots, _, net in _legs(future_fills, costs, earliest=int(last)+1):
        if direction == side:
            continue
        matched = min(left, lots)
        proceeds.append(matched * net)
        left -= matched
        if not left:
            return fsum(proceeds)
    raise ValueError("original inventory not fully closed")
