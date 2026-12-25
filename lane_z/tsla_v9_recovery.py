"""Reproduce the V8 half-round-trip replay and isolate V1 exit recovery."""

import argparse
import hashlib
import json
from functools import partial
from pathlib import Path

import numpy as np

from .data import US_PER_MS
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_events import polling_signals
from .tsla_execution import EXIT_RETRY_MS, published_model
from .tsla_v4 import EXEC
from .tsla_v6 import REPORTS, load_day, pair
from .tsla_v7 import sequential
from .tsla_v7_jitter import SEEDS
from .tsla_v8 import PathTiming, aggregate, samples
from .tsla_v8_feeds import recordings
from .tsla_v9 import compact, parallel
from .tsla_v9_exit import V9Replay


PRIOR_SHA256 = "13f2c7caf5ac416395ed5d3de3908b4b781666b0ef0cabd2efe8f7d02ecc42e3"


def late_retries(sim, trades):
    """Count closes with a final send beyond the old window, not simply a late match."""
    grid = sim.session.grid
    delays = []
    for t in trades:
        i = sim.scheduled(t.decision)
        first = sim.exit_send_index(i, t.side)
        for j in sim.exit_attempts(first):
            if sim.arrival[j] == t.exit_time and np.isfinite(sim.session.features.mid[j]):
                delays.append(int(grid[j] - grid[first]) / US_PER_MS)
                break
        else:
            raise ValueError("exit not on the original retry clock")
    return {"final_send_after_10s": sum(dt > EXIT_RETRY_MS for dt in delays),
            "max_retry_delay_ms": max(delays, default=None)}


def verify(prior, result):
    row = compact(result)
    if row["scoreable"] != prior["scoreable"]:
        raise ValueError("V8 completeness changed")
    old = prior if row["scoreable"] else prior["closed_only"]
    if any(v != old[k] for k, v in row.items() if k in old):
        raise ValueError("V8 counts or money changed")


def session(day, root, captures, timings, reference, previous):
    base = root / "tsla-next"
    rows, states, prints, blocks, source = load_day(
        root, base / "v5-new/clock", base / "v6/aws", root / "tsla-fresh-cryptohft", day)
    if source != previous[day]["inputs"]:
        raise ValueError("V8 tape changed")
    warm, start, stop, flat_by = window_bounds(day, "regular")
    runs = {}
    for date, capture in captures.items():
        for phase in range(SEEDS):
            local = capture.receipts(rows, warm, phase, "trace")
            books = pair(local)
            poll = polling_signals(day, local, reference, EXEC, warm, start, stop)
            del local
            timing = PathTiming(day, phase, timings)
            for skip in (0, 1):
                key = date + "_trace_half" + ("_extra" if skip else "")
                for recovery in (False, True):
                    sim = V9Replay(day, books, poll, stop, flat_by, EXEC, states, prints, blocks=blocks,
                                   timing=timing, exit_rule="v1", skip_blocks=skip, recovery=recovery)
                    result, _ = sequential(sim, poll)
                    if recovery:
                        row = compact(result)
                        row.update(late_retries(sim, result.trades))
                        runs.setdefault(key, []).append(row)
                    else:
                        verify(previous[day]["runs"][key][phase], result)
                    del sim
            del books
    return {"runs": runs}


def study(root, workers):
    raw = (REPORTS / "tsla-v8-feeds.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != PRIOR_SHA256:
        raise ValueError("V8 reference changed")
    previous = json.loads(raw)
    route = (REPORTS / "tsla-v8-route.json").read_bytes()
    baseline = Path("results/tsla-execution-500ms.json").read_bytes()
    captures = recordings(root)
    if (hashlib.sha256(route).hexdigest() != previous["route_sha256"]
            or hashlib.sha256(baseline).hexdigest() != previous["v1_sha256"]
            or previous["recordings"] != {day: r.audit for day, r in captures.items()}):
        raise ValueError("unexpected historical model or timing records")
    _, reference, _ = published_model(json.loads(baseline))
    worker = partial(session, root=root, captures=captures, timings=samples(route),
                     reference=reference, previous=previous["by_day"])
    daily = parallel(worker, TARDIS_CHECK, workers)
    return {
        "mode": "paper_only_archive_replay", "v8_sha256": PRIOR_SHA256,
        "symbol": "xyz:TSLA", "exit_rule": "v1", "original_runs_verified": True,
        "summary": aggregate(daily, daily[TARDIS_CHECK[0]]["runs"]), "by_day": daily,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = study(args.root, args.workers)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
