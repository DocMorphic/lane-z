"""Reconstruct local Tardis TSLA and NVDA depth and trades for paper replay."""

import csv
import gzip
import hashlib
import math
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from pathlib import Path

from .data import DATA_ROOT, HYPERLIQUID


LOTS_PER_UNIT = 1_000
EQUITY_TARGETS = ("TSLA", "NVDA", "META", "AMZN", "GOOGL")
CLOCK_FIELDS = ("exchange", "symbol", "timestamp", "local_timestamp")
BOOK_FIELDS = ("is_snapshot", "side", "price", "amount")
TRADE_FIELDS = ("id", "side", "price", "amount")
SNAPSHOT_FIELDS = tuple(
    f"{side}[{level}].{field}"
    for level in range(5)
    for side in ("asks", "bids")
    for field in ("price", "amount")
)


@dataclass(frozen=True, slots=True)
class DepthState:
    venue: int
    receipt: int
    bids: tuple[tuple[float, int], ...]
    asks: tuple[tuple[float, int], ...]


@dataclass(frozen=True, slots=True)
class AggressiveTrade:
    venue: int
    receipt: int
    side: int
    price: float
    lots: int


def _records(path: Path, fields: tuple[str, ...], instrument: str):
    header = CLOCK_FIELDS + fields
    with gzip.open(path, "rt", newline="") as source:
        rows = csv.reader(source)
        if next(rows, []) != list(header):
            raise ValueError(f"{path.name}: unexpected CSV header")
        for exchange, symbol, venue, receipt, *values in rows:
            if exchange != HYPERLIQUID or symbol != instrument:
                raise ValueError(f"{path.name}: unexpected instrument {exchange}/{symbol}")
            venue, receipt = int(venue), int(receipt)
            if venue <= 0 or receipt <= 0 or len(values) != len(fields):
                raise ValueError(f"{path.name}: malformed record")
            yield (venue, receipt), values


def _level(price: str, amount: str) -> tuple[float, int]:
    price = float(price)
    scaled = float(amount) * LOTS_PER_UNIT
    if not math.isfinite(price) or price <= 0 or not math.isfinite(scaled) or scaled < 0:
        raise ValueError("invalid price or size")
    lots = round(scaled)
    if not math.isclose(scaled, lots, rel_tol=0, abs_tol=1e-7):
        raise ValueError("size is outside the 0.001 lot grid")
    return price, lots


def _snapshots(path: Path, instrument: str) -> dict:
    expected = {}
    for clock, fields in _records(path, SNAPSHOT_FIELDS, instrument):
        bids, asks = [], []
        for offset in range(0, len(fields), 4):
            for side, index in ((asks, offset), (bids, offset + 2)):
                price, amount = fields[index:index + 2]
                if price or amount:
                    level = _level(price, amount)
                    if level[1] == 0:
                        raise ValueError(f"{path.name}: zero size in snapshot")
                    side.append(level)
        if clock in expected:
            raise ValueError(f"{path.name}: duplicate snapshot at {clock}")
        expected[clock] = tuple(bids), tuple(asks)
    if not expected:
        raise ValueError(f"{path.name}: empty snapshot bracket")
    return expected


