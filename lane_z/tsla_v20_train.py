"""Fit TSLA quote values on histories that include actual simulated V19 withdrawals."""

import argparse
from collections import Counter
from copy import copy
from functools import partial
from pathlib import Path

import numpy as np

from .data import US_PER_HOUR
from .tsla_execution import SYMBOL
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest, resolve
from .tsla_v13 import save
from .tsla_v13_order import TimedBook
from .tsla_v15_schedule import SECOND
from .tsla_v16 import evaluate_cases
from .tsla_v16_replay import QuotePlan, RESERVE, SIDES, reported, run
from .tsla_v18 import DIGEST, MODEL
from .tsla_v18_branches import cash
from .tsla_v18_data import TRAIN, PINS, market
from .tsla_v18_train import inputs
from .tsla_v18_value import fit
from .tsla_v19 import DELAY_MS, verified_clock
from .tsla_v19_policy import WithdrawalPolicy
from .tsla_v20_policy import History, NAMES, features


def alternatives(initial):
    """Rows hold the other side at its first teacher action. One branch is shared."""
    for side in SIDES:
        other_wide = tuple(s for s in initial.widen if s != side)
        other_pull = tuple(s for s in initial.pull if s != side)
        yield (QuotePlan(other_wide, other_pull),
               QuotePlan(tuple(sorted((*other_wide, side), reverse=True)), other_pull),
               QuotePlan(other_wide, tuple(sorted((*other_pull, side), reverse=True))))


def outcomes(book, local, t, stop, inventory, live, teacher):
    """Five net cash outcomes from private copies of the same delayed order snapshot."""
    if t + RESERVE >= stop:
        raise ValueError("no decision in closing guard")
    quote = local.at(t)
    if quote is None:
        raise ValueError("no current quote at decision")
    initial = teacher(t, float(quote["bid"]), float(quote["ask"]), inventory, reported(live))
    rows = tuple(alternatives(initial))
    close_by = min(stop, t + 5 * SECOND + RESERVE)
    values, failures = {}, {}
    actions = dict.fromkeys(action for row in rows for action in row)
    if len(actions) != 5:
        raise ValueError("expected five paired continuations")
    for action in actions:
        def policy(stamp, *args):
            return action if stamp == t else teacher(stamp, *args)

        path = run(copy(book), local, t, close_by, branch=(inventory, live, 0), choose=policy)
        if path["failure"]:
            failures[action] = path["failure"]
        else:
            values[action] = cash(path["fills"], inventory)
    if failures:
        return None, failures
    return [[values[a] - values[pull] for a in (normal, wide)] for normal, wide, pull in rows], {}


def examples(samples, book, local, stop, teacher):
    """Update observable history even when an unknown future disqualifies a label."""
    history = History()
    x, y, skipped, states = [], [], Counter(), {}
    for t, bid, ask, position, live in samples:
        known = reported(live)
        elapsed = history.observe(t, known)
        row = features(teacher.market[t], t, bid, ask, position, known, elapsed)
        boundary = min(stop, (t // US_PER_HOUR + 1) * US_PER_HOUR)
        labels, failures = outcomes(book, local, t, boundary, position, live, teacher)
        if failures:
            skipped.update(set(failures.values()))
            continue
        x.append(row)
        y.append(labels)
        for side, pair in zip(SIDES, labels, strict=True):
            role = "flat" if not position else "reducing" if side * position < 0 else "adding"
            name = ("live_" if side in known else "absent_") + role
            counts = states.setdefault(name, dict(rows=0, informative=0))
            counts["rows"] += 1
            counts["informative"] += int(any(abs(v) > 1e-12 for v in pair))
    if not x:
        raise ValueError("no complete comparisons")
    return np.stack(x), np.asarray(y), dict(checks=len(samples), complete=len(x), omitted=len(samples)-len(x),
                                            reasons=dict(sorted(skipped.items())), states=states)


def training_day(day, root, capture, download):
    if day not in TRAIN:
        raise ValueError("outside training dates")
    prior = frozen(MODEL, DIGEST)
    if (prior["floor_us"] != capture.clocks[SYMBOL].median_age or tuple(prior["days"]) != TRAIN
            or prior["training_pins"] != {k: PINS[k] for k in ("fine", "execution_only", "snapshots")}):
        raise ValueError("different training inputs")
    data = market(root, day, capture)
    _, states, prints, blocks, source = data
    blocks = verified_clock(blocks, prior["days"][day]["clock_checks"])
    local, start, stop, grid, matrix = inputs(data, day, capture)
    teacher = WithdrawalPolicy(prior["model"], grid, matrix)
    checks = []
    for _ in range(10):
        samples = []
        cases = {"teacher": (DELAY_MS, {}, {"choose": teacher, "samples": samples})}
        paths, _, failures = evaluate_cases(states, prints, blocks, local, start, stop, cases, ())
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("training clock did not converge")
    book = TimedBook(states, prints, blocks, outbound_ms=DELAY_MS)
    x, y, info = examples(samples, book, local, stop, teacher)
    info.update(clock_checks=checks, clock_sha256=_digest(blocks),
                teacher_failures=[r["failure"] for r in paths["teacher"]])
    print(day, len(x), "complete pairs", flush=True)
    return info, x, y


def train(root, workers, download):
    capture = recordings(root)[MEDIAN]
    worker = partial(training_day, root=root, capture=capture, download=download)
    rows = parallel(worker, TRAIN, workers)
    model = fit(np.concatenate([v[1] for v in rows.values()]), np.concatenate([v[2] for v in rows.values()]),
                names=NAMES)
    return dict(mode="paper_only_archive_replay", version=20, symbol=SYMBOL, recording=MEDIAN,
                floor_us=capture.clocks[SYMBOL].median_age, teacher_sha256=DIGEST, delay_ms=DELAY_MS,
                days={d: v[0] for d, v in rows.items()}, model=model)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 8), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public block times only")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    print(save(args.output, train(args.root, args.workers, args.download)))


if __name__ == "__main__":
    main()
