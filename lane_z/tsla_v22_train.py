"""Forecast the displayed TSLA bid and ask before and after a delayed paper order arrives."""

import argparse
from functools import partial
from pathlib import Path

import numpy as np

from .data import BPS
from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v9 import parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest
from .tsla_v13 import save
from .tsla_v17_signal import NAMES as MARKET
from .tsla_v18_train import inputs
from .tsla_v19 import verified_clock
from .tsla_v21 import DELAY_MS, DIGEST as V21_DIGEST, MODEL as V21_MODEL
from .tsla_v21_data import TRAIN, market
from .tsla_v21_train import setup
from .tsla_v22_features import NAMES as EXTRA, extra
from .tsla_v22_labels import outcomes
from .tsla_v22_model import fit, predict


FOLDER = REPORTS / "tsla-v22"
NAMES = (*MARKET, *EXTRA)
MIRROR = np.array([[-1.], [1.]])  # Bid declines and ask advances are positive in model space.
QUANTILE = .9


def observed(local, grid, matrix):
    """Only received observations. Do not mask decisions by future execution coverage."""
    current, ok = local.book.asof(grid, MAX_AGE)
    if not ok.all():
        raise ValueError("unavailable price on eligible grid")
    quotes = np.column_stack((current["bid"], current["ask"]))
    x = np.concatenate((matrix, extra(local.book, grid)), axis=2)
    if x.shape != (len(grid), 2, len(NAMES)):
        raise ValueError("unexpected quote feature dimensions")
    return quotes, x


def changes(received, prices):
    """Return ordinary signed bp [second, side, horizon], with a common known denominator."""
    delta = np.stack((prices[:, 0] - received, prices[:, 1] - prices[:, 0]), axis=-1)
    return delta * (BPS / received.mean(axis=1))[:, None, None]


def forecast(fitted, x):
    if tuple(fitted["features"]) != NAMES:
        raise ValueError("unexpected movement features")
    return predict(fitted["model"], x) * MIRROR


def signals(prediction, quotes, threshold):
    """Trigger only on a common move that remains ahead of us after the outbound delay."""
    if (prediction.shape != (len(quotes), 2, 2) or quotes.shape != (len(quotes), 2)
            or not np.isfinite(prediction).all() or not np.isfinite(quotes).all()
            or np.any(quotes[:, 0] <= 0) or np.any(quotes[:, 0] >= quotes[:, 1])
            or not np.isfinite(threshold) or threshold < 0):
        raise ValueError("invalid forecast inputs")
    post = prediction[:, :, 1]
    midpoint = post.mean(axis=1)
    direction = np.sign(midpoint)
    tick = .01 * BPS / quotes.mean(axis=1)
    aligned = ((post * direction[:, None] >= tick[:, None]) &
               (prediction.sum(axis=2) * direction[:, None] > 0)).all(axis=1)
    return np.where(aligned & (np.abs(midpoint) >= threshold), direction, 0).astype(np.int8)


def training_day(day, root, capture, reference):
    data = market(root, day, capture)
    checks = reference[day]
    blocks = verified_clock(data[3], checks["clock_checks"])
    if _digest(blocks) != checks["clock_sha256"]:
        raise ValueError("V21 training clock mismatch")
    local, _, stop, grid, matrix = inputs(data, day, capture)
    quotes, x = observed(local, grid, matrix)
    _, prices, valid = outcomes(grid, data[1], blocks, stop)
    y = changes(quotes[valid], prices[valid]) * MIRROR
    info = dict(eligible=len(grid), known=len(y), clock_sha256=checks["clock_sha256"])
    print(day, len(y), "marked seconds", flush=True)
    return x[valid], y, info


def study(root, output, workers):
    capture, _, base = setup(root)
    previous = frozen(V21_MODEL, V21_DIGEST)
    if tuple(previous["days"]) != TRAIN or previous["floor_us"] != base["floor_us"]:
        raise ValueError("unexpected training inputs")
    worker = partial(training_day, root=root, capture=capture, reference=previous["daily"])
    days = parallel(worker, TRAIN, workers)
    x = np.concatenate([features for features, _, _ in days.values()])
    y = np.concatenate([labels for _, labels, _ in days.values()])
    model = fit(x, y)
    fitted = dict(mode="paper_only_archive_training", version=22, symbol=SYMBOL, features=NAMES,
                  days=TRAIN, daily={d: row[2] for d, row in days.items()}, v21_model_sha256=V21_DIGEST,
                  delay_ms=DELAY_MS, floor_us=base["floor_us"], horizon_seconds=5,
                  quantile=QUANTILE, model=model)
    move = forecast(fitted, x)[:, :, 1].mean(axis=1)
    fitted["threshold_bps"] = float(np.quantile(np.abs(move), QUANTILE))
    output.mkdir(parents=True, exist_ok=False)
    print("model sha256", save(output / "model.json", fitted))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output path")
    study(args.root, args.output_dir, args.workers)


if __name__ == "__main__":
    main()
