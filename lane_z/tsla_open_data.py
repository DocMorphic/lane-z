"""Archived TSLA opening tapes. Keep venue timestamps separate from local receipts."""

import hashlib

from .data import BINANCE, HYPERLIQUID, US_PER_MS, Book, quote_audit, read_quotes, sample_path
from .tsla_bybit import bybit_quotes
from .tsla_cadence import window_bounds
from .tsla_cryptohft import BN_SYMBOL, load_archive
from .tsla_depth_data import _trades
from .tsla_execution import SYMBOL, check_quote_clocks
from .tsla_v2 import load_inputs


EARLY = ("2026-05-01", "2026-06-01", "2026-07-01")
DIAGNOSTIC = tuple(f"2026-12-{n}" for n in (14, 15, 16, 17, 18, 21, 22, 23))


def early_inputs(root, day):
    """Three pre-validation comparison days for rules with no fitted inputs."""
    rows, hashes = {}, {}
    warm, _, stop, _ = window_bounds(day, "open")
    for venue, key in ((HYPERLIQUID, SYMBOL), (BINANCE, BN_SYMBOL), ("bybit", "bybit")):
        path = sample_path(root / ("tsla-bybit" if venue == "bybit" else "tardis"), day, SYMBOL, venue)
        quotes = read_quotes(path, SYMBOL, venue)
        info = quote_audit(path, quotes, day, SYMBOL, venue, window=(warm, stop))
        check_quote_clocks([info])
        rows[key] = quotes
        hashes[path.relative_to(root).as_posix()] = info["sha256"]
    path = root / "tsla-depth" / f"{day}-XYZ-TSLA-trades.csv.gz"
    prints, _ = _trades(path, "XYZ:TSLA")
    hashes[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    bybit = Book.observed(rows.pop("bybit"))
    return rows, [], prints, hashes, bybit


def crypto_inputs(root, day):
    rows, states, prints, audit = load_archive(root, day, opening_only=True)
    bybit, hashes = bybit_quotes(root, day, audit["hours_utc"])
    hashes.update({f["file"]: f["sha256"] for f in audit["files"]})
    return rows, states, prints, hashes, Book.observed(bybit)


def opening_inputs(root, day, source):
    if source == "cryptohft":
        data = crypto_inputs(root, day)
    elif source == "tardis":
        data = early_inputs(root, day) if day in EARLY else load_inputs(root, day, source)
    else:
        raise ValueError("unsupported opening tape")
    rows, states, prints, hashes, bybit = data
    warm, start, stop, _ = window_bounds(day, "open")
    begin, end = warm - 5_000 * US_PER_MS, stop + 5_000 * US_PER_MS

    def clip(q, execution=False):
        keep = (q["receive"] >= begin) & (q["receive"] <= end)
        if execution:
            # Venue states remain relevant for fills even if delivered very late.
            keep |= (q["venue"] >= begin) & (q["venue"] <= end)
        return q[keep]

    # Archive loaders validate the source first. Slice the session only to
    # reduce the number of unrelated rows traversed by each sensitivity run.
    rows = {k: clip(q, k == SYMBOL and source == "tardis") for k, q in rows.items()}
    states = [s for s in states if begin <= s.venue <= end]
    prints = [p for p in prints if begin <= p.venue <= end]
    if not any(start <= p.venue < stop for p in prints) or any(len(q) < 2 for q in rows.values()):
        raise ValueError("missing opening trade or quote coverage")
    return rows, states, prints, hashes, Book.observed(clip(bybit.rows))
