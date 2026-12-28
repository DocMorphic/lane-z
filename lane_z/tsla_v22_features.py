"""Receipt-time changes at the TSLA touch, mirrored like the V17 market features."""

import numpy as np

from .data import BPS
from .tsla_events import MAX_AGE
from .tsla_v15_schedule import SECOND


WINDOWS = (1, 5)
FIELDS = ("ofi", "revision_rate", "revision_imbalance", "own_move_bps", "opposite_move_bps",
          "own_log_size_change", "opposite_log_size_change", "spread_change_bps")
NAMES = tuple(f"{name}_{seconds}s" for seconds in WINDOWS for name in FIELDS)


def _prefix(book):
    """One visible state per receipt. Count broken transitions to reject incomplete windows."""
    clock = book.clock
    if (not np.array_equal(clock, book.rows["receive"]) or np.any(np.diff(clock) < 0)
            or np.any(book.rows["venue"] > clock)):
        raise ValueError("expected an observed book in receipt order")
    times = clock[np.r_[clock[1:] != clock[:-1], True]]
    q, valid = book.asof(times, MAX_AGE)
    good = valid[1:] & valid[:-1] & (times[1:] - q["venue"][:-1] <= MAX_AGE)
    before, after = q[:-1][good], q[1:][good]

    def flow(touch, sign):
        step = sign * (after[touch] - before[touch])
        size = touch + "_size"
        # An improved price adds its queue. A retreat removes the old queue.
        return np.where(step >= 0, after[size], 0.) - np.where(step <= 0, before[size], 0.)

    bid, ask = flow("bid", 1), flow("ask", -1)
    depth = (before["bid_size"] + before["ask_size"] + after["bid_size"] + after["ask_size"]) / 2
    revised = (bid != 0) | (ask != 0)
    prefix = np.zeros((len(q), 4))
    prefix[1:, 0] = ~good
    prefix[np.flatnonzero(good) + 1, 1:] = np.column_stack(((bid - ask) / depth, revised, np.sign(bid - ask)))
    np.cumsum(prefix, axis=0, out=prefix)
    return times, prefix


def _spread(rows):
    return 2 * BPS * (rows["ask"] - rows["bid"]) / (rows["ask"] + rows["bid"])


def extra(book, grid):
    """Return [decision, bid/ask, feature] on (t-window, t], zeroing incomplete windows.

    OFI sums depth-normalized changes. Revision rate counts changed receipts per
    second. Imbalance gives each revision one vote by net flow sign, including
    ties as zero. Buy pressure and rising prices are positive on the ask row.
    Displayed log size changes retain their sign on either side.
    """
    grid = np.asarray(grid, dtype=np.int64)
    result = np.zeros((len(grid), 2, len(NAMES)))
    times, prefix = _prefix(book)
    now, valid = book.asof(grid, MAX_AGE)
    right = np.maximum(0, np.searchsorted(times, grid, side="right") - 1)
    for i, seconds in enumerate(WINDOWS):
        start = grid - seconds * SECOND
        past, available = book.asof(start, MAX_AGE)
        left = np.maximum(0, np.searchsorted(times, start, side="right") - 1)
        changes = prefix[right] - prefix[left]
        use = valid & available & (changes[:, 0] == 0)
        _, ofi, count, votes = changes[use].T
        imbalance = votes / np.maximum(count, 1)
        a, b = past[use], now[use]
        spread = _spread(b) - _spread(a)

        def move(touch):
            return (b[touch] - a[touch]) * BPS / a[touch]

        bid, ask = move("bid"), move("ask")
        db = np.log(b["bid_size"]) - np.log(a["bid_size"])
        da = np.log(b["ask_size"]) - np.log(a["ask_size"])
        cols = slice(i * len(FIELDS), (i + 1) * len(FIELDS))
        result[use, 0, cols] = np.column_stack((-ofi, count / seconds, -imbalance, -bid, -ask, db, da, spread))
        result[use, 1, cols] = np.column_stack((ofi, count / seconds, imbalance, ask, bid, da, db, spread))
    return result
