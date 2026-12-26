"""Receipt-time TSLA danger scores and a separate, retrospective market event label."""

from bisect import bisect_right
from operator import attrgetter

import numpy as np

from .data import BPS, US_PER_HOUR
from .replay import SPREAD_CAP_BPS
from .tsla_events import MAX_AGE
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import GUARD, RESERVE, SIDES, targets as flat_prices

VENUE = attrgetter("venue")
NAMES = ("spread_bps", "age_seconds", "log_depth", "queue_pressure",
         "move_1s", "abs_1s", "move_3s", "abs_3s", "move_8s", "abs_8s",
         "pressure_1s", "log_volume_1s", "pressure_5s", "log_volume_5s")
RIDGE = 10.0


def features(book, prints, start, stop, floor_us):
    """Rows are whole seconds. Columns for bid and ask share a mirrored risk model."""
    if floor_us < 0:
        raise ValueError("negative receipt floor")
    grid = np.arange(start, stop, SECOND, dtype=np.int64)
    rows, ok = book.asof(grid, MAX_AGE)
    phase = grid % US_PER_HOUR
    ok &= (phase >= GUARD) & (phase < US_PER_HOUR - RESERVE) & (grid < stop - RESERVE)
    ok &= (rows["ask"] - rows["bid"]) * BPS <= SPREAD_CAP_BPS * (rows["ask"] + rows["bid"]) / 2 + 1e-8
    grid, rows = grid[ok], rows[ok]
    mid = (rows["bid"] + rows["ask"]) / 2
    depth = rows["bid_size"] + rows["ask_size"]
    # A rising market or net buying threatens the ask. Reverse the sign for bids.
    values = [((rows["ask"] - rows["bid"]) * BPS / mid, False),
              ((grid - rows["venue"]) / SECOND, False), (np.log1p(depth), False),
              ((rows["bid_size"] - rows["ask_size"]) / depth, True)]
    for lag in (1, 3, 8):
        past, valid = book.asof(grid - lag * SECOND, MAX_AGE)
        ref = np.where(valid, (past["bid"] + past["ask"]) / 2, mid)
        change = np.clip((mid - ref) * BPS / ref, -25, 25)
        values.extend([(change, True), (np.abs(change), False)])

    # Sort by effective delivery, never by venue time for a decision.
    received = np.array([max(p.receipt, p.venue + floor_us) for p in prints], dtype=np.int64)
    order = np.argsort(received, kind="stable")
    received = received[order]
    lots = np.array([p.side * p.lots for p in prints], dtype=np.int64)[order]
    signed = np.r_[0, np.cumsum(lots)]
    volume = np.r_[0, np.cumsum(np.abs(lots))]
    right = np.searchsorted(received, grid, side="right")
    for lag in (1, 5):
        left = np.searchsorted(received, grid - lag * SECOND, side="right")
        total = volume[right] - volume[left]
        pressure = (signed[right] - signed[left]) / np.maximum(total, 1)
        values.extend([(pressure, True), (np.log1p(total), False)])
    matrix = np.stack([np.column_stack([-side * v if directional else v for v, directional in values])
                       for side in SIDES], axis=1)
    prices = np.empty((len(grid), len(SIDES)))
    for i, (bid, ask) in enumerate(zip(rows["bid"], rows["ask"], strict=True)):
        target = flat_prices(float(bid), float(ask), 0)
        prices[i] = target[1], target[-1]
    return grid, matrix, prices


def labels(grid, targets, prints, states):
    """Measure trade-through followed by an adverse 5s midpoint. No claim of a fill."""
    result = np.full((len(grid), 2), -1, dtype=np.int8)
    for i, t in enumerate(grid.tolist()):
        horizon = t + 5 * SECOND
        idx = bisect_right(states, horizon, key=VENUE) - 1
        if idx < 0 or horizon > states[-1].venue:
            continue
        state = states[idx]
        if (horizon - state.venue > MAX_AGE or not state.bids or not state.asks
                or not 0 < state.bids[0][0] < state.asks[0][0]):
            continue
        mid = round((state.bids[0][0] + state.asks[0][0]) / 2, 3)
        bid, ask = targets[i]
        result[i] = 0
        if bid <= mid <= ask:
            continue
        lo = bisect_right(prints, t + SECOND // 2, key=VENUE)
        hi = bisect_right(prints, t + 5 * SECOND // 2, lo=lo, key=VENUE)
        if mid < bid:
            result[i, 0] = any(p.side == -1 and p.price < bid for p in prints[lo:hi])
        elif mid > ask:
            result[i, 1] = any(p.side == 1 and p.price > ask for p in prints[lo:hi])
    return result


def _probability(scores):
    return 1 / (1 + np.exp(-np.clip(scores, -40, 40)))


def predict(model, matrix):
    if tuple(model["features"]) != NAMES or matrix.shape[1:] != (2, len(NAMES)):
        raise ValueError("changed model inputs")
    x = (matrix - model["center"]) / model["scale"]
    return _probability(x @ np.asarray(model["slopes"]) + model["intercept"])


def fit(matrix, outcomes):
    """Newton fit with ridge slopes and an unpenalized intercept, using known pairs only."""
    use = (outcomes >= 0).all(axis=1)
    x, y = matrix[use].reshape(-1, len(NAMES)), outcomes[use].ravel()
    if not len(y) or set(np.unique(y)) != {0, 1} or not np.isfinite(x).all():
        raise ValueError("need finite examples from both classes")
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-10] = 1
    x = np.column_stack([np.ones(len(x)), (x - center) / scale])
    penalty = np.diag([0.] + [RIDGE] * len(NAMES))
    beta = np.zeros(x.shape[1])
    beta[0] = np.log(y.mean() / (1 - y.mean()))
    for _ in range(50):
        p = _probability(x @ beta)
        gradient = x.T @ (p - y) + penalty @ beta
        hessian = (x.T * (p * (1 - p))) @ x + penalty
        delta = np.linalg.solve(hessian, gradient)
        beta -= delta
        if np.max(np.abs(delta)) < 1e-9:
            break
    else:
        raise ValueError("logistic fit did not converge")
    model = dict(features=list(NAMES), center=center.tolist(), scale=scale.tolist(),
                 slopes=beta[1:].tolist(), intercept=float(beta[0]), penalty=RIDGE,
                 known_seconds=int(use.sum()), events=int(y.sum()), event_rate=float(y.mean()))
    model["threshold"] = float(np.quantile(predict(model, matrix[use]).max(axis=1), .90))
    return model


def warnings(grid, probabilities, threshold):
    """Return only the side to protect at each qualifying instant. Ties stay neutral."""
    bid, ask = probabilities.T
    alert = (bid != ask) & (np.maximum(bid, ask) >= threshold)
    return dict(zip(grid[alert].tolist(), np.where(bid[alert] > ask[alert], 1, -1).tolist(), strict=True))


def audit(grid, decisions, outcomes):
    """Score only after predictions are fixed. Unknown labels never suppress a quote."""
    sides = np.array([decisions.get(t, 0) for t in grid.tolist()])
    known = (outcomes >= 0).all(axis=1)
    chosen = (sides != 0) & known
    selected = outcomes[chosen]
    index = (sides[chosen] < 0).astype(int)
    return dict(seconds=len(grid), unknown=int((~known).sum()), warnings=len(decisions),
                known_warnings=len(index), warned_events=int(selected[np.arange(len(index)), index].sum()),
                opposite_events=int(selected[np.arange(len(index)), 1-index].sum()),
                quiet_events=int(outcomes[(sides == 0) & known].sum()))
