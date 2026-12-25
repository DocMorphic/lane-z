"""Reconcile both >500 ms gaps in the October execution clock, keeping V10 fixed."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from .tsla_cadence import window_bounds
from .tsla_v6 import REPORTS, load_day
from .tsla_v7_jitter import SEEDS
from .tsla_v8 import aggregate
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN
from .tsla_v10 import evaluate, total
from .tsla_v10_gaps import load_interval, pack
from .tsla_v10_heights import CACHE, _hour
from .tsla_v10_selection import REGULAR_SHA256


DAY = "2026-10-01"
TRACE_SHA256 = "e4847e118f1caeed4421b0943c5c52ca24ff66628fd05b87eff5e27e92f0b9ad"


def read(group, digest):
    raw = (REPORTS / f"tsla-v10-{group}.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("unexpected baseline report")
    return json.loads(raw)


def supplement(root, clock, sources, download):
    _, begin, end, _ = window_bounds(DAY, "regular")
    gaps = np.flatnonzero((np.diff(clock) > 500_000) & (clock[:-1] < end + 62_000_000) & (clock[1:] >= begin))
    if len(gaps) != 2:
        raise ValueError("unexpected October coverage")
    directory = root / CACHE
    if download:
        directory.mkdir(parents=True, exist_ok=True)
    hours, cache, extra, intervals = {}, {}, {}, []
    for i in gaps:
        a, b = map(int, clock[i:i + 2])
        source = next(s for s in sources if s["first_us"] <= a < b <= s["last_us"])
        key = source["file"]
        if key not in hours:
            hours[key] = _hour(directory, source, download)
        ticks, heights = hours[key][0].T
        lo, hi = np.searchsorted(ticks, a, "right") - 1, np.searchsorted(ticks, b)
        left, right = (int(heights[lo]), int(ticks[lo])), (int(heights[hi]), int(ticks[hi]))
        found = load_interval(root, left, right, cache, download)
        if not {a, b} <= {left[1], right[1], *found.values()}:
            raise ValueError("explorer contradicts market clock")
        inserted = {h: t for h, t in found.items() if a < t < b}
        extra.update(inserted)
        intervals.append({"start_us": a, "end_us": b, "left": left, "right": right,
                          "added": list(inserted.items())})
    # Adjacent heights can have a real long wait. Preserve the integer clock even then.
    result = np.union1d(clock, np.fromiter(extra.values(), dtype=np.int64))
    if len(result) != len(clock) + len(extra):
        raise ValueError("duplicate block times")
    return result, {
        "gaps": intervals, "columns": [source for _, source in hours.values()],
        "shards": [s for _, s in cache.values()], "added_blocks": len(extra),
    }


def study(root, download=False):
    original = read("trace", TRACE_SHA256)
    regular = read("regular", REGULAR_SHA256)["by_day"][DAY]["regular"]
    periods = {day: w["regular"] for day, w in original["by_day"].items()}
    capture, base = recordings(root)[MEDIAN], root / "tsla-next"
    data = load_day(root, base / "v5-new/clock", base / "v6/aws", root / "tsla-fresh-cryptohft", DAY)
    if (capture.audit != original["recording"] or regular["inputs"] != data[-1]
            or periods[DAY]["inputs"] != data[-1]):
        raise ValueError("source market or delay recording changed")
    bounds = window_bounds(DAY, "regular")
    clock, audit = supplement(root, data[3], data[-1]["aws"]["sources"], download)
    changed = (*data[:3], clock, data[-1])
    before, after = [pack(evaluate(tape, bounds, capture)[0]) for tape in (data, changed)]
    if before != regular["runs"]:
        raise ValueError("base replay changed")
    replacement = {}
    for phase in range(SEEDS):
        controls, revised = [evaluate(tape, bounds, capture, phase)[0] for tape in (data, changed)]
        for key, path in controls.items():
            previous = periods[DAY]["runs"][key][phase]
            stats = total([path])
            if any(stats[k] != v for k, v in previous.items()):
                raise ValueError("original recorded path changed")
            row = total([revised[key]])
            fields = ("scoreable", "failures", "round_trips", "placements", "net_usd", "net_at_1bp_slippage_usd")
            replacement.setdefault(key, []).append({k: row[k] for k in fields if k in row})
    periods[DAY] = {"runs": replacement}
    return {
        "mode": "paper_only_archive_clock_check", "day": DAY, "trace_sha256": TRACE_SHA256,
        "regular_sha256": REGULAR_SHA256, "original_verified": True, "clock": audit,
        "median_delays_unchanged": before == after, "median_changes": {k: v for k, v in after.items() if v != before[k]},
        "runs": replacement, "summary": aggregate(periods, replacement),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="fetch the missing AWS clock data")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    report = study(args.root, args.download)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
