"""Receipt-ordered Binance Futures trade prints for offline paper research."""

import csv
import gzip
import io
import zipfile
from datetime import date
from pathlib import Path

import numpy as np

from .data import BINANCE, DATA_ROOT, US_PER_MS, timestamp
from .tsla_depth_data import CLOCK_FIELDS, TRADE_FIELDS
from .tsla_v5_data import file_hash, utc_bounds


TRADE_DTYPE = np.dtype([
    ("venue", "i8"), ("receive", "i8"), ("side", "i1"), ("price", "f8"), ("size", "f8"),
])
_RAW = np.dtype(TRADE_DTYPE.descr + [("id", "i8")])
_MATCH = ("venue", "side", "price", "size")
_TAKER = {"buy": 1, "sell": -1}
_BUYER_MAKER = {"true": -1, "false": 1}


def _prints(path, market):
    with gzip.open(path, "rt", newline="") as stream:
        rows = csv.reader(stream)
        if next(rows, []) != list(CLOCK_FIELDS + TRADE_FIELDS):
            raise ValueError(f"{path.name}: unexpected trade columns")
        for exchange, symbol, venue, receive, identifier, side, price, amount in rows:
            if exchange != BINANCE or symbol != market or side not in _TAKER:
                raise ValueError(f"{path.name}: unexpected market or unknown taker side")
            yield int(venue), int(receive), _TAKER[side], float(price), float(amount), int(identifier)


def _unique(raw):
    """Retain the first receipt for identical retransmits. Never sort the signal tape by ID."""
    order = np.argsort(raw["id"], kind="stable")
    ids = raw["id"][order]
    repeated = np.flatnonzero(ids[1:] == ids[:-1])
    if not len(repeated):
        return raw
    for field in _MATCH:
        if np.any(raw[field][order[repeated]] != raw[field][order[repeated + 1]]):
            raise ValueError("conflicting trades with one Binance trade ID")
    return np.delete(raw, order[repeated + 1])


def _coverage(rows):
    jumps = np.diff(np.sort(rows["id"]))
    ages = rows["receive"] - rows["venue"]
    return {
        "prints": len(rows),
        "id_gaps": int(np.count_nonzero(jumps > 1)),
        "unobserved_ids": int(np.sum(jumps - 1)),
        "backwards_ids": int(np.count_nonzero(np.diff(rows["id"]) < 0)),
        "backwards_venue": int(np.count_nonzero(np.diff(rows["venue"]) < 0)),
        "max_receipt_gap_ms": int(np.diff(rows["receive"]).max(initial=0)) / US_PER_MS,
        "max_venue_gap_ms": int(np.diff(np.sort(rows["venue"])).max(initial=0)) / US_PER_MS,
        "median_age_ms": float(np.median(ages) / US_PER_MS),
        "max_age_ms": int(ages.max()) / US_PER_MS,
    }


def _official(path):
    with zipfile.ZipFile(path) as archive:
        if archive.namelist() != [path.stem + ".csv"]:
            raise ValueError("unexpected Binance archive member")
        with io.TextIOWrapper(archive.open(path.stem + ".csv"), newline="") as stream:
            rows = csv.reader(stream)
            if next(rows, []) != ["id", "price", "qty", "quote_qty", "time", "is_buyer_maker"]:
                raise ValueError("unexpected Binance daily columns")
            for identifier, price, qty, _, ms, maker in rows:
                if maker not in _BUYER_MAKER:
                    raise ValueError("unknown maker flag")
                yield int(ms) * US_PER_MS, 0, _BUYER_MAKER[maker], float(price), float(qty), int(identifier)


def _reconcile(root, day, market, tape, start, stop):
    """Check ID, aggressor, quantity, price and venue clock. Official data has no receipt clock."""
    path = root / f"{market}-trades-{day}.zip"
    digest = file_hash(path)
    if Path(str(path) + ".CHECKSUM").read_text().split() != [digest, path.name]:
        raise ValueError(f"{path.name}: Binance checksum mismatch")
    official = np.fromiter(_official(path), dtype=_RAW)
    if not len(official) or np.any(np.diff(official["id"]) <= 0):
        raise ValueError("need unique increasing Binance archive IDs")
    index = np.searchsorted(official["id"], tape["id"])
    if (np.any(index >= len(official))
            or any(np.any(official[k][index] != tape[k]) for k in ("id", *_MATCH))):
        raise ValueError("Tardis trade disagrees with official Binance archive")
    absent = np.ones(len(official), dtype=bool)
    absent[index] = False
    regular = (official["venue"] >= start) & (official["venue"] < stop)
    return {
        "file": path.name, "sha256": digest, "matched": len(tape),
        "archive_only": int(absent.sum()), "archive_only_regular": int((absent & regular).sum()),
    }


def load_trades(root: Path, day: str, *, symbol="TSLA", binance_root=None):
    """Return original UTC microsecond clocks and taker side for each distinct print.

    The caller must enforce receive <= decision, including any simulated delivery
    delay. The audit and any optional daily-file comparison are never features.
    """
    day = date.fromisoformat(day).isoformat()
    if symbol not in ("TSLA", "MU"):
        raise ValueError("unsupported Binance trade market")
    market = symbol + "USDT"
    path = root / f"{day}-{market}-trades.csv.gz"
    raw = np.fromiter(_prints(path, market), dtype=_RAW)
    first, end = utc_bounds(day)
    if (not len(raw) or np.any(raw["id"] <= 0) or np.any(raw["venue"] < first)
            or np.any(raw["receive"] >= end) or np.any(raw["venue"] > raw["receive"])
            or np.any(np.diff(raw["receive"]) < 0)):
        raise ValueError(f"{path.name}: empty, invalid trade ID or invalid trade clock")
    for field in ("price", "size"):
        if not np.all(np.isfinite(raw[field]) & (raw[field] > 0)):
            raise ValueError(f"{path.name}: invalid trade {field}")

    tape = _unique(raw)
    start, stop = timestamp(day, 9, 35), timestamp(day, 15, 55)
    i, j = np.searchsorted(tape["receive"], (start, stop))
    if not i or j == len(tape) or i == j:
        raise ValueError(f"{path.name}: trades do not bracket the regular session")
    audit = {
        "file": path.name, "sha256": file_hash(path),
        "source": f"{DATA_ROOT}/{BINANCE}/trades/{day.replace('-', '/')}/{market}.csv.gz",
        "rows": len(raw), "duplicate_prints": len(raw) - len(tape),
        "day": _coverage(tape), "regular": _coverage(tape[i:j]),
    }
    if binance_root is not None:
        audit["binance"] = _reconcile(binance_root, day, market, tape, start, stop)
    values = np.empty(len(tape), dtype=TRADE_DTYPE)
    for field in TRADE_DTYPE.names:
        values[field] = tape[field]
    return values, audit
