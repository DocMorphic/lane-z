"""Frozen V1 paper replays with finer execution data and separate non-regular windows."""

import argparse
import json
from functools import partial
from pathlib import Path

from .tsla_execution import published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_gaps import GapBook
from .tsla_v11 import DELAYS, PAPER_BALANCE, frozen, pack_phase, summary
from .tsla_v11_clock import resolve
from .tsla_v11_fills import REFERENCES
from .tsla_v11_replay import replay
from .tsla_v11_v1 import PHASES, prepare, trace_summary
from .tsla_v12_overlap import overlap


def cash(days):
    return PAPER_BALANCE * (1.04 ** (days / 365) - 1)


def evaluate(states, prints, blocks, phases, flat_by):
    runs, trace, failures = {}, {}, {}
    for phase, (target, leader, candidates) in phases.items():
        for speed in DELAYS:
            for skip in ((0, 1) if phase is None else (0,)):
                name = ("extra_" if skip else "original_") + str(speed)
                book = GapBook(states, prints, blocks, outbound_ms=speed, skip_blocks=skip)
                path = replay(book, target, candidates, hold_s=30, flat_by=flat_by, v1_leader=leader)
                if book.failed:
                    if not path["failure"]:
                        raise ValueError("unreported unknown order")
                    failures[f"{name}_{phase}"] = book.failed
                if phase is None:
                    runs[name] = path
                else:
                    trace.setdefault(name, []).append(pack_phase(path))
    return runs, trace, failures


def window(root, day, capture, data, bounds, model, download):
    rows, states, prints, blocks, source = data
    phases, signals = {}, {}
    for i in (None, *PHASES):
        target, leader, poll = prepare(rows, day, capture, model, i, bounds)
        phases[i] = target, leader, list(zip(poll.times, poll.direction, strict=True))
        signals["median" if i is None else str(i)] = {
            "polls": poll.events, "usable": poll.usable, "signals": len(poll.times)}
    checks = []
    for _ in range(10):
        runs, trace, failures = evaluate(states, prints, blocks, phases, bounds[3])
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock recovery did not converge")
    return {
        "inputs": source, "clock_checks": checks, "signals": signals, "trace": trace,
        "runs": {k: {**summary([r]), "trades": r["trades"]} for k, r in runs.items()},
    }, runs


def session(day, root, capture, download):
    from .tsla_v12_windows import load_windows
    _, model, _ = published_model(frozen(Path("results/tsla-execution-500ms.json"), TSLA_MODEL_SHA256))
    return {k: window(root, day, capture, data, bounds, model, download)
            for k, (data, bounds) in load_windows(root, day).items()}


def windows(root, capture, workers, download):
    from .tsla_v12_windows import DAYS, windows as expected
    worker = partial(session, root=root, capture=capture, download=download)
    results = parallel(worker, DAYS, workers)
    if tuple(results) != DAYS or any(set(results[d]) != set(expected(d)) for d in DAYS):
        raise ValueError("incomplete set of windows")
    groups = {}
    for name in ("pre", "post", "weekend"):
        periods = {day: r[name] for day, r in results.items() if name in r}
        daily = {day: record for day, (record, _) in periods.items()}
        first = next(iter(daily.values()))
        benchmark = cash(len(periods))
        groups[name] = {
            "days": len(periods), "cash_usd": benchmark,
            "summary": {k: summary([runs[k] for _, runs in periods.values()]) for k in first["runs"]},
            "timing": {k: trace_summary([d["trace"][k] for d in daily.values()], benchmark)
                       for k in first["trace"]},
            "by_day": daily,
        }
    return groups


def study(root, group, workers=1, download=False):
    capture = recordings(root)[MEDIAN]
    prior = frozen(REPORTS / "tsla-v11-v1-nov30.json", REFERENCES["nov30"])
    if capture.audit != prior["recording"]:
        raise ValueError("receipt trace changed")
    result = {
        "mode": "paper_only_archive_replay", "symbol": "xyz:TSLA", "group": group,
        "recording": capture.audit, "v1_model_sha256": TSLA_MODEL_SHA256, "phases": PHASES,
        "paper_balance_usd": PAPER_BALANCE, "entry_notional_usd": EXEC.notional_usd,
        "fee_bps": EXEC.fee_bps, "slippage_bps": EXEC.slippage_bps,
    }
    if group == "overlap":
        result.update(cash_usd=cash(1), **overlap(root, capture, cash(1)))
    elif group == "feeds":
        from .tsla_v12_feeds import TARDIS_CHECK, study as cross_feeds
        result.update(cross_feeds(root, capture, workers, cash(len(TARDIS_CHECK))))
    elif group == "windows":
        result["windows"] = windows(root, capture, workers, download)
    else:
        raise ValueError("unknown study group")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--group", choices=("overlap", "windows", "feeds"), required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public block evidence for windows")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    data = study(args.root, args.group, args.workers, args.download)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
