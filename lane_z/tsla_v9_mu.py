"""Offline MU transfer tape for V9, using only two quote feeds and no TSLA prices."""

import json

import numpy as np

from .data import BINANCE, HYPERLIQUID, US_PER_MS, quote_audit, read_quotes, sample_path
from .tsla_blocks import observed_blocks
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_depth_data import load_tape
from .tsla_execution import SYMBOL, check_quote_clocks
from .tsla_touch import touch_states
from .tsla_v5 import WAIT_MS
from .tsla_v5_data import native_clock, utc_bounds
from .tsla_v6 import REPORTS
from .tsla_v6_clock import aws_clock
from .tsla_v9_exit import HEADROOM_MS
from .tsla_v9_windows import _span


def load_mu(root, clock_root, aws_root, day):
    """Reuse the target and leader slots after validating both MU instruments."""
    if day not in TARDIS_CHECK:
        raise ValueError("use one of the three V9 transfer dates")
    first, end = utc_bounds(day)
    _, start, stop, _ = window_bounds(day, "regular")
    last = stop + HEADROOM_MS * US_PER_MS
    lower, upper = start - 10_000_000, stop + 70_000_000
    rows, hashes, quality = {}, {}, {}
    for key, exchange in ((SYMBOL, HYPERLIQUID), (BN_SYMBOL, BINANCE)):
        path = sample_path(root / "tardis", day, "MU", exchange)
        q = read_quotes(path, "MU", exchange)
        if q["receive"][0] < first or q["receive"][-1] >= end:
            raise ValueError(f"{day}: MU quote outside UTC receipt date")
        audit = quote_audit(path, q, day, "MU", exchange)
        check_quote_clocks([audit])
        hashes[path.relative_to(root).as_posix()] = audit["sha256"]
        quality[exchange] = audit
        local = q[(q["receive"] >= lower) & (q["receive"] <= upper)]
        if (len(local) < 2 or local["receive"][0] > start or local["receive"][-1] < last
                or np.any(local["venue"] > local["receive"])):
            raise ValueError(f"{day}: incomplete MU quotes or invalid exchange clock")
        rows[key] = local
        del q

    depth, trades, tape = load_tape(root / "tsla-depth", day, symbol="MU")
    for item in tape["files"].values():
        hashes["tsla-depth/" + item["file"]] = item["sha256"]
    if any(not first <= event.receipt < end for records in (depth, trades) for event in records):
        raise ValueError(f"{day}: MU execution data outside UTC receipt date")
    # Use the same best-quote override as TSLA. No periodic snapshot supplies
    # a block timestamp and no price from a different instrument enters replay.
    states = touch_states([s for s in depth if lower <= s.venue <= upper], rows[SYMBOL])
    prints = [p for p in trades if lower <= p.venue <= upper]
    native, clock_hashes = native_clock(clock_root, day)
    aws, aws_info = aws_clock(aws_root, day)
    prior = json.loads((REPORTS / "tsla-v6-check.json").read_bytes())["by_day"][day]
    if prior["clock_sha256"] != clock_hashes or prior["aws"] != aws_info:
        raise ValueError("MU transfer must reuse the V6 native and AWS clocks")
    if (not states or states[0].venue > start or states[-1].venue < last
            or not any(start <= p.venue < stop for p in prints) or aws[0] > start or aws[-1] < last):
        raise ValueError(f"{day}: incomplete MU execution or clock coverage")
    old = _span(np.union1d(observed_blocks(rows, prints), native), start, last)
    blocks = _span(np.union1d(old, aws), start, last)
    gaps = np.diff(blocks)
    source = {
        "market": "xyz:MU", "leader": "MUUSDT", "sha256": hashes, "quotes": quality,
        "depth": tape["depth"], "trades": tape["trades"], "clock_sha256": clock_hashes,
        "aws": aws_info, "book_updates": len(states), "trade_prints": len(prints),
        "old_gaps_over_500ms": int(np.count_nonzero(np.diff(old) > WAIT_MS * US_PER_MS)),
        "combined_gaps_over_500ms": int(np.count_nonzero(gaps > WAIT_MS * US_PER_MS)),
        "max_block_gap_ms": float(gaps.max() / US_PER_MS),
    }
    return rows, states, prints, blocks, source