def _depth(path: Path, expected: dict, instrument: str) -> tuple[list[DepthState], dict]:
    book = {"bid": {}, "ask": {}}
    states, seen = [], set()
    previous = (0, 0)
    audit = dict(rows=0, messages=0, snapshot_resets=0, updates_before_snapshot=0,
                 snapshots_verified=0, backwards_venue=0, backwards_receipt=0, negative_age=0)
    for clock, group in groupby(_records(path, BOOK_FIELDS, instrument), key=lambda row: row[0]):
        if clock in seen:
            raise ValueError(f"{path.name}: noncontiguous depth message at {clock}")
        seen.add(clock)
        venue, receipt = clock
        updates = [fields for _, fields in group]
        audit["rows"] += len(updates)
        audit["messages"] += 1
        audit["backwards_venue"] += venue < previous[0]
        audit["backwards_receipt"] += receipt < previous[1]
        audit["negative_age"] += receipt < venue
        if venue < previous[0] or receipt < previous[1] or receipt < venue:
            raise ValueError(f"{path.name}: invalid depth clock at {clock}")
        previous = clock
        flag = updates[0][0]
        if flag not in ("true", "false") or any(update[0] != flag for update in updates):
            raise ValueError(f"{path.name}: ambiguous snapshot flag at {clock}")
        if flag == "true":
            book["bid"].clear()
            book["ask"].clear()
            audit["snapshot_resets"] += 1
        if not audit["snapshot_resets"]:
            audit["updates_before_snapshot"] += 1
            continue
        for _, side, price, amount in updates:
            if side not in book:
                raise ValueError(f"{path.name}: invalid depth side at {clock}")
            price, lots = _level(price, amount)
            if lots:
                book[side][price] = lots
            else:
                book[side].pop(price, None)
        bids = tuple(sorted(book["bid"].items(), reverse=True))
        asks = tuple(sorted(book["ask"].items()))
        if bids and asks and bids[0][0] >= asks[0][0]:
            raise ValueError(f"{path.name}: crossed depth at {clock}")
        if clock in expected:
            if (bids[:5], asks[:5]) != expected.pop(clock):
                raise ValueError(f"{path.name}: depth disagrees with snapshot at {clock}")
            audit["snapshots_verified"] += 1
        states.append(DepthState(venue, receipt, bids, asks))
    if not states or expected:
        raise ValueError(f"{path.name}: {len(expected)} snapshot clocks missing from depth")
    return states, audit


def _trades(path: Path, instrument: str) -> tuple[list[AggressiveTrade], dict]:
    trades = {}
    previous = (0, 0)
    audit = dict(rows=0, duplicate_prints=0, backwards_venue=0, backwards_receipt=0, negative_age=0)
    for (venue, receipt), (identifier, side, price, amount) in _records(path, TRADE_FIELDS, instrument):
        price, lots = _level(price, amount)
        if not identifier or side not in ("buy", "sell") or not lots:
            raise ValueError(f"{path.name}: invalid trade at {(venue, receipt)}")
        audit["rows"] += 1
        audit["backwards_venue"] += venue < previous[0]
        audit["backwards_receipt"] += receipt < previous[1]
        audit["negative_age"] += receipt < venue
        if receipt < previous[1] or receipt < venue:
            raise ValueError(f"{path.name}: invalid trade receipt clock at {(venue, receipt)}")
        previous = venue, receipt
        key = venue, identifier
        direction = 1 if side == "buy" else -1
        if key in trades:
            existing = trades[key]
            audit["duplicate_prints"] += 1
            if (existing.side, existing.price, existing.lots) != (direction, price, lots):
                raise ValueError(f"{path.name}: conflicting trade with key {key}")
            receipt = min(receipt, existing.receipt)
        trades[key] = AggressiveTrade(venue, receipt, direction, price, lots)
    if not trades:
        raise ValueError(f"{path.name}: empty trade tape")
    return sorted(trades.values(), key=lambda trade: (trade.venue, trade.receipt)), audit


def load_tape(root: Path, day: str, *, symbol="TSLA") -> tuple[list[DepthState], list[AggressiveTrade], dict]:
    """Return venue-time states and prints, preserving each local receipt time."""
    # V9 uses MU for transfer only. Leave the legacy cross-market samples fixed.
    if symbol not in (*EQUITY_TARGETS, "MU"):
        raise ValueError("unsupported equity for the 0.001 lot grid")
    file_symbol = f"XYZ-{symbol}"
    instrument = f"XYZ:{symbol}"
    day = date.fromisoformat(day).isoformat()
    market_path = day.replace("-", "/")
    kinds = ("incremental_book_L2", "book_snapshot_5", "trades")
    paths = {kind: root / f"{day}-{file_symbol}-{kind}.csv.gz" for kind in kinds}
    files = {}
    for kind, path in paths.items():
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        files[kind] = {
            "file": path.name,
            "url": f"{DATA_ROOT}/{HYPERLIQUID}/{kind}/{market_path}/{file_symbol}.csv.gz",
            "sha256": digest,
        }
    snapshots = _snapshots(paths["book_snapshot_5"], instrument)
    states, depth_audit = _depth(paths["incremental_book_L2"], snapshots, instrument)
    trades, trade_audit = _trades(paths["trades"], instrument)
    return states, trades, {"day": day, "files": files, "depth": depth_audit, "trades": trade_audit}
