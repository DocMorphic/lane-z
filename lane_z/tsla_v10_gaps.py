"""Repair missing June clock intervals using only verified public block headers."""

import argparse
import hashlib
import json
from functools import partial
from pathlib import Path

import numpy as np

from .data import Book, US_PER_MS
from .tsla_cadence import window_bounds
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10 import CASES, DELAYS, total
from .tsla_v10_days import DAYS, load_day
from .tsla_v10_heights import heights
from .tsla_v10_order import MakerBook
from .tsla_v10_replay import LocalQuotes, run, signals
from .tsla_v10_shards import shard


FIRST = "2b3d62b87fb6194b861c820d8a31faae9a5c738e01d123a6fdcfa264a1a62962"


class GapBook(MakerBook):
    """Record missing timestamps after a replay. Rejected orders never require cancels."""

    failed = None

    def arrival(self, send):
        match = super().arrival(send)
        if match is None:
            self.failed = (int(send) + self.outbound_ms * US_PER_MS, self.skip_blocks)
        return match

    def post(self, *args, **kwargs):
        order = super().post(*args, **kwargs)
        if order.status == "post_only_reject":
            self.failed = None
        return order


def load_interval(root, lower, upper, cache, download):
    """Fill an open interval. Adjacent known height and time pairs bound all additions."""
    lo, t0 = lower
    hi, t1 = upper
    if not (0 < hi - lo <= 200 and 0 < t1 - t0 <= 20_000_000):
        raise ValueError("unexpected bracket")
    found = {}
    for h in range(lo + 1, hi):
        last = ((h + 99) // 100) * 100
        if last not in cache:
            cache[last] = shard(root, last, download=download)
        ticks, _ = cache[last]
        for edge, stamp in (lower, upper):
            if last - 100 < edge <= last and ticks[edge - last + 99] != stamp:
                raise ValueError("explorer time disagrees with a known height")
        t = ticks[h - last + 99]
        if not t0 < t < t1:
            raise ValueError("unordered explorer timestamps")
        found[h] = t
        t0 = t
    return found


def additions(root, times, numbers, failed, cache, download):
    """The extra-block path needs both the first and second observed opportunities."""
    intervals = set()
    for nominal, skip in failed.values():
        idx = int(np.searchsorted(times, nominal))
        if idx <= 0 or idx + skip >= len(times):
            raise ValueError("missing clock coverage outside an internal gap")
        intervals.update(range(idx, idx + skip + 1))
    found, audit = {}, []
    for i in sorted(intervals):
        left = int(numbers[i - 1]), int(times[i - 1])
        right = int(numbers[i]), int(times[i])
        some = load_interval(root, left, right, cache, download)
        found.update(some)
        audit.append({"before": list(left), "after": list(right), "added_us": list(some.values())})
    return found, audit


def replay(states, prints, clock, local, candidates):
    runs, failed = {}, {}
    for delay in DELAYS:
        for case, options in CASES.items():
            name = f"hl_{delay}_{case}"
            book = GapBook(states, prints, clock, outbound_ms=delay, **options)
            result = run(book, local, candidates, passive=case != "ioc")
            if book.failed:
                if not result["failure"]:
                    raise ValueError("a missing order did not invalidate the path")
                failed[name] = book.failed
            runs[name] = result
    return runs, failed


def pack(runs):
    daily = {}
    for name, result in runs.items():
        stats = total([result])
        if name.endswith("_base"):
            stats["trades"] = result["trades"]
        daily[name] = stats
    return daily


def session(day, root, download):
    raw = (REPORTS / "tsla-v10-days.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIRST:
        raise ValueError("unexpected original week")
    original = json.loads(raw)
    prior = original["by_day"][day]["regular"]
    rows, states, prints, clock, source = load_day(root, day)
    capture = recordings(root)[MEDIAN]
    stamps, numbers, evidence = heights(root, day)
    if (source != prior["inputs"] or capture.audit != original["recording"]
            or not np.array_equal(stamps, clock)):
        raise ValueError("different source clocks or market inputs")
    bounds = window_bounds(day, "regular")
    observed = capture.receipts(rows, bounds[0], 0, "median")
    target = Book.observed(observed[SYMBOL])
    local = LocalQuotes(target)
    candidates = signals({SYMBOL: target}, bounds, states[-1].venue)
    cache, steps = {}, []
    for step in range(32):
        runs, failed = replay(states, prints, stamps, local, candidates)
        if step == 0 and (pack(runs) != prior["runs"] or prior["signals"] != {"hl": len(candidates)}):
            raise ValueError("original paper orders or results changed")
        if not failed:
            break
        found, brackets = additions(root, stamps, numbers, failed, cache, download)
        steps.append({"failed_nominal_us_and_skips": failed, "brackets": brackets})
        if not found:
            break
        # The same additional timestamps apply to all strategies and order legs.
        stamps = np.union1d(stamps, list(found.values()))
        numbers = np.union1d(numbers, list(found))
        if len(stamps) != len(numbers):
            raise ValueError("ambiguous heights")
    else:
        raise ValueError("too many repair steps")
    return {
        "heights": evidence, "shards": [s[1] for _, s in sorted(cache.items())],
        "steps": steps, "added_blocks": int(len(stamps) - len(clock)),
        "original_verified": True, "runs": pack(runs),
    }, runs


def study(root, *, download=False, workers=1):
    output = parallel(partial(session, root=root, download=download), DAYS, workers)
    return {
        "mode": "paper_only_archive_clock_check", "original_sha256": FIRST,
        "by_day": {d: r for d, (r, _) in output.items()},
        "summary": {k: total([r[k] for _, r in output.values()]) for k in output[DAYS[0]][1]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, choices=range(1, 4), default=1)
    parser.add_argument("--download", action="store_true", help="download missing explorer archives")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    data = study(args.root, download=args.download, workers=args.workers)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
