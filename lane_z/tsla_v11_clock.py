"""Resolve only failed V11 order waits using verified Hyperliquid block headers."""

import hashlib
from pathlib import Path

import numpy as np

from .tsla_v10_gaps import load_interval
from .tsla_v10_heights import CACHE, _hour, _pairs
from .tsla_v10_order import _integer


def _digest(clock):
    return hashlib.sha256(clock.astype("<i8", copy=False).tobytes()).hexdigest()


def _targets(blocks, failures):
    """Cover both opportunities when an order must wait one extra block."""
    requested, intervals = {}, set()
    for case, (nominal, skip) in sorted(failures.items()):
        if not isinstance(case, str) or not _integer(nominal) or not _integer(skip) or skip not in (0, 1):
            raise ValueError("expected order name, nominal microseconds and zero or one skipped block")
        index = int(np.searchsorted(blocks, nominal))
        if not 0 < index < len(blocks) - skip:
            raise ValueError("missing order is outside internal clock coverage")
        requested[case] = [int(nominal), int(skip)]
        for i in range(index, index + int(skip) + 1):
            intervals.add((int(blocks[i - 1]), int(blocks[i])))
    return requested, sorted(intervals)


def _columns(root, sources, intervals, download):
    """Select the closest enclosing hours, including gaps across hour boundaries."""
    selected = set()
    for start, end in intervals:
        lo = max((i for i, s in enumerate(sources) if s["first_us"] <= start), default=None)
        if lo is None:
            raise ValueError("order precedes AWS coverage")
        hi = next((i for i in range(lo, len(sources)) if sources[i]["last_us"] >= end), None)
        if hi is None:
            raise ValueError("order follows AWS coverage")
        selected.update(range(lo, hi + 1))

    cache = Path(root) / CACHE
    if download:
        cache.mkdir(parents=True, exist_ok=True)
    records, columns = [], []
    for i in sorted(selected):
        source = sources[i]
        pairs, evidence = _hour(cache, source, download)
        if (pairs[0, 0] != source["first_us"] or pairs[-1, 0] != source["last_us"]
                or np.any(np.diff(pairs[:, 0]) <= 0)):
            raise ValueError("unexpected AWS time range")
        records.append(pairs)
        columns.append(evidence)
    # Adjacent hourly files may share a boundary. Check for contradictory heights.
    return _pairs(*np.concatenate(records).T), columns


def resolve(root, blocks, aws, failures, *, download=False):
    """Augment a full observed clock after a failed path. Never interpolate.

    failures maps a case name to GapBook.failed. The original observation clock
    can include BBO changes and earlier repairs between AWS fill-bearing blocks.
    Each observed boundary must itself be a block in the verified bracket. Keep
    genuine exchange pauses intact and limit additions to the requested intervals.
    """
    times = np.asarray(blocks)
    if (times.ndim != 1 or not times.size or times.dtype.kind != "i" or times[0] <= 0
            or np.any(times[1:] <= times[:-1])):
        raise ValueError("expected positive increasing integer block timestamps")
    times = times.astype(np.int64, copy=False)
    requested, intervals = _targets(times, failures)
    brackets, columns, shards, added = [], [], {}, []
    if intervals:
        pairs, columns = _columns(root, aws["sources"], intervals, download)
        ticks, heights = pairs.T
        for start, end in intervals:
            lo = int(np.searchsorted(ticks, start, side="right")) - 1
            hi = int(np.searchsorted(ticks, end))
            if lo < 0 or hi >= len(ticks) or hi != lo + 1:
                raise ValueError("observed clock omits an AWS block or lacks a bracket")
            left, right = [int(heights[lo]), int(ticks[lo])], [int(heights[hi]), int(ticks[hi])]
            found = load_interval(root, left, right, shards, download)
            if not {start, end} <= {left[1], right[1], *found.values()}:
                raise ValueError("explorer contradicts an observed block timestamp")
            interior = [[h, t] for h, t in found.items() if start < t < end]
            added.extend(t for _, t in interior)
            brackets.append({"start_us": start, "end_us": end, "left": left, "right": right, "added": interior})

    result = np.union1d(times, np.asarray(added, dtype=np.int64))
    if len(result) != len(times) + len(added):
        raise ValueError("duplicate block time")
    return result, {
        "failed_nominal_us_and_skips": requested, "added_blocks": len(added),
        "before_sha256": _digest(times), "after_sha256": _digest(result),
        "brackets": brackets, "columns": columns, "shards": [r for _, (_, r) in sorted(shards.items())],
    }
