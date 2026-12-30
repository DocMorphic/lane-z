"""Fit historical TSLA price and displayed-size changes on the April book alone."""

import argparse
from functools import partial
from pathlib import Path

import numpy as np

from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v9 import parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest
from .tsla_v13 import save
from .tsla_v18_train import inputs
from .tsla_v19 import verified_clock
from .tsla_v21 import DELAY_MS, DIGEST as V21_DIGEST, MODEL as V21_MODEL
from .tsla_v21_data import TRAIN, market
from .tsla_v21_train import setup
from .tsla_v22_model import CLIP, PENALTY, _batches, _standardize, _stats
from .tsla_v22_train import NAMES as SHORT, observed
from .tsla_v23_features import NAMES as LONG, extra
from .tsla_v23_labels import HORIZONS, outcomes


FOLDER = REPORTS / "tsla-v23"
APRIL, ORDERS = TRAIN[:9], TRAIN[9:]
NAMES = (*SHORT, *LONG, "own_log_size")
COLUMNS = ("price_bps", "log_size_ratio")
CAPS = (100., 8.)
MIRROR = np.array([[-1., 1.], [1., 1.]])  # Only the bid price move changes sign.


def features(local, grid, matrix):
    _, short = observed(local, grid, matrix)
    current, ok = local.book.asof(grid, MAX_AGE)
    if not ok.all():
        raise ValueError("unavailable received quotes")
    own = np.log(np.column_stack((current["bid_size"], current["ask_size"])))
    return np.concatenate((short, extra(local.book, grid), own[:, :, None]), axis=2)


def _fit(x, y):
    if not len(x) or y.shape != (len(x), 2, 2) or not np.isfinite(y).all():
        raise ValueError("invalid liquidity targets")
    center, scale, ignored = _stats(x)
    gram = np.zeros((x.shape[2]+1, x.shape[2]+1))
    cross = np.zeros((len(gram), 2))
    for batch, values in _batches(x):
        z = _standardize(values, center, scale, ignored)
        a = np.column_stack((np.ones(len(z)), z))
        labels = (y[batch] * MIRROR).reshape(-1, 2)
        gram += a.T @ a
        cross += a.T @ np.clip(labels, -np.asarray(CAPS), CAPS)
    gram[1:, 1:] += 2 * len(x) * PENALTY * np.eye(x.shape[2])
    weights = np.linalg.solve(gram, cross)
    return dict(pairs=len(x), center=center.tolist(), scale=scale.tolist(), ignored=ignored.tolist(),
                intercept=weights[0].tolist(), slopes=weights[1:].tolist())


def _predict(model, x):
    center, scale = np.asarray(model["center"]), np.asarray(model["scale"])
    ignored, slopes = np.asarray(model["ignored"]), np.asarray(model["slopes"])
    if x.shape[2] != len(center) or np.any(scale <= 0):
        raise ValueError("changed liquidity feature count or scale")
    result = np.empty((len(x), 2, 2))
    for batch, values in _batches(x):
        z = _standardize(values, center, scale, ignored)
        result[batch] = (z @ slopes + model["intercept"]).reshape(-1, 2, 2) * MIRROR
    if not np.isfinite(result).all():
        raise ValueError("nonfinite liquidity prediction")
    return result


def estimate(x, y, valid):
    if (x.ndim != 3 or x.shape[1:] != (2, len(NAMES)) or valid.shape != (len(x), len(HORIZONS))
            or valid.dtype.kind != "b" or y.shape != (len(x), 2, len(HORIZONS), 2)):
        raise ValueError("expected aligned liquidity examples")
    models = []
    for i, mask in enumerate(valid.T):
        rows, actual = x[mask], y[mask, :, i]
        models.append(dict(full=_fit(rows, actual), simple=_fit(rows[:, :, -1:], actual)))
    return dict(features=NAMES, columns=COLUMNS, horizons=HORIZONS, cap=CAPS, clip=CLIP, penalty=PENALTY,
                models=models)


def predict(fitted, x, *, simple=False):
    if (tuple(fitted["features"]) != NAMES or tuple(fitted["columns"]) != COLUMNS
            or tuple(fitted["horizons"]) != HORIZONS or len(fitted["models"]) != len(HORIZONS)
            or fitted["clip"] != CLIP or x.shape[1:] != (2, len(NAMES))):
        raise ValueError("unexpected liquidity inputs or targets")
    rows = x[:, :, -1:] if simple else x
    return np.stack([_predict(m["simple" if simple else "full"], rows) for m in fitted["models"]], axis=2)


def verified_day(root, capture, day, reference):
    data = market(root, day, capture)
    info = reference[day]
    blocks = verified_clock(data[3], info["clock_checks"])
    if _digest(blocks) != info["clock_sha256"]:
        raise ValueError("unexpected V21 training clock")
    return data, blocks, inputs(data, day, capture)


def training_day(day, root, capture, reference):
    data, blocks, (local, _, stop, grid, matrix) = verified_day(root, capture, day, reference)
    x = features(local, grid, matrix)
    y, valid = outcomes(grid, data[1], blocks, stop)
    audit = dict(eligible=len(grid), known=valid.sum(axis=0).tolist(), clock_sha256=_digest(blocks))
    print(day, audit["known"], flush=True)
    return x, y, valid, audit


def study(root, output, workers):
    capture, _, base = setup(root)
    previous = frozen(V21_MODEL, V21_DIGEST)
    if (tuple(previous["days"]) != TRAIN or previous["floor_us"] != base["floor_us"]
            or max(APRIL) >= min(ORDERS) or any(not d.startswith("2026-04-") for d in APRIL)):
        raise ValueError("unexpected liquidity training calendar")
    worker = partial(training_day, root=root, capture=capture, reference=previous["daily"])
    days = parallel(worker, APRIL, workers)
    fitted = estimate(*(np.concatenate([row[i] for row in days.values()]) for i in range(3)))
    report = dict(mode="paper_only_archive_training", version=23, symbol=SYMBOL,
                  days=APRIL, daily={d: row[3] for d, row in days.items()}, v21_model_sha256=V21_DIGEST,
                  delay_ms=DELAY_MS, floor_us=base["floor_us"], **fitted)
    output.parent.mkdir(exist_ok=True, parents=True)
    print("liquidity sha256", save(output, report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    study(args.root, args.output, args.workers)


if __name__ == "__main__":
    main()
