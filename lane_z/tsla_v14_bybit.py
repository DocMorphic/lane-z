"""Reconstruct the Bybit TSLAUSDT reference book. No accounts or subscriptions.

https://bybit-exchange.github.io/docs/v5/websocket/public/orderbook
The exchange's publication clock is only a lower bound on local receipt.
Callers must still model transport before using these prices for decisions.
"""

import hashlib
import io
import json
import math
from datetime import date
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np

from .archive import DepthSide
from .data import QUOTE_DTYPE, US_PER_MS, timestamp


DIRECTORY = Path("tsla-next/v14/bybit")
BASE = "https://quote-saver.bycsi.com/orderbook/linear/TSLAUSDT/"
MAX_ZIP = 96 * 1024**2
MAX_MEMBER = 768 * 1024**2
BUFFER_MS = 5_000


def _apply(side, changes):
    for raw_price, raw_size in changes:
        price, size = float(raw_price), float(raw_size)
        if price <= 0 or size < 0 or not math.isfinite(price + size):
            raise ValueError("invalid Bybit depth price or size")
        side.apply(price, size)


def _book(stream, start_ms, stop_ms):
    """Apply pre-session deltas too. Never carry the previous touch across an invalid book."""
    lower, upper = start_ms - BUFFER_MS, stop_ms + BUFFER_MS
    previous_publish = previous_venue = last_update = 0
    last_seq = -1
    synced = False
    rows = []
    audit = dict(snapshots=0, sequence_gaps=0, unsynced=0, crossed=0, empty=0, late_engine=0)
    for line in stream:
        event = json.loads(line)
        book = event["data"]
        kind = event["type"]
        if (event["topic"] != "orderbook.200.TSLAUSDT" or book["s"] != "TSLAUSDT"
                or kind not in ("snapshot", "delta")):
            raise ValueError("unexpected Bybit market or message")
        ts, cts, update, seq = event["ts"], event["cts"], book["u"], book["seq"]
        if (type(ts) is not int or type(cts) is not int or type(update) is not int or type(seq) is not int
                or ts <= 0 or cts <= 0 or update <= 0 or ts < previous_publish or cts < previous_venue):
            raise ValueError("invalid or reversed Bybit clock or update ID")
        previous_publish, previous_venue = ts, cts
        received = max(ts, cts)
        if received > upper:
            break
        if not last_update and kind != "snapshot":
            raise ValueError("Bybit tape must start with a snapshot")
        if kind == "snapshot":
            bid, ask = DepthSide(-1), DepthSide(1)
            synced = True
            audit["snapshots"] += 1
        elif update != last_update + 1 or seq < last_seq:
            # Treat a discontinuity as unobservable until a full replacement.
            # 'seq' is a cross-stream counter, so jumps forward are expected.
            audit["sequence_gaps"] += 1
            synced = False
        last_update, last_seq = update, seq
        if synced:
            _apply(bid, book["b"])
            _apply(ask, book["a"])
        if received < lower:
            continue
        audit["late_engine"] += cts > ts
        if synced:
            b, bs = bid.best()
            a, az = ask.best()
            if not bs or not az:
                audit["empty"] += 1
            elif b >= a:
                audit["crossed"] += 1
            else:
                rows.append((cts * US_PER_MS, received * US_PER_MS, b, a, bs, az))
                continue
        else:
            audit["unsynced"] += 1
        rows.append((cts * US_PER_MS, received * US_PER_MS, np.nan, np.nan, 0., 0.))
    quotes = np.array(rows, dtype=QUOTE_DTYPE)
    times = quotes["receive"]
    core = quotes[(times >= start_ms * US_PER_MS) & (times < stop_ms * US_PER_MS)]
    if len(core) < 2 or not np.isfinite(core["bid"]).any():
        raise ValueError("no usable Bybit regular session")
    spacing = np.diff(core["receive"]) / US_PER_MS
    audit.update(rows=len(rows), session_rows=len(core), valid_session_rows=int(np.isfinite(core["bid"]).sum()),
                 median_spacing_ms=float(np.median(spacing)), max_spacing_ms=float(spacing.max()),
                 median_publish_lag_ms=float(np.median(core["receive"] - core["venue"]) / US_PER_MS))
    return quotes, audit


def load(root: Path, day: str, *, download=False):
    """Read the public daily ZIP, returning 09:35–15:55 New York plus five seconds per side."""
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("use YYYY-MM-DD")
    member = f"{day}_TSLAUSDT_ob200.data"
    path = root / DIRECTORY / (member + ".zip")
    url = BASE + path.name
    fetch = download and not path.exists()
    if fetch:
        with urlopen(url, timeout=90) as reply:
            if reply.status != 200:
                raise ValueError("expected complete Bybit archive")
            raw = reply.read(MAX_ZIP + 1)
    else:
        with path.open("rb") as stream:
            raw = stream.read(MAX_ZIP + 1)
    if len(raw) > MAX_ZIP:
        raise ValueError("oversized Bybit archive")
    start, stop = (timestamp(day, h, m) // US_PER_MS for h, m in ((9, 35), (15, 55)))
    with ZipFile(io.BytesIO(raw)) as archive:
        if archive.namelist() != [member] or archive.getinfo(member).file_size > MAX_MEMBER:
            raise ValueError("unexpected Bybit archive member")
        with archive.open(member) as stream:
            quotes, audit = _book(stream, start, stop)
            # Finish the member to validate its ZIP CRC, including the unused tail.
            while stream.read(1024**2):
                pass
    if fetch:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(raw)
    audit.update(day=day, file=path.relative_to(root).as_posix(), url=url, bytes=len(raw),
                 sha256=hashlib.sha256(raw).hexdigest())
    return quotes, audit
