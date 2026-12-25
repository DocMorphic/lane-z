"""Instrument checks, input hashes and separate execution clocks for equity replays."""

import csv
import gzip
import hashlib
from datetime import UTC, datetime

import numpy as np

from .data import BINANCE, HYPERLIQUID, US_PER_HOUR, quote_audit, read_quotes, sample_path
from .tsla_cadence import TARDIS_CHECK, tardis_inputs, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_depth_data import EQUITY_TARGETS, _trades
from .tsla_execution import SYMBOL, check_quote_clocks
from .tsla_touch import touch_states


EARLY = tuple(f"2026-{month:02d}-01" for month in range(4, 8))
NEW_MARKETS = ("META", "AMZN", "GOOGL")


def utc_bounds(day):
    start = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()) * 1_000_000
    return start, start + 24 * US_PER_HOUR


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def equity_day(root, day, target, *, later=False):
    """Validate original symbols before mapping to the common backtester input names."""
    if later:
        if day <= TARDIS_CHECK[-1] or target != SYMBOL:
            raise ValueError("later sessions require a subsequent TSLA depth archive")
    elif target not in EQUITY_TARGETS or (day not in TARDIS_CHECK and (day not in EARLY or target != SYMBOL)):
        raise ValueError("unsupported equity sample")
    if day in EARLY:
        # Without five-level coverage, use only observed best quotes and trade prints.
        rows, hashes, states = {}, {}, []
        for exchange, key in ((HYPERLIQUID, SYMBOL), (BINANCE, BN_SYMBOL)):
            path = sample_path(root / "tardis", day, target, exchange)
            rows[key] = read_quotes(path, target, exchange)
            info = quote_audit(path, rows[key], day, target, exchange)
            check_quote_clocks([info])
            hashes[path.relative_to(root).as_posix()] = info["sha256"]
        path = root / "tsla-depth" / f"{day}-XYZ-TSLA-trades.csv.gz"
        prints, _ = _trades(path, "XYZ:TSLA")
        hashes[path.relative_to(root).as_posix()] = file_hash(path)
    else:
        rows, states, prints, audit = tardis_inputs(root, day, target=target)
        hashes = {f["file"]: f["sha256"] for f in audit["files"]}
        rows[SYMBOL] = rows.pop(target)
        rows[BN_SYMBOL] = rows.pop(target + "USDT")
    start, end = utc_bounds(day)
    if any((q["receive"] < start).any() or (q["receive"] >= end).any() for q in rows.values()):
        raise ValueError("quote outside UTC receipt date")
    if any(not start <= event.receipt < end for tape in (states, prints) for event in tape):
        raise ValueError("book or trade outside UTC receipt date")
    states = touch_states(states, rows[SYMBOL])
    _, start, stop, _ = window_bounds(day, "regular")
    begin, end = start - 10_000_000, stop + 70_000_000
    rows = {k: q[(q["receive"] >= begin) & (q["receive"] <= end)] for k, q in rows.items()}
    return (rows, [s for s in states if begin <= s.venue <= end],
            [p for p in prints if begin <= p.venue <= end], hashes)


def native_clock(root, day):
    """Only take timestamps. Native asset prices and sizes never enter a signal."""
    start, end = utc_bounds(day)
    clocks, hashes = [], {}
    for symbol in ("BTC", "ETH"):
        path = root / f"{day}-{symbol}.csv.gz"
        with gzip.open(path, "rt", newline="") as source:
            reader = csv.reader(source)
            if next(reader)[:4] != ["exchange", "symbol", "timestamp", "local_timestamp"]:
                raise ValueError("unexpected native quote schema")

            def events():
                for exchange, market, time, local, *_ in reader:
                    venue, receipt = int(time), int(local)
                    if (exchange != HYPERLIQUID or market != symbol or not start <= receipt < end
                            or not 0 < venue <= receipt):
                        raise ValueError(f"{day} {symbol}: invalid native instrument or clocks")
                    yield venue

            times = np.fromiter(events(), dtype=np.int64)
            if len(times) < 2:
                raise ValueError("empty native block clock")
            clocks.append(times)
        hashes[path.name] = file_hash(path)
    return np.unique(np.concatenate(clocks)), hashes


def supplemental_quotes(root, day, target):
    """Use additional venue states only for execution. Never update the decision feed."""
    from .tsla_cryptohft import HL, _hl_hour

    first, _ = utc_bounds(day)
    _, start, stop, _ = window_bounds(day, "regular")
    parts, hashes = [], {}
    for hour in range((start - first) // US_PER_HOUR, (stop - first) // US_PER_HOUR + 1):
        path = root / HL / day / f"{hour:02d}" / f"xyz:{target}_orderbook.parquet"
        quotes, _, _ = _hl_hour(path, target, first + hour * US_PER_HOUR, ceil_receipts=True)
        parts.append(quotes)
        hashes[path.relative_to(root).as_posix()] = file_hash(path)
    q = np.concatenate(parts)
    q = q[(q["venue"] >= start - 10_000_000) & (q["venue"] <= stop + 70_000_000)]
    return q[np.argsort(q["venue"], kind="stable")], hashes


def gap_times(info):
    """Check that consecutive explorer heights bracket each flagged transport endpoint."""
    start, end = utc_bounds(info["day"])
    observed = {}
    endpoints = set()
    for pair in info["brackets"]:
        at = pair["arrival_ms"]
        before, after = pair["before"], pair["after"]
        if (any(type(n) is not int or n <= 0 for n in
                (at, before["height"], after["height"], before["blockTime"], after["blockTime"]))
                or not start <= at * 1_000 < end
                or after["height"] != before["height"] + 1
                or not before["blockTime"] < at <= after["blockTime"] or at in endpoints):
            raise ValueError("invalid or duplicate block bracket")
        endpoints.add(at)
        for block in (before, after):
            if observed.setdefault(block["height"], block["blockTime"]) != block["blockTime"]:
                raise ValueError("contradictory block time")
    times = np.array([observed[h] for h in sorted(observed)], dtype=np.int64)
    if not len(times) or (np.diff(times) < 0).any():
        raise ValueError("empty or unordered block times")
    return np.unique(times) * 1_000


def supplement(data, clock, root, day, target, info):
    if day != info["day"]:
        raise ValueError("block evidence for a different date")
    rows, states, prints, hashes = data
    native, clock_hashes = clock
    extra, sources = supplemental_quotes(root, day, target)
    augmented = touch_states(states, extra)
    combined = np.union1d(native, gap_times(info))
    return (rows, augmented, prints, hashes), (combined, clock_hashes), sources
