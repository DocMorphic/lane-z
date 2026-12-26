"""Fit the TSLA maker risk model only on the four early best-quote and trade archives."""

import argparse
from pathlib import Path

import numpy as np

from .tsla_cadence import window_bounds
from .tsla_execution import SYMBOL
from .tsla_v5_data import EARLY, equity_day
from .tsla_v6 import REPORTS, TRAINING, TRAINING_SHA256
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN
from .tsla_v11 import frozen
from .tsla_v13 import PRIOR, save
from .tsla_v15 import observe
from .tsla_v17_signal import features, fit, labels


def train(root):
    capture = recordings(root)[MEDIAN]
    if capture.audit != frozen(REPORTS / "tsla-v11-regular.json", PRIOR["regular"])["recording"]:
        raise ValueError("unexpected delivery recording")
    expected = frozen(TRAINING, TRAINING_SHA256)["by_day"]
    floor = capture.clocks[SYMBOL].median_age
    samples, outcomes, days = [], [], {}
    for day in EARLY:
        rows, states, prints, hashes = equity_day(root, day, SYMBOL)
        if hashes != expected[day]["sha256"]:
            raise ValueError(f"{day} training market inputs changed")
        _, start, stop, _ = window_bounds(day, "regular")
        book = observe(rows[SYMBOL], capture, start)
        grid, matrix, prices = features(book, prints, start, stop, floor)
        y = labels(grid, prices, prints, states)
        samples.append(matrix)
        outcomes.append(y)
        days[day] = dict(seconds=len(grid), unknown=int((y[:, 0] < 0).sum()), events=int((y == 1).sum()))
    model = fit(np.concatenate(samples), np.concatenate(outcomes))
    return dict(mode="paper_only_archive_replay", version=17, symbol="xyz:TSLA", days=days,
                training_sha256=TRAINING_SHA256, recording=MEDIAN, floor_us=floor, model=model)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused path")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    print(save(args.output, train(args.root)))


if __name__ == "__main__":
    main()
