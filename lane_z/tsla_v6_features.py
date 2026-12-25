"""Receipt-time TSLA predictors and a broad, independent cross-venue sample."""

import numpy as np

from .data import BPS, US_PER_MS
from .model import delta_bps
from .replay import SPREAD_CAP_BPS
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import HISTORY, MAX_AGE, Signals, event_basis, visible_mid
from .tsla_execution import SCREEN_BPS, SYMBOL


PROBE_MS = 1_000
FEATURES = (
    "spread_bps", "log1p_entry_touch_usd", "signed_target_imbalance", "signed_binance_imbalance",
    "target_age_ms", "binance_age_ms", "signed_binance_return_1s_bps", "signed_target_return_1s_bps",
    "signed_relative_basis_bps", "missing_binance_return", "missing_target_return", "missing_basis",
)


def _observed(books):
    pair = books[SYMBOL], books[BN_SYMBOL]
    for book in pair:
        if (not np.array_equal(book.clock, book.rows["receive"])
                or np.any(book.clock[1:] < book.clock[:-1]) or np.any(book.rows["venue"] > book.clock)):
            raise ValueError("features require receipt-ordered observed books")
    return pair


def _basis(target, leader, times):
    # Each decision needs 240 previous observations. Bound temporary storage.
    values = np.empty(len(times))
    for begin in range(0, len(times), 1024):
        batch = slice(begin, begin + 1024)
        values[batch] = event_basis(target, leader, times[batch])
    return values


def _spread(quote):
    return 2 * BPS * (quote["ask"] - quote["bid"]) / (quote["ask"] + quote["bid"])


def _imbalance(quote):
    return (quote["bid_size"] - quote["ask_size"]) / (quote["bid_size"] + quote["ask_size"])


def features(books, times, side):
    """Use only the two visible books, with explicit flags for absent historical prices."""
    times, side = np.asarray(times), np.asarray(side)
    if times.ndim != 1 or (times.size and times.dtype.kind not in "iu"):
        raise ValueError("expected one-dimensional decision times in microseconds")
    times = times.astype(np.int64, copy=False)
    if side.ndim == 0:
        side = np.broadcast_to(side, times.shape)
    if side.shape != times.shape or not np.all((side == 1) | (side == -1)):
        raise ValueError("expected one buy or sell direction per decision")
    target, leader = _observed(books)
    hl, valid = target.asof(times, MAX_AGE)
    bn, fresh = leader.asof(times, MAX_AGE)
    if not (valid & fresh).all():
        raise ValueError("missing or stale quote at decision")
    dollars = np.where(side > 0, hl["ask"] * hl["ask_size"], hl["bid"] * hl["bid_size"])
    earlier = times - 1_000 * US_PER_MS
    history = np.column_stack((
        delta_bps((bn["bid"] + bn["ask"]) / 2, visible_mid(leader, earlier)),
        delta_bps((hl["bid"] + hl["ask"]) / 2, visible_mid(target, earlier)),
        _basis(target, leader, times),
    ))
    missing = ~np.isfinite(history)
    matrix = np.column_stack((
        _spread(hl), np.log1p(dollars), side * _imbalance(hl), side * _imbalance(bn),
        (times - hl["venue"]) / US_PER_MS, (times - bn["venue"]) / US_PER_MS,
        side[:, None] * np.where(missing, 0, history), missing,
    ))
    if not np.isfinite(matrix).all():
        raise ValueError("invalid TSLA predictors")
    return matrix


def probes(books, start, stop):
    """One opportunity per second after a full minute of history, before position checks."""
    times = np.arange(start + HISTORY, stop, PROBE_MS * US_PER_MS, dtype=np.int64)
    target, leader = _observed(books)
    hl, valid = target.asof(times, MAX_AGE)
    gap = _basis(target, leader, times)
    # event_basis requires fresh quotes from both venues at the decision.
    usable = valid & np.isfinite(gap)
    take = usable & (np.abs(gap) > SCREEN_BPS) & (_spread(hl) <= SPREAD_CAP_BPS)
    forecast = gap[take]
    return Signals(times[take], np.sign(forecast).astype(np.int8), forecast,
                   np.ones(len(forecast), dtype=bool), len(times), int(usable.sum()))
