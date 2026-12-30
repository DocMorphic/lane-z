"""Longer receipt-time windows for the mirrored TSLA bid and ask features."""

import numpy as np

from .data import BPS
from .tsla_events import MAX_AGE
from .tsla_v15_schedule import SECOND
from .tsla_v22_features import _prefix, _spread


WINDOWS = (30, 60, 120)
FIELDS = ("ofi", "own_log_size_ratio", "opposite_log_size_ratio", "trend_bps",
          "variation_bps", "mean_spread_bps", "revision_rate", "valid_share")
NAMES = tuple(f"{name}_{seconds}s" for seconds in WINDOWS for name in FIELDS)


def _samples(book, times):
    """Keep receipt-level flow and revisions, sampling the displayed book once per second."""
    clock, events = _prefix(book)
    receipts = events[np.maximum(0, np.searchsorted(clock, times, side="right") - 1)]
    rows, valid = book.asof(times, MAX_AGE)
    quotes = rows[valid]
    samples = np.zeros((len(times), 6))
    samples[valid, :4] = np.column_stack((np.ones(len(quotes)), quotes["bid_size"],
                                          quotes["ask_size"], _spread(quotes)))
    # Even two fresh endpoints can straddle a stale or crossed subsecond receipt.
    continuous = valid[1:] & valid[:-1] & (np.diff(receipts[:, 0]) == 0)
    mid = np.zeros(len(times))
    mid[valid] = (quotes["bid"] + quotes["ask"]) / 2
    change = np.diff(mid)[continuous] * BPS / mid[:-1][continuous]
    samples[np.flatnonzero(continuous) + 1, 4:] = np.column_stack((change, np.abs(change)))
    return receipts, samples


def extra(book, grid):
    """Return [decision, bid/ask, feature] for trailing (t-window, t] windows.

    Sum V22 depth-normalized flow and count changed receipts per second. Size
    ratios compare the current touch to its own mean over valid seconds. Trend
    and variation sum signed and absolute one-second midpoint changes in bp.
    Buy pressure and rising prices are positive on the ask row. Missing seconds
    add no observations. A stale decision retains only the valid fraction.
    """
    grid = np.asarray(grid)
    if grid.ndim != 1 or (grid.size and (grid.dtype.kind not in "iu" or np.any(grid % SECOND))):
        raise ValueError("expected whole-second decision timestamps in microseconds")
    result = np.zeros((len(grid), 2, len(NAMES)))
    if not len(grid):
        return result
    start = int(grid.min()) - max(WINDOWS) * SECOND
    times = np.arange(start, int(grid.max()) + 1, SECOND, dtype=np.int64)
    receipts, samples = _samples(book, times)
    totals = np.cumsum(samples, axis=0)
    right = (grid.astype(np.int64) - start) // SECOND
    valid = samples[right, 0] > 0
    now = right[valid]
    for i, seconds in enumerate(WINDOWS):
        window = totals[right] - totals[right - seconds]
        count, bid, ask, spread, trend, variation = window[valid].T
        db = np.log(samples[now, 1] / (bid / count))
        da = np.log(samples[now, 2] / (ask / count))
        ofi, revised = (receipts[now, 1:3] - receipts[now - seconds, 1:3]).T
        shared = variation, spread / count, revised / seconds
        cols = slice(i * len(FIELDS), (i + 1) * len(FIELDS) - 1)
        result[valid, 0, cols] = np.column_stack((-ofi, db, da, -trend, *shared))
        result[valid, 1, cols] = np.column_stack((ofi, da, db, trend, *shared))
        result[:, :, cols.stop] = window[:, :1] / seconds
    return result
