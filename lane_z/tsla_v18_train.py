"""Generate paired order-action values on pre-September TSLA archives, paper only."""

import argparse
from collections import Counter
from functools import partial
from pathlib import Path

import numpy as np

from .data import US_PER_HOUR
from .tsla_cadence import window_bounds
from .tsla_execution import SYMBOL
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_replay import LocalQuotes
from .tsla_v11_clock import resolve
from .tsla_v13 import save
from .tsla_v13_order import TimedBook
from .tsla_v15 import observe
from .tsla_v16 import evaluate_cases
from .tsla_v16_replay import reported
from .tsla_v17_signal import features
from .tsla_v18_branches import differences, outcomes
from .tsla_v18_data import TRAIN, PINS, market
from .tsla_v18_value import describe, fit


def inputs(data, day, capture):
    rows, _, prints, _, _ = data
    _, start, stop, _ = window_bounds(day, "regular")
    local = LocalQuotes(observe(rows[SYMBOL], capture, start))
    grid, matrix, _ = features(local.book, prints, start, stop, capture.clocks[SYMBOL].median_age)
    return local, start, stop, grid, matrix


def baseline(data, local, start, stop, root, download):
    """Regenerate decision snapshots on each clock retry. Keep only the final pass."""
    _, states, prints, blocks, source = data
    checks = []
    for _ in range(10):
        samples = []
        cases = {"v16": (500, {}, {"samples": samples})}
        paths, _, failures = evaluate_cases(states, prints, blocks, local, start, stop, cases, ())
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    book = TimedBook(states, prints, blocks, outbound_ms=500)
    return samples, book, dict(clock_checks=checks, interval_failures=[r["failure"] for r in paths["v16"]])


def examples(samples, book, local, stop, grid, matrix):
    """Keep only complete five-way comparisons, including decisions with no trades."""
    market_rows = dict(zip(grid.tolist(), matrix, strict=True))
    times, x, y, incomplete = [], [], [], Counter()
    for t, bid, ask, inventory, live in samples:
        row = describe(market_rows[t], t, bid, ask, inventory, reported(live))
        boundary = min(stop, (t // US_PER_HOUR + 1) * US_PER_HOUR)
        values, failed = outcomes(book, local, t, boundary, inventory, live)
        if failed:
            incomplete.update(set(failed.values()))
            continue
        times.append(t)
        x.append(row)
        y.append(differences(values))
    if not times:
        raise ValueError("no complete comparisons")
    return times, np.stack(x), np.asarray(y), dict(sorted(incomplete.items()))


def training_day(day, root, capture, download):
    if day not in TRAIN:
        raise ValueError("unexpected training day")
    data = market(root, day, capture)
    local, start, stop, grid, matrix = inputs(data, day, capture)
    samples, book, info = baseline(data, local, start, stop, root, download)
    _, x, y, reasons = examples(samples, book, local, stop, grid, matrix)
    info.update(checks=len(samples), complete=len(x), omitted=len(samples)-len(x), reasons=reasons,
                different=int(np.count_nonzero(np.any(y[:, :, 0] != y[:, :, 1], axis=1))))
    print(day, len(x), "complete pairs", flush=True)
    return info, x, y


def train(root, workers, download):
    capture = recordings(root)[MEDIAN]
    worker = partial(training_day, root=root, capture=capture, download=download)
    rows = parallel(worker, TRAIN, workers)
    model = fit(np.concatenate([v[1] for v in rows.values()]), np.concatenate([v[2] for v in rows.values()]))
    return dict(mode="paper_only_archive_replay", version=18, symbol="xyz:TSLA", recording=MEDIAN,
                floor_us=capture.clocks[SYMBOL].median_age,
                training_pins={k: PINS[k] for k in ("fine", "execution_only", "snapshots")},
                days={d: v[0] for d, v in rows.items()}, model=model)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 8), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public clock evidence only")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused path")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    print(save(args.output, train(args.root, args.workers, args.download)))


if __name__ == "__main__":
    main()
