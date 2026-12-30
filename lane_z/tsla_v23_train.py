"""Train probabilities of opening and closing profitably using fixed April forecasts."""

import argparse
from functools import partial
from pathlib import Path

import numpy as np

from .data import US_PER_HOUR
from .tsla_execution import SYMBOL
from .tsla_v9 import parallel
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import read_ledger
from .tsla_v16 import evaluate_cases
from .tsla_v20 import MAIN as BASE
from .tsla_v21_policy import context
from .tsla_v21_train import join, setup
from .tsla_v23_liquidity import (APRIL, DELAY_MS, FOLDER, ORDERS, V21_DIGEST, V21_MODEL, features,
                                predict as forecast, verified_day)
from .tsla_v23_model import fit, predict
from .tsla_v23_policy import Filter, NAMES, SHORT, accept, projections


LIQUIDITY = FOLDER / "liquidity.json"
LIQ_DIGEST = "d80f8b18f03812bbeb6dbe30d148512cd27793e25eb006c118389b1c159ffb80"


def models(root):
    capture, previous, base = setup(root)
    gate = frozen(V21_MODEL, V21_DIGEST)
    liquidity = frozen(LIQUIDITY, LIQ_DIGEST)
    if (tuple(liquidity["days"]) != APRIL or max(APRIL) >= min(ORDERS) or liquidity["delay_ms"] != DELAY_MS
            or liquidity["floor_us"] != base["floor_us"] or liquidity["v21_model_sha256"] != V21_DIGEST
            or gate["assumptions"] != previous["assumptions"]):
        raise ValueError("changed liquidity training inputs")
    return capture, previous, base, gate, liquidity


def examples(policy, paths, costs):
    """All scheduled submissions in completed intervals, including rejects and nonfills."""
    opened = join(paths, policy.proposals, costs)
    index = {(r["sent"], r["side"]): r for r in opened}
    complete = {p["start"] // US_PER_HOUR for p in paths if not p["failure"]}
    samples, x = [], []
    for key, (price, values, _, kept) in policy.proposals.items():
        t, side = key
        if not kept or t not in policy.projected or t // US_PER_HOUR not in complete:
            continue
        row = index.get(key)
        net = row["passive_net_usd"] - row["forced_cost_usd"] if row else 0.
        bps = row["passive_bps"] - row["cost_bps"] if row else 0.
        samples.append([t, side, price, int(row is not None), net, bps])
        x.append(values)
    return samples, np.asarray(x, dtype=float).reshape(-1, len(NAMES)), opened


def training_day(day, root, capture, base, previous, liquidity, reference):
    data, blocks, (local, start, stop, grid, matrix) = verified_day(root, capture, day, previous["daily"])
    moves = forecast(liquidity, features(local, grid, matrix))
    shadow = Filter(base, grid, matrix, context(local, start, stop, grid), projections(grid, stop, moves))
    cases = {BASE: (DELAY_MS, {}, dict(choose=shadow, protect=True))}
    _, runs, _ = evaluate_cases(data[1], data[2], blocks, local, start, stop, cases, (BASE,))
    paths = runs[BASE]
    samples, x, opened = examples(shadow, paths, previous["assumptions"])
    # The original 20 inputs and realized V20 labels must agree before fitting new probabilities.
    original = [dict(r, x=r["x"][:len(SHORT)]) for r in opened]
    failures = [p["failure"] for p in paths]
    if original != reference[day] or failures != previous["daily"][day]["failures"]:
        raise ValueError(f"{day} training path changed")
    result = dict(failures=failures, proposals=len(samples), openings=sum(r[3] for r in samples),
                  wins=sum(r[4] > 0 for r in samples), all_openings=len(opened))
    print(day, len(samples), "proposals", result["openings"], "openings", flush=True)
    return x, np.asarray([[r[3], r[5]] for r in samples]).reshape(-1, 2), result


def estimate(x, y):
    full = fit(x, *y.T)
    short = fit(x[:, :len(SHORT)], *y.T)
    cutoff = full["wins"] / full["proposals"]
    approved = sum(accept(row, cutoff) for row in predict(full, x))
    return dict(features=NAMES, full=full, short=short, cutoff=cutoff, keep_rate=float(approved/len(x)))


def study(root, output, workers):
    capture, _, base, gate, liquidity = models(root)
    reference = read_ledger(V21_MODEL.parent / "openings.json.gz", gate["samples_sha256"])
    worker = partial(training_day, root=root, capture=capture, base=base["model"], previous=gate,
                     liquidity=liquidity, reference=reference)
    days = parallel(worker, ORDERS, workers)
    fitted = estimate(np.concatenate([v[0] for v in days.values()]), np.concatenate([v[1] for v in days.values()]))
    report = dict(mode="paper_only_archive_training", version=23, symbol=SYMBOL, days=ORDERS,
                  daily={d: row[2] for d, row in days.items()}, liquidity_sha256=LIQ_DIGEST,
                  delay_ms=DELAY_MS, floor_us=base["floor_us"], assumptions=gate["assumptions"], **fitted)
    output.parent.mkdir(exist_ok=True, parents=True)
    print("order model sha256", save(output, report))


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
