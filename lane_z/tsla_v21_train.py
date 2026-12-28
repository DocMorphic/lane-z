"""Fit opening-order exit forecasts on 28 earlier archived TSLA sessions."""

import argparse
from functools import partial
from pathlib import Path

import numpy as np

from .data import BPS, US_PER_HOUR
from .tsla_execution import SYMBOL
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest, resolve
from .tsla_v13 import save
from .tsla_v15 import save_ledger
from .tsla_v16 import evaluate_cases
from .tsla_v16_replay import SIZE
from .tsla_v18_data import TRAIN as V20_TRAIN
from .tsla_v18_train import inputs
from .tsla_v20 import DAYS, DELAY_MS, DIGEST, FOLDER, MAIN as BASE, MODEL
from .tsla_v21_data import TRAIN, market
from .tsla_v21_labels import labels
from .tsla_v21_model import fit, predict
from .tsla_v21_policy import Entry, NAMES, context


PRIOR = "edadcd9aea8a7b5248066d312e33541753c8a58378fa6ebb2262f34177f39d9f"


def setup(root):
    capture = recordings(root)[MEDIAN]
    previous = frozen(FOLDER / "summary.json", PRIOR)
    base = frozen(MODEL, DIGEST)
    if (previous["model_sha256"] != DIGEST or tuple(base["days"]) != V20_TRAIN
            or base["delay_ms"] != DELAY_MS or base["floor_us"] != capture.clocks[SYMBOL].median_age
            or len(set(TRAIN)) != 28 or set(TRAIN).intersection(V20_TRAIN) or max(TRAIN) >= min(DAYS)):
        raise ValueError("unexpected V20 model, training split or delivery assumptions")
    return capture, previous, base


def join(paths, proposals, costs):
    """Match to the first send, never a later keep decision or an observation at fill time."""
    rows = []
    for path in paths:
        if path["failure"]:
            continue
        for row in labels(path, costs):
            key = row["sent"], row["side"]
            if key not in proposals:
                raise ValueError(f"unmatched opening order {key}")
            price, x, forecast, keep = proposals[key]
            if price != row["price"] or not keep:
                raise ValueError("opening order disagrees with proposed price or action")
            scale = BPS / (price * SIZE * costs["lot_size"])
            rows.append(dict(row, x=np.asarray(x, dtype=float).tolist(), forecast=forecast,
                             cost_bps=row["forced_cost_usd"] * scale, passive_bps=row["passive_net_usd"] * scale))
    return rows


def training_day(day, root, capture, base, costs, download):
    data = market(root, day, capture)
    _, states, prints, blocks, _ = data
    local, start, stop, grid, matrix = inputs(data, day, capture)
    recent = context(local, start, stop, grid)
    checks = []
    for _ in range(10):
        policy = Entry(base, grid, matrix, recent)
        cases = {BASE: (DELAY_MS, {}, dict(choose=policy, protect=True))}
        _, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, cases, (BASE,))
        if not failures:
            break
        updated, audit = resolve(root, blocks, data[-1]["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    paths = runs[BASE]
    rows = join(paths, policy.proposals, costs)
    complete = {p["start"] // US_PER_HOUR for p in paths if not p["failure"]}
    proposals = np.asarray([x for (t, _), (_, x, _, _) in policy.proposals.items()
                            if t // US_PER_HOUR in complete], dtype=float).reshape(-1, len(NAMES))
    audit = dict(clock_checks=checks, clock_sha256=_digest(blocks), failures=[p["failure"] for p in paths],
                 proposals=len(proposals), openings=len(rows), forced_openings=sum(r["forced_lots"] > 0 for r in rows))
    print(day, len(complete), "complete intervals,", len(rows), "openings", flush=True)
    return audit, rows, proposals


def estimate(rows):
    x = np.asarray([r["x"] for r in rows])
    model = fit(x, [r["forced_lots"] > 0 for r in rows], [r["cost_bps"] for r in rows], [r["passive_bps"] for r in rows])
    probability, cost, _ = predict(model, x).T
    return model, float(np.quantile(probability * cost, .75))


def study(root, output, workers, download):
    capture, previous, base = setup(root)
    worker = partial(training_day, root=root, capture=capture, base=base["model"], download=download, costs=previous["assumptions"])
    days = parallel(worker, TRAIN, workers)
    samples = {d: rows for d, (_, rows, _) in days.items()}
    model, threshold = estimate([row for rows in samples.values() for row in rows])
    kept = count = 0
    for audit, _, proposals in days.values():
        probability, cost, passive = predict(model, proposals).T
        audit["kept"] = int(np.sum(passive > probability * cost))
        kept += audit["kept"]
        count += len(proposals)
    output.mkdir(parents=True, exist_ok=False)
    digest = save_ledger(output / "openings.json.gz", samples)
    report = dict(mode="paper_only_archive_training", version=21, symbol=SYMBOL, features=NAMES,
                  days=TRAIN, v20_model_sha256=DIGEST, v20_summary_sha256=PRIOR,
                  delay_ms=DELAY_MS, floor_us=base["floor_us"], assumptions=previous["assumptions"],
                  daily={d: row[0] for d, row in days.items()}, samples_sha256=digest, model=model,
                  cost_q75_bps=threshold, keep_rate=kept/count)
    print("model sha256", save(output / "model.json", report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public clock evidence only")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output path")
    study(args.root, args.output_dir, args.workers, args.download)


if __name__ == "__main__":
    main()
