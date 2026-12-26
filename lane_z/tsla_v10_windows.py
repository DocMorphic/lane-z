"""Offline extended-hours TSLA tapes and a separate public AWS clock downloader."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .data import US_PER_HOUR, US_PER_MS, timestamp
from .tsla_blocks import observed_blocks
from .tsla_cadence import TARDIS_CHECK, tardis_inputs
from .tsla_cryptohft import BN_SYMBOL, HL_SYMBOLS
from .tsla_execution import SYMBOL
from .tsla_touch import touch_states
from .tsla_v5 import WAIT_MS
from .tsla_v5_data import native_clock, utc_bounds
from .tsla_v6 import REPORTS
from .tsla_v6_clock import BASE, _download_hour, _key, _quality
from .tsla_v9_windows import V6_SHA256, _span


DAYS = TARDIS_CHECK
WINDOWS = {"early": 8, "late": 16}
CLOCK_SHA256 = {
    "2026-09-01-12.i64": "bd439f793efdf60070a28f34d4b2075f9ef3fce53848cba9a504cf131f48e865",
    "2026-09-01-20.i64": "e23432ce849966255418ed8985de8e7905497b97e403258f349be2aef950a4c3",
    "2026-10-01-12.i64": "90bd6786aa89c5f5e798f4c7b239340a6fee981fd6eccec45649fb69c9068da6",
    "2026-10-01-20.i64": "19f2c826f2576d08d69b870744ac7b84f2c8278fe1e6ef2599dbf62b496c8f43",
    "2026-12-01-13.i64": "079a316092249dd82fb0ac008bacd68c683614b984c6eb8b8b1e088fbe9ddc59",
    "2026-12-01-21.i64": "b3d2b36e6ee8a9d6af03867fee340856e874d1b2984b2f38987cb548fb3b2067",
}


def bounds(day, name):
    """Use the first minute for warm-up and be flat before the last minute."""
    if day not in DAYS or name not in WINDOWS:
        raise ValueError("unexpected extended-hours date or window")
    hour = WINDOWS[name]
    stop = timestamp(day, hour, 59)
    return timestamp(day, hour, 0), timestamp(day, hour, 1), stop, stop


def _hour(root, day, name, *, download=False):
    """Check one complete UTC hour. Never concatenate disjoint clock segments."""
    warm = bounds(day, name)[0]
    hour = (warm - utc_bounds(day)[0]) // US_PER_HOUR
    key = _key(day, hour)
    folder = root / "tsla-next/v10/aws"
    path = folder / f"{day}-{hour:02d}.i64"
    manifest = path.with_suffix(".json")
    if download and not manifest.exists():
        folder.mkdir(parents=True, exist_ok=True)
        times, source = _download_hour(key)
        raw = times.astype("<i8").tobytes()
        source.update(_quality(times, warm), base=BASE, file=path.name, sha256=hashlib.sha256(raw).hexdigest())
        if source["sha256"] != CLOCK_SHA256[path.name]:
            raise ValueError("unexpected AWS timestamp digest")
        if path.exists():
            if path.read_bytes() != raw:
                raise ValueError("AWS clock disagrees with existing file")
        else:
            with path.open("xb") as stream:
                stream.write(raw)
        with manifest.open("x") as stream:
            json.dump(source, stream, indent=2)
            stream.write("\n")

    meta = manifest.read_bytes()
    source = json.loads(meta)
    raw = path.read_bytes()
    times = np.frombuffer(raw, dtype="<i8")
    expected = dict(_quality(times, warm), key=key, base=BASE, file=path.name,
                    sha256=hashlib.sha256(raw).hexdigest())
    if expected["sha256"] != CLOCK_SHA256[path.name] or not expected.items() <= source.items():
        raise ValueError("unexpected AWS clock or metadata")
    return times, {**source, "manifest": manifest.name, "manifest_sha256": hashlib.sha256(meta).hexdigest()}


def download(root):
    """Request only metadata and block_time for the six extra archive hours."""
    def fetch(args):
        day, name = args
        _, audit = _hour(root, day, name, download=True)
        print(day, name, audit["count"], "distinct AWS block times,", audit["max_gap_ms"], "ms max gap",
              flush=True)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(fetch, ((day, name) for day in DAYS for name in WINDOWS)))


def _sources(day, audit, clocks):
    """Reuse only V6's full-day Tardis and native tapes, including on December 1."""
    raw = (REPORTS / "tsla-v6-check.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != V6_SHA256:
        raise ValueError("unexpected V6 report")
    prior = json.loads(raw)["by_day"][day]
    hashes = {f["file"]: f["sha256"] for f in audit["files"]}
    if len(hashes) != len(audit["files"]) or prior["sha256"] != hashes or prior["clock_sha256"] != clocks:
        raise ValueError(f"{day}: changed V6 market or native clock file")
    return {"v6_sha256": V6_SHA256, "sha256": hashes, "clock_sha256": clocks}


def _window(day, name, quotes, depth, trades, native, clock, source, *, limits=None):
    limits = bounds(day, name) if limits is None else limits
    warm, start, stop, flat_by = limits
    rows, quality = {}, {}
    for symbol in (*HL_SYMBOLS, BN_SYMBOL):
        q = quotes[symbol]
        # Include the quotes bracketing the window even when updates are sparse.
        # The replay enforces normal staleness limits on the actual timestamps.
        lo = np.searchsorted(q["receive"], warm, side="right") - 1
        hi = np.searchsorted(q["receive"], stop)
        if lo < 0 or hi == len(q):
            raise ValueError(f"{day} {name} {symbol}: missing quote coverage")
        local = q[lo:hi + 1]
        gaps = np.diff(local["receive"])
        count = np.count_nonzero((local["receive"] >= start) & (local["receive"] < stop))
        if not count or np.any(local["venue"] > local["receive"]) or np.any(gaps < 0):
            raise ValueError(f"{day} {name} {symbol}: invalid quote coverage")
        rows[symbol] = local
        quality[symbol] = {"decision_window_receipts": int(count),
                           "max_receipt_gap_ms": float(gaps.max() / US_PER_MS)}

    lower, upper = warm - 10_000_000, stop + 10_000_000
    snapshots = [s for s in depth if lower <= s.venue <= upper]
    prints = [p for p in trades if lower <= p.venue <= upper]
    if (not snapshots or snapshots[0].venue > warm or snapshots[-1].venue < stop
            or not any(start <= p.venue < stop for p in prints)):
        raise ValueError(f"{day} {name}: missing TSLA depth or trade coverage")
    # Use the complete quote stream through the last execution state. Do not
    # feed future exchange states or quote timestamps to the signal.
    tsla = quotes[SYMBOL]
    states = touch_states(snapshots, tsla[(tsla["venue"] >= lower) & (tsla["venue"] <= upper)])
    aws, aws_info = clock
    old = _span(np.union1d(observed_blocks(rows, prints), native), start, flat_by)
    blocks = _span(np.union1d(old, _span(aws, start, flat_by)), start, flat_by)
    wait = WAIT_MS * US_PER_MS
    if blocks[-1] > flat_by + wait:
        raise ValueError(f"{day} {name}: missing block near the flat deadline")
    audit = {
        **source, "window": name, "quotes": quality, "aws": aws_info,
        "utc_us": dict(zip(("warm", "start", "stop", "flat_by"), limits)),
        "old_gaps_over_500ms": int(np.count_nonzero(np.diff(old) > wait)),
        "combined_gaps_over_500ms": int(np.count_nonzero(np.diff(blocks) > wait)),
        "max_block_gap_ms": float(np.diff(blocks).max() / US_PER_MS),
        "book_updates": len(states), "depth_snapshots": len(snapshots), "trade_prints": len(prints),
        "decision_window_prints": sum(start <= p.venue < stop for p in prints),
    }
    return (rows, states, prints, blocks, audit), limits


def load_windows(root: Path, day: str):
    """Load both extended sessions offline, each with a separate flat deadline."""
    if day not in DAYS:
        raise ValueError("expected September, October or December 1, 2026")
    clocks = {name: _hour(root, day, name) for name in WINDOWS}
    rows, depth, prints, audit = tardis_inputs(root, day)
    native, hashes = native_clock(root / "tsla-next/v5-new/clock", day)
    source = _sources(day, audit, hashes)
    start, end = utc_bounds(day)
    if (any(np.any(q["receive"] < start) or np.any(q["receive"] >= end) for q in rows.values())
            or any(not start <= p.receipt < end for tape in (depth, prints) for p in tape)):
        raise ValueError(f"{day}: unexpected UTC receipt date")
    return {name: _window(day, name, rows, depth, prints, native, clocks[name], source) for name in WINDOWS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="fetch the six public block_time columns")
    args = parser.parse_args()
    if args.download:
        download(args.root)
    for day in DAYS:
        for name, ((_, _, _, _, audit), _) in load_windows(args.root, day).items():
            print(day, name, audit["decision_window_prints"], "trades,", audit["book_updates"], "book updates,",
                  audit["combined_gaps_over_500ms"], "gaps >500ms,", audit["max_block_gap_ms"],
                  "ms max gap", flush=True)


if __name__ == "__main__":
    main()
