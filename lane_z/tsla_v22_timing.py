"""Supplemental offline audit of fills before a favorable observed best-price revision."""

import argparse
from bisect import bisect_right
from collections import Counter
from functools import partial
from operator import attrgetter
from pathlib import Path

import numpy as np

from .tsla_events import MAX_AGE
from .tsla_v9 import parallel
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import read_ledger
from .tsla_v15_schedule import SECOND
from .tsla_v18_train import inputs
from .tsla_v20 import history
from .tsla_v21_labels import _index
from .tsla_v21_train import setup
from .tsla_v22 import DAYS, DIGEST, FOLDER, MAIN, MODEL, forecast, observed, signals
from .tsla_v22_labels import _top


VENUE = attrgetter("venue")
REPLAY = "986c14944821c94e0c69ab7b3d5c4da3f45b23d863de408e5460b7f76cccb33e"


def first_move(states, order):
    """First observed higher bid or lower ask than our price, through arrival plus 5 s.

    This compares the original market path against a simulated limit price. A
    book gap before a move precludes establishing the first timestamp.
    """
    placed, side = order["placed"], order["side"]
    horizon = placed + 5 * SECOND
    j = bisect_right(states, placed, key=VENUE)
    if not j or placed - states[j - 1].venue > MAX_AGE:
        return "missing", None
    prior = states[j - 1].venue
    while True:
        state = states[j - 1]
        bid, ask = _top(state)
        if not 0 < bid < ask or state.venue - prior > MAX_AGE:
            return "missing", None
        touch = bid if side == 1 else ask
        if side * (touch - order["price"]) > 0:
            return ("already_past", None) if state.venue <= placed else ("moved", state.venue)
        prior = state.venue
        if j == len(states) or states[j].venue > horizon:
            if horizon > states[-1].venue or horizon - prior > MAX_AGE:
                return "missing", None
            return "no_move", None
        # The last state of each timestamp is the observable book for this comparison.
        j = bisect_right(states, states[j].venue, lo=j, key=VENUE)


def timing(paths, joins, states):
    keys = {(t, side) for t, side, *_ in joins}
    result = Counter()
    for path in paths:
        if path["failure"]:
            continue
        _, resting = _index(path)
        for key, order in resting.items():
            if key not in keys:
                continue
            result["rested"] += 1
            status, stamp = first_move(states, order)
            result[status] += 1
            if order["filled"]:
                result["filled"] += 1
                result[status + "_filled"] += 1
                first = next(f["time"] for f in path["fills"] if f["maker"] and f["side"] == key[1]
                             and order["placed"] < f["time"] <= order["end"])
                if first <= order["placed"] + 5 * SECOND:
                    result["filled_within_5s"] += 1
                if stamp is not None:
                    if first < stamp:
                        result["fill_before"] += 1
                        result["lead_us_sum"] += stamp - first
                    elif first == stamp:
                        result["fill_tied"] += 1
                    else:
                        result["fill_after"] += 1
            elif stamp is not None:
                result["unfilled_at_move" if order["end"] >= stamp else "retired_before_move"] += 1
    return dict(result)


def session(day, root, capture, daily):
    info = daily[day]
    ledger = read_ledger(FOLDER / "replay" / f"{day}.json.gz", info["ledger_sha256"])
    data, _, _ = history(root, day, capture)
    # Rebuild received prices to recheck the one-cent threshold without publishing the feed.
    fitted = frozen(MODEL, DIGEST)
    local, _, _, grid, matrix = inputs(data, day, capture)
    quotes, x = observed(local, grid, matrix)
    predicted = forecast(fitted, x)
    directions = signals(predicted, quotes, fitted["threshold_bps"])
    lookup = dict(zip(grid.tolist(), range(len(grid)), strict=True))
    for t, side, price, pred, _ in ledger["joins"]:
        i = lookup[t]
        if directions[i] != side or quotes[i, 0 if side == 1 else 1] != price:
            raise ValueError("join conflicts with received quotes or directional forecast")
        np.testing.assert_allclose(pred, predicted[i], rtol=1e-10, atol=1e-10)
    result = timing(ledger["runs"][MAIN], ledger["joins"], data[1])
    if any(result.get(key, 0) != info["joined"][key] for key in ("rested", "filled")):
        raise ValueError("unreconciled early orders")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    capture, _, _ = setup(args.root)
    report = frozen(FOLDER / "replay/summary.json", REPLAY)
    worker = partial(session, root=args.root, capture=capture, daily=report["daily"])
    daily = parallel(worker, DAYS, args.workers)
    pooled = Counter()
    for day in daily.values():
        pooled.update(day)
    save(args.output, dict(mode="paper_only_timing_diagnostic", replay_sha256=REPLAY, totals=pooled, daily=daily))
    print(dict(pooled))


if __name__ == "__main__":
    main()
