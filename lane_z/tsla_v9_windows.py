"""Separate premarket and closing TSLA replays on the September and October V6 tapes."""

import hashlib
import json

import numpy as np

from .data import US_PER_MS
from .tsla_blocks import observed_blocks
from .tsla_cadence import tardis_inputs
from .tsla_cryptohft import BN_SYMBOL, HL_SYMBOLS
from .tsla_execution import SYMBOL
from .tsla_touch import touch_states
from .tsla_v2 import bounds
from .tsla_v5 import WAIT_MS
from .tsla_v5_data import native_clock, utc_bounds
from .tsla_v6 import REPORTS
from .tsla_v6_clock import aws_clock


DAYS = ("2026-09-01", "2026-10-01")
WINDOWS = ("premarket", "close")
V6_SHA256 = "5cb159792b9976397d1a652199234eecb100237944a4fc467af1a77aa41d393c"


def _inputs(day, audit, clocks, aws):
    """Match the original full files. Window-specific gaps are recomputed below."""
    raw = (REPORTS / "tsla-v6-check.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != V6_SHA256:
        raise ValueError("unexpected V6 report")
    prior = json.loads(raw)["by_day"][day]
    hashes = {f["file"]: f["sha256"] for f in audit["files"]}
    source = {"sha256": hashes, "clock_sha256": clocks, "aws": aws}
    if len(hashes) != len(audit["files"]) or any(prior[k] != v for k, v in source.items()):
        raise ValueError(f"{day}: changed V6 market or clock inputs")
    return source


def _span(times, start, stop):
    """Include the block preceding the first decision and one at or beyond flat time."""
    lo = np.searchsorted(times, start, side="right") - 1
    hi = np.searchsorted(times, stop)
    if lo < 0 or hi == len(times):
        raise ValueError("execution clock does not bracket the window")
    return times[lo:hi + 1]


def _window(day, name, quotes, depth, trades, native, aws, source):
    warm, start, stop, flat_by = limits = bounds(day, name)
    # Keep a little extra tape on each end for as-of queries and coverage checks.
    # No decision, retry or position may run through flat_by.
    lower, upper = warm - 10_000_000, stop + 10_000_000
    rows, quality = {}, {}
    for symbol in (*HL_SYMBOLS, BN_SYMBOL):
        q = quotes[symbol]
        local = q[(q["receive"] >= lower) & (q["receive"] <= upper)]
        if (len(local) < 2 or local["receive"][0] > start or local["receive"][-1] < stop
                or np.any(local["venue"] > local["receive"]) or np.any(np.diff(local["receive"]) < 0)):
            raise ValueError(f"{day} {name} {symbol}: missing or invalid quote coverage")
        rows[symbol] = local
        quality[symbol] = {
            "decision_window_receipts": int(np.count_nonzero((local["receive"] >= start)
                                                             & (local["receive"] < stop))),
            "max_receipt_gap_ms": float(np.max(np.diff(local["receive"])) / US_PER_MS),
        }
    states = [s for s in depth if lower <= s.venue <= upper]
    prints = [p for p in trades if lower <= p.venue <= upper]
    if (not states or states[0].venue > start or states[-1].venue < stop
            or not any(start <= p.venue < stop for p in prints)):
        raise ValueError(f"{day} {name}: missing execution book or trade coverage")
    old = _span(np.union1d(observed_blocks(rows, prints), native), start, stop)
    # V6 has AWS fills only through the last regular UTC hour. Use the other
    # already-verified block observations to bracket the last fraction of a second.
    wait = WAIT_MS * US_PER_MS
    if not len(aws) or aws[0] > start or aws[-1] < stop - wait:
        raise ValueError(f"{day} {name}: AWS clock coverage ends too early")
    blocks = _span(np.union1d(old, aws), start, stop)
    if blocks[-1] > stop + wait:
        raise ValueError(f"{day} {name}: missing block near the flat deadline")
    audit = {
        **source, "window": name, "quotes": quality, "v6_sha256": V6_SHA256,
        "utc_us": dict(zip(("warm", "start", "stop", "flat_by"), limits)),
        "aws_end_shortfall_ms": max(0, stop - int(aws[-1])) / US_PER_MS,
        "old_gaps_over_500ms": int(np.count_nonzero(np.diff(old) > wait)),
        "combined_gaps_over_500ms": int(np.count_nonzero(np.diff(blocks) > wait)),
        "max_block_gap_ms": float(np.diff(blocks).max() / US_PER_MS),
        "book_updates": len(states), "trade_prints": len(prints),
    }
    return (rows, states, prints, blocks, audit), limits


def load_windows(root, clock_root, aws_root, day):
    """Load both disjoint windows once per date, without the V6 regular-hours cut."""
    if day not in DAYS:
        raise ValueError("use September 1 or October 1, 2026 for the reserved TSLA windows")
    rows, depth, prints, audit = tardis_inputs(root, day)
    native, clock_hashes = native_clock(clock_root, day)
    aws, aws_info = aws_clock(aws_root, day)
    source = _inputs(day, audit, clock_hashes, aws_info)
    start, end = utc_bounds(day)
    if (any(np.any(q["receive"] < start) or np.any(q["receive"] >= end) for q in rows.values())
            or any(not start <= p.receipt < end for tape in (depth, prints) for p in tape)):
        raise ValueError(f"{day}: unexpected UTC receipt date")
    states = touch_states(depth, rows[SYMBOL])
    return {name: _window(day, name, rows, states, prints, native, aws, source) for name in WINDOWS}
