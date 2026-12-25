"""Offline Dec 1 TSLA paper comparison changing only the execution book."""

import argparse
import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from .data import US_PER_HOUR, US_PER_MS
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS
from .tsla_cadence import CADENCE_MS, window_bounds
from .tsla_cryptohft import HL, _hl_hour
from .tsla_events import polling_signals
from .tsla_execution import EXIT_RETRY_MS, SYMBOL, execution_summary, published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC
from .tsla_v5 import WAIT_MS
from .tsla_v5_data import file_hash, utc_bounds
from .tsla_v6 import REPORTS, load_day, pair
from .tsla_v7 import TracedSweep, outcome, sequential


DAY = "2026-12-01"
DELAYS = (100, 500)
V7_SHA256 = "eb91aa398de54a0b8577272fb441ad80bf72e28f01cd87d48c129ec144e06996"
OUTCOMES = ("full", "partial", "miss", "unknown")


def snapshots(root, expected):
    """Read only the TSLA snapshot files whose touches supplemented V7."""
    first, _ = utc_bounds(DAY)
    _, start, stop, _ = window_bounds(DAY, "regular")
    states, hashes = [], {}
    for hour in range((start - first) // US_PER_HOUR, (stop - first) // US_PER_HOUR + 1):
        path = root / HL / DAY / f"{hour:02d}" / "xyz:TSLA_orderbook.parquet"
        hashes[path.relative_to(root).as_posix()] = file_hash(path)
        _, part, _ = _hl_hour(path, SYMBOL, first + hour * US_PER_HOUR, ceil_receipts=True)
        states.extend(s for s in part if start - 10_000_000 <= s.venue <= stop + 70_000_000)
    if hashes != expected:
        raise ValueError("unexpected execution snapshot inputs")
    states.sort(key=lambda s: (s.venue, s.receipt))
    result = []
    for state in states:
        if result and state.venue == result[-1].venue:
            if (state.bids, state.asks) != (result[-1].bids, result[-1].asks):
                raise ValueError("conflicting snapshot levels at one exchange time")
            continue
        result.append(state)
    last = stop + (EXEC.hold_ms + EXIT_RETRY_MS + 2 * (max(DELAYS) + WAIT_MS)) * US_PER_MS
    if not result or result[0].venue > start or result[-1].venue < last:
        raise ValueError("snapshot book does not bracket the session and possible closes")
    return result


def book_audit(merged, coarse):
    """The snapshot clock must be a strict subset of the V7 merged book clock."""
    clocks = {k: np.array([s.venue for s in tape], dtype=np.int64)
              for k, tape in (("v7", merged), ("snapshots", coarse))}
    a, b = clocks.values()
    if (len(b) < 2 or len(b) >= len(a) or not np.isin(b, a).all()
            or any(np.any(np.diff(t) <= 0) for t in clocks.values())):
        raise ValueError("expected a distinct, sparser subset of V7 execution times")
    return {k: {"updates": len(t), "median_spacing_ms": float(np.median(np.diff(t)) / US_PER_MS),
                "venue_clock_sha256": hashlib.sha256(t.astype("<i8").tobytes()).hexdigest()}
            for k, t in clocks.items()}


def paired(merged, coarse, submitted):
    """Reprice each V7 submission once. No inventory or P&L on these isolated trials."""
    if (merged.execution != coarse.execution or not np.array_equal(merged.session.grid, coarse.session.grid)
            or not np.array_equal(merged.entries, coarse.entries)
            or not np.array_equal(merged.arrival, coarse.arrival)):
        raise ValueError("execution comparison changed the order clock")
    indexes = {int(merged.session.grid[i]): i for i in merged.entries}
    matrix = {key: dict.fromkeys(OUTCOMES, 0) for key in OUTCOMES}
    result = {"attempts": len(submitted), "v7_rows_snapshot_columns": matrix,
              "both_known": 0, "fill_disagreements": 0, "class_disagreements": 0,
              "lot_disagreements": 0, "v7_known_lots": 0, "snapshot_known_lots": 0,
              "v7_lots_both_known": 0, "snapshot_lots_both_known": 0}
    for decision, side in submitted:
        i = indexes[decision]

        def trial(sim):
            reference = sim.observed["ask" if side > 0 else "bid"][i]
            requested, lots, _ = sim.enter(i, side)
            spec = requested, sim.entry_limit(i, side, reference)
            if not sim.valid[i]:
                return spec, "unknown", None
            kind = "miss" if not lots else "full" if lots == requested else "partial"
            return spec, kind, lots

        baseline, left, x = trial(merged)
        alternative, right, y = trial(coarse)
        if baseline != alternative:
            raise ValueError("execution comparison changed an entry limit or requested size")
        matrix[left][right] += 1
        result["v7_known_lots"] += int(x or 0)
        result["snapshot_known_lots"] += int(y or 0)
        if x is None or y is None:
            continue
        result["both_known"] += 1
        result["fill_disagreements"] += int(bool(x) != bool(y))
        result["class_disagreements"] += int(left != right)
        result["lot_disagreements"] += int(x != y)
        result["v7_lots_both_known"] += int(x)
        result["snapshot_lots_both_known"] += int(y)
    return result


def portfolio(result):
    stats = execution_summary([result])
    if stats["scoreable"]:
        return stats
    return {k: stats[k] for k in ("scoreable", "attempts", "round_trips", "unknown_entry_attempts",
                                  "unresolved_positions", "funding_crossings")}


def study(root, clock_root, aws_root, supplement_root):
    raw = Path("results/tsla-execution-500ms.json").read_bytes()
    check = (REPORTS / "tsla-v7-check.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != TSLA_MODEL_SHA256 or hashlib.sha256(check).hexdigest() != V7_SHA256:
        raise ValueError("unexpected forecast or V7 report")
    prior = json.loads(check)["by_day"][DAY]
    _, reference, _ = published_model(json.loads(raw))
    rows, merged, prints, blocks, source = load_day(root, clock_root, aws_root, supplement_root, DAY)
    if source != prior["inputs"]:
        raise ValueError("inputs changed since V7")
    coarse = snapshots(supplement_root, source["additional_execution_sha256"])
    report = {
        "mode": "paper_only_archive_replay", "day": DAY, "symbol": "xyz:TSLA",
        "v1_sha256": TSLA_MODEL_SHA256, "v7_sha256": V7_SHA256, "inputs": source,
        "books": book_audit(merged, coarse), "v7_includes_snapshot_touches": True,
        "cadence_ms": CADENCE_MS, "max_block_wait_ms": WAIT_MS,
        "entry_limit_bps": ENTRY_LIMIT_BPS, "exit_limit_bps": EXIT_LIMIT_BPS, "runs": {},
    }
    warm, start, stop, flat_by = window_bounds(DAY, "regular")
    books = pair(rows)
    signals = polling_signals(DAY, rows, reference, EXEC, warm, start, stop)
    for ms in DELAYS:
        execution = replace(EXEC, delay_ms=ms)
        original, alternative = (
            TracedSweep(DAY, books, signals, stop, flat_by, execution, states, prints,
                        blocks=blocks, max_wait_ms=WAIT_MS) for states in (merged, coarse)
        )
        baseline, orders = sequential(original, signals)
        if outcome(baseline) != prior["runs"]["v1"][str(ms)]:
            raise ValueError(f"{ms} ms baseline differs from V7")
        other, _ = sequential(alternative, signals)
        report["runs"][str(ms)] = {
            "execution": asdict(execution), "ack_ms": ms, "paired": paired(original, alternative, orders),
            "sequential": {"v7": portfolio(baseline), "snapshots": portfolio(other)},
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "clock-root", "aws-root", "supplement-root", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    report = study(args.root, args.clock_root, args.aws_root, args.supplement_root)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
