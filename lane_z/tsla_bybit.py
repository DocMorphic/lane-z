"""Rebuild receipt-time Bybit TSLAUSDT quotes for independent paper signal checks."""

import math
from datetime import UTC, date, datetime
from itertools import groupby
from pathlib import Path

import numpy as np

from .archive import DepthSide
from .data import QUOTE_DTYPE, US_PER_HOUR
from .tsla_cryptohft import _clock, _parquet, _rows, _source


SYMBOL = "TSLAUSDT"
COLUMNS = (
    "received_time", "event_time", "transaction_time", "event_type",
    "first_update_id", "final_update_id", "prev_final_update_id", "last_update_id",
    "side", "price", "quantity",
)


def _apply(book, message, kind):
    seen = set()
    for *_, side, raw_price, raw_size in message:
        price, size = float(raw_price), float(raw_size)
        if side == "noop" and kind == "update" and price == size == 0 and not seen:
            seen.add("noop")
            continue
        if side not in book or "noop" in seen or (side, price) in seen:
            raise ValueError("invalid or duplicate Bybit book level")
        if price <= 0 or size < 0 or not math.isfinite(price + size) or (kind == "snapshot" and not size):
            raise ValueError("invalid Bybit price or quantity")
        seen.add((side, price))
        book[side].apply(price, size)
    bid, bid_size = book["bid"].best()
    ask, ask_size = book["ask"].best()
    if not bid < ask:
        raise ValueError("crossed or incomplete Bybit order book")
    return bid, ask, bid_size, ask_size


def _hour(messages, start, previous_ids):
    observations = []
    last_ids = None
    last_receipt = 0
    for key, group in groupby(messages, key=lambda row: row[:8]):
        received_ns, event, transaction, kind, first, final, previous, sequence = key
        _, received = _clock(received_ns, event, start, "Bybit")
        if received_ns < last_receipt:
            raise ValueError("Bybit receipt clock reversed")
        if previous is not None or not final or final < 1 or not sequence or sequence < 1:
            raise ValueError("invalid Bybit update IDs")
        seed = kind == "snapshot" and transaction is None and received_ns == start * 1_000
        if kind == "snapshot" and first is None:
            if seed and (last_ids or (previous_ids and previous_ids != (final, sequence))):
                raise ValueError("Bybit hourly checkpoint disagrees with prior hour")
            book = {"bid": DepthSide(-1), "ask": DepthSide(1)}
        elif kind == "update" and last_ids:
            # Bybit 'u' increments by one. Its cross-sequence 'seq' may skip.
            if first != final or final != last_ids[0] + 1 or sequence <= last_ids[1]:
                raise ValueError("Bybit update sequence gap or reversal")
        else:
            raise ValueError("invalid Bybit message or missing starting snapshot")
        levels = _apply(book, group, kind)
        last_receipt, last_ids = received_ns, (final, sequence)
        if seed:
            # Vendor checkpoints initialize depth but convey no new observation.
            continue
        venue, _ = _clock(received_ns, transaction, start, "Bybit")
        if transaction > event or (observations and venue < observations[-1][0]):
            raise ValueError("invalid Bybit matching-engine clock")
        observations.append((venue, received, *levels))
    if len(observations) < 2:
        raise ValueError("insufficient Bybit quotes for the hour")
    return np.array(observations, dtype=QUOTE_DTYPE), last_ids


def bybit_quotes(root, day, hours):
    """Load consecutive UTC hours from CryptoHFTData, returning quotes and input hashes."""
    root = Path(root)
    day = date.fromisoformat(day).isoformat()
    midnight = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()) * 1_000_000
    hours = tuple(hours)
    if not hours or any(type(hour) is not int or hour not in range(24) for hour in hours):
        raise ValueError("expected Bybit UTC hours from 0 to 23")
    if hours != tuple(range(hours[0], hours[-1] + 1)):
        raise ValueError("Bybit UTC hours must be consecutive and ascending")
    parts, hashes, previous_ids = [], {}, None
    for hour in hours:
        path = root / "bybit" / day / f"{hour:02d}" / f"{SYMBOL}_orderbook.parquet"
        messages = _rows(_parquet(path, SYMBOL), COLUMNS)
        part, previous_ids = _hour(messages, midnight + hour * US_PER_HOUR, previous_ids)
        if parts and part["venue"][0] < parts[-1]["venue"][-1]:
            raise ValueError("Bybit matching-engine clock reversed across hours")
        parts.append(part)
        source = _source(root, path)
        hashes[source["file"]] = source["sha256"]
    return np.concatenate(parts), hashes
