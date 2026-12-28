"""Estimate each side's incremental USDC value against a one-check pull."""

import numpy as np

from .data import BPS
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import SIDES, SIZE, TOLERANCE, targets, widen_target
from .tsla_v17_signal import NAMES as MARKET


NAMES = (*MARKET, "signed_inventory", "abs_inventory", "target_distance", "live", "remaining",
         "age", "live_distance", "retain_normal", "retain_wide", "other_live", "other_remaining",
         "inventory_activity", "inventory_move", "priority_activity", "priority_pressure")
PENALTY = .01


def describe(market, t, bid, ask, inventory, known):
    """Use only received observations and confirmed price, lots and acceptance time."""
    mid = (bid + ask) / 2
    normal = targets(bid, ask, inventory)
    rows = []
    for side, x in zip(SIDES, market, strict=True):
        target = normal[side]
        wider = normal.copy()
        widen_target(wider, mid, side)
        signed = side * inventory / SIZE
        active = side in known
        price, remaining, placed = known.get(side, (mid, 0, t))
        age = min(30, (t - placed) / SECOND)
        if age < 0:
            raise ValueError("future order")
        retained = active and abs(price - target) * BPS <= TOLERANCE * mid + 1e-8
        wide = active and abs(price - wider[side]) * BPS <= TOLERANCE * mid + 1e-8
        other = known[-side][1] / SIZE if -side in known else 0
        distance = min(25, max(-25, side * (mid - price) * BPS / mid))
        activity, move, pressure = (x[MARKET.index(k)] for k in ("log_volume_5s", "move_1s", "queue_pressure"))
        rows.append((*x, signed, abs(signed), side * (mid - target) * BPS / mid, active, remaining / SIZE,
                     age, distance, retained, wide, -side in known, other, signed * activity, signed * move,
                     retained * activity, retained * pressure))
    return np.asarray(rows, dtype=float)


def fit(x, y, *, names=NAMES):
    """Both price alternatives share identical rows and the same ridge penalty."""
    if (x.ndim != 3 or x.shape[1:] != (2, len(names)) or y.shape != (len(x), 2, 2)
            or not len(x) or not np.isfinite(x).all() or not np.isfinite(y).all()):
        raise ValueError("expected finite paired samples")
    x, y = x.reshape(-1, len(names)), y.reshape(-1, 2)
    center, scale, intercept = x.mean(axis=0), x.std(axis=0), y.mean(axis=0)
    scale[scale < 1e-10] = 1
    z = (x - center) / scale
    slopes = np.linalg.solve(z.T @ z + PENALTY * len(z) * np.eye(z.shape[1]), z.T @ (y - intercept))
    return dict(features=list(names), columns=["normal_usd", "wider_usd"], pairs=len(x)//2,
                penalty=PENALTY, center=center.tolist(), scale=scale.tolist(),
                intercept=intercept.tolist(), slopes=slopes.tolist())


def select(values):
    """Keep normal quotes on ties. Both sides remain quoted even if both estimates are negative."""
    bid, ask = values[:, 1] - values[:, 0]
    if bid > max(0, ask):
        return (1,)
    if ask > max(0, bid):
        return (-1,)
    return ()


class Policy:
    features = NAMES

    def __init__(self, model, grid, matrix, record=False):
        if tuple(model["features"]) != self.features or model["columns"] != ["normal_usd", "wider_usd"]:
            raise ValueError("unexpected quote model")
        self.market = dict(zip(grid.tolist(), matrix, strict=True))
        self.center = np.array(model["center"])
        self.scale = np.array(model["scale"])
        self.intercept = np.array(model["intercept"])
        self.slopes = np.array(model["slopes"])
        self.log = {} if record else None

    def predict(self, x):
        return ((x - self.center) / self.scale) @ self.slopes + self.intercept

    def __call__(self, t, bid, ask, inventory, known):
        x = describe(self.market[t], t, bid, ask, inventory, known)
        values = self.predict(x)
        sides = select(values)
        if self.log is not None:
            self.log[t] = [inventory, *values.ravel().tolist(), sides[0] if sides else 0]
        return sides
