"""One-minute Hyperliquid price shocks and directional volume known by the poll."""

from dataclasses import dataclass

import numpy as np

from .data import BPS
from .replay import SPREAD_CAP_BPS
from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL


MINUTE = 60_000_000
MOVE_BPS = 20
MIN_TRADES = 5
PRESSURE = 0.70
PRINT_DTYPE = [("venue", "i8"), ("receive", "i8"), ("side", "i1"), ("usd", "f8")]


@dataclass(frozen=True)
class Shock:
    decision: int
    direction: int
    move_bps: float
    prints: int
    aligned_share: float | None

    @property
    def qualified(self):
        return self.prints >= MIN_TRADES and self.aligned_share is not None and self.aligned_share >= PRESSURE


def receipt_order(prints):
    """Execution uses venue order. Delivery floors must instead follow the recorder."""
    data = np.fromiter(((p.venue, p.receipt, p.side, p.price * p.lots / 1000) for p in prints),
                       dtype=PRINT_DTYPE, count=len(prints))
    if (np.any(data["venue"] > data["receive"]) or not np.isin(data["side"], (-1, 1)).all()
            or np.any(data["usd"] <= 0) or not np.isfinite(data["usd"]).all()):
        raise ValueError("invalid TSLA trades")
    return data[np.argsort(data["receive"], kind="stable")]


def shocks(book, tape, start, stop):
    """Trades must both occur in (t-60s, t] and arrive by t. A late trade never rolls forward."""
    grid = np.arange(start, stop, MINUTE, dtype=np.int64)
    if len(grid) < 2:
        return []
    q, ok = book.asof(grid, MAX_AGE)
    mid = (q["bid"] + q["ask"]) / 2
    delta = np.diff(mid)
    keep = ok[1:] & ok[:-1]
    keep &= np.abs(delta) * BPS >= MOVE_BPS * mid[:-1] - 1e-8
    keep &= (q["ask"][1:] - q["bid"][1:]) * BPS <= SPREAD_CAP_BPS * mid[1:] + 1e-8
    # Bin by execution time only after checking that the print was observable
    # at that bin's close. None of its volume can enter an earlier decision.
    bucket = (tape["venue"] - start + MINUTE - 1) // MINUTE
    visible = ((bucket > 0) & (bucket < len(grid)) &
               (tape["receive"] <= start + bucket * MINUTE))
    ids = bucket[visible]
    values = tape["usd"][visible]
    count = np.bincount(ids, minlength=len(grid))
    buy = np.bincount(ids, weights=values * (tape["side"][visible] == 1), minlength=len(grid))
    sell = np.bincount(ids, weights=values * (tape["side"][visible] == -1), minlength=len(grid))
    result = []
    for i in np.flatnonzero(keep) + 1:
        direction = 1 if delta[i-1] > 0 else -1
        volume = buy[i] + sell[i]
        fraction = float((buy[i] if direction == 1 else sell[i]) / volume) if volume else None
        result.append(Shock(int(grid[i]), direction, float(delta[i-1] / mid[i-1] * BPS), int(count[i]), fraction))
    return result


def entries(events):
    return {
        "reversal": [(e.decision, -e.direction) for e in events if e.qualified],
        "follow": [(e.decision, e.direction) for e in events if e.qualified],
        "price_only": [(e.decision, -e.direction) for e in events],
    }


def local_quotes(capture, rows, tape, warm, phase):
    """Use the delayed trade receipts only for the signal, never for the execution book."""
    mode = "median" if phase is None else "trace"
    quotes = capture.receipts(rows, warm, phase or 0, mode)
    delayed = capture.receipts({SYMBOL: tape}, warm, phase or 0, mode)[SYMBOL]
    return quotes, delayed
