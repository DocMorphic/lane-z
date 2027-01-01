"""Retrospective immediate exit from a V16 paper decision snapshot."""

from copy import copy

from .tsla_v10_replay import aggressive
from .tsla_v16_replay import _Portfolio


def flatten(book, local, t, stop, inventory, live):
    """Return fills after the last acknowledged state, or None for an unresolved exit.

    The private portfolio starts with its cursor at t minus the report delay.
    A resting quote can still fill during that delay and until cancellation.
    """
    if t >= stop:
        return None
    account = _Portfolio(copy(book), t, through_only=False)
    account.inventory, account.peak = inventory, abs(inventory)
    account.live = {side: copy(order) for side, order in live.items()}
    ready = t
    if account.live:
        ready = account.send(t, dict.fromkeys(account.live), separate=False, include_cancel=False)
        if ready is None or account.cursor >= stop:
            return None

    # As in the V16 safety exit, size and direction are known only after cancellation.
    if account.inventory:
        side = -1 if account.inventory > 0 else 1
        lots = abs(account.inventory)
        close = aggressive(account.book, local, ready, side, lots, account.counts)
        if close is None or close[0] >= stop:
            return None
        when, usd = close
        account.fill(when, side, lots, float(usd), maker=False)
    return account.fills
