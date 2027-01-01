"""Paired hold and immediate-close outcomes from the 28 archived V20 training histories."""

import argparse
from functools import partial
from pathlib import Path

import numpy as np

from .data import BPS
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v9 import parallel
from .tsla_v10_replay import ACK
from .tsla_v13 import save
from .tsla_v13_order import TimedBook
from .tsla_v15 import read_ledger, save_ledger
from .tsla_v16 import evaluate_cases
from .tsla_v20 import MAIN as BASE
from .tsla_v21_data import TRAIN
from .tsla_v21_policy import Entry, context
from .tsla_v21_train import join
from .tsla_v23_liquidity import DELAY_MS, V21_DIGEST, V21_MODEL, verified_day
from .tsla_v23_train import models
from .tsla_v24_branch import flatten
from .tsla_v24_lots import outcome, position
from .tsla_v24_model import fit
from .tsla_v24_policy import Exit, NAMES


FOLDER = REPORTS / "tsla-v24"


def comparisons(paths, decisions, snapshots, book, local, costs):
    """Future order queues and fills are used only after the baseline replay finishes."""
    rows = []
    for path in paths:
        if path["failure"]:
            continue
        for t, check in decisions.items():
            if not path["start"] <= t < path["stop"]:
                continue
            n = check["confirmed"]
            if t != check["t"] or not 0 < n < len(path["fills"]):
                raise ValueError("invalid decision time or confirmed fill count")
            past, future = path["fills"][:n], path["fills"][n:]
            if future[0]["time"] <= t - ACK:
                raise ValueError("incorrect report cutoff")
            pos = position(past, check["inventory"], t, costs)
            if pos["notional_usd"] != check["notional_usd"]:
                raise ValueError("position changed")
            scale = BPS / pos["notional_usd"]
            now = flatten(book, local, t, path["stop"], check["inventory"], snapshots[t])
            rows.append(dict(check, hold_bps=outcome(pos, future, costs) * scale,
                             exit_bps=None if now is None else outcome(pos, now, costs) * scale))
    return rows


def training_day(day, root, capture, base, gate, reference):
    data, blocks, (local, start, stop, grid, matrix) = verified_day(root, capture, day, gate["daily"])
    _, states, prints, _, _ = data
    costs = gate["assumptions"]
    recent = context(local, start, stop, grid)
    policy = Entry(base, grid, matrix, recent)
    observe = Exit(policy.market, recent, costs)
    snapshots = {}
    cases = {BASE: (DELAY_MS, {}, dict(choose=policy, protect=True, decide_exit=observe, exit_samples=snapshots))}
    _, runs, _ = evaluate_cases(states, prints, blocks, local, start, stop, cases, (BASE,))
    paths = runs[BASE]
    if (join(paths, policy.proposals, costs) != reference[day]
            or [p["failure"] for p in paths] != gate["daily"][day]["failures"]):
        raise ValueError(f"{day} V20 history changed")
    book = TimedBook(states, prints, blocks, outbound_ms=DELAY_MS)
    rows = comparisons(paths, observe.log, snapshots, book, local, costs)
    print(day, len(rows), "inventory checks", flush=True)
    return rows, len(observe.log)-len(rows)


def estimate(samples):
    pairs = [r for day in samples.values() for r in day if r["exit_bps"] is not None]
    return fit(np.asarray([r["x"] for r in pairs]), [r["hold_bps"] for r in pairs],
               [r["exit_bps"] for r in pairs], [r["episode"] for r in pairs])


def study(root, output, workers):
    capture, _, base, gate, _ = models(root)
    original = read_ledger(V21_MODEL.parent / "openings.json.gz", gate["samples_sha256"])
    worker = partial(training_day, root=root, capture=capture, base=base["model"], gate=gate, reference=original)
    days = parallel(worker, TRAIN, workers)
    samples = {d: row[0] for d, row in days.items()}
    daily = {d: dict(completed_checks=len(rows), unresolved_exits=sum(r["exit_bps"] is None for r in rows),
                     incomplete_checks=skipped) for d, (rows, skipped) in days.items()}
    model = estimate(samples)
    output.mkdir(parents=True, exist_ok=False)
    digest = save_ledger(output / "pairs.json.gz", samples)
    fitted = dict(mode="paper_only_archive_training", version=24, symbol=SYMBOL, features=NAMES,
                  days=TRAIN, daily=daily, v21_sha256=V21_DIGEST, pairs_sha256=digest, model=model,
                  delay_ms=DELAY_MS, floor_us=base["floor_us"], assumptions=gate["assumptions"])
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
