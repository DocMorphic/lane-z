"""Read hourly CryptoHFTData snapshots, quotes, and trades for TSLA paper replay."""

import hashlib
import math
from datetime import UTC, date, datetime
from itertools import groupby
from pathlib import Path
from urllib.parse import quote

import numpy as np

from .archive import DEPTH_COLUMNS, DepthSide
from .data import QUOTE_DTYPE, US_PER_HOUR, US_PER_MS, timestamp
from .tsla_depth_data import AggressiveTrade, DepthState


HL = "hyperliquid_futures"
BN = "binance_futures"
HL_SYMBOLS = ("TSLA", "XYZ100", "AAPL", "MSFT")
BN_SYMBOL = "TSLAUSDT"
TRADE_COLUMNS = ("received_time", "trade_time", "trade_id", "price", "quantity", "is_buyer_maker")
BINANCE_COLUMNS = DEPTH_COLUMNS[:4] + ("first_update_id",) + DEPTH_COLUMNS[4:]


def _parquet(path, symbol):
    import pyarrow.parquet as parquet

    reader = parquet.ParquetFile(path)
    if not reader.metadata.num_rows:
        raise ValueError(f"{path.name}: empty Parquet tape")
    for batch in reader.iter_batches(columns=["symbol"]):
        if batch.column(0).unique().to_pylist() != [symbol]:
            raise ValueError(f"{path.name}: unexpected archived symbol")
    return reader


def _values(column):
    # Avoid per-row Arrow scalar conversion on the millions of repeated
    # levels. Mixed-null integer columns must keep None and exact 64-bit IDs.
    if column.null_count == len(column):
        return [None] * len(column)
    if column.null_count:
        return column.to_pylist()
    return column.to_numpy(zero_copy_only=False).tolist()


def _rows(reader, columns):
    for batch in reader.iter_batches(columns=columns):
        yield from zip(*(_values(column) for column in batch.columns))


def _source(root, path):
    name = path.relative_to(root).as_posix()
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"file": name, "bytes": path.stat().st_size, "sha256": digest,
            "url": "https://api.cryptohftdata.com/v1/download?file=" + quote(name, safe="/")}


def _receipt_us(received_ns, ceil_receipts):
    # A decision exactly on the microsecond must not see a later message.
    return (received_ns + (999 if ceil_receipts else 0)) // 1_000


def _clock(received_ns, venue_ms, start, name, *, ceil_receipts=False):
    if received_ns is None or venue_ms is None:
        raise ValueError(f"{name}: missing archive timestamp")
    venue = venue_ms * US_PER_MS
    # Check the raw tape first. Rounding can move the last receipt into the
    # next hour or hide an exchange timestamp just after the actual receipt.
    if not start * 1_000 <= received_ns < (start + US_PER_HOUR) * 1_000 or not 0 < venue * 1_000 <= received_ns:
        raise ValueError(f"{name}: quote or trade outside the archive clock bounds")
    return venue, _receipt_us(received_ns, ceil_receipts)


def _price_quantity(raw_price, raw_quantity, path):
    price, quantity = float(raw_price), float(raw_quantity)
    if not math.isfinite(price) or not math.isfinite(quantity) or min(price, quantity) <= 0:
        raise ValueError(f"{path.name}: invalid price or quantity")
    return price, quantity


def _lots(quantity, path):
    amount = quantity * 1_000
    lots = round(amount)
    if lots <= 0 or not math.isclose(amount, lots, rel_tol=0, abs_tol=1e-7):
        raise ValueError(f"{path.name}: quantity outside the TSLA lot grid")
    return lots


def _hl_hour(path, symbol, start, *, ceil_receipts=False):
    reader = _parquet(path, f"xyz:{symbol}")
    observations, states = [], []
    previous_receipt = previous_venue = 0
    receipt_reversals = venue_reversals = seeds = empty_messages = 0
    rows = _rows(reader, DEPTH_COLUMNS)
    for (received_ns, event, transaction, kind, _, _), group in groupby(rows, lambda row: row[:6]):
        venue, received = _clock(received_ns, event if transaction is None else transaction, start, path.name,
                                 ceil_receipts=ceil_receipts)
        receipt_reversals += received_ns < previous_receipt
        venue_reversals += venue < previous_venue
        previous_receipt, previous_venue = received_ns, venue
        if kind != "snapshot":
            raise ValueError(f"{path.name}: Hyperliquid archive is not full snapshots")
        book = {"bid": {}, "ask": {}}
        empty = False
        for *_, side, raw_price, raw_size in group:
            if side == "noop":
                if empty or book["bid"] or book["ask"]:
                    raise ValueError(f"{path.name}: mixed empty and priced snapshot rows")
                empty = True
                continue
            if empty:
                raise ValueError(f"{path.name}: mixed empty and priced snapshot rows")
            price, size = _price_quantity(raw_price, raw_size, path)
            if side not in book or price in book[side]:
                raise ValueError(f"{path.name}: invalid side or duplicate snapshot level")
            book[side][price] = size
        if received_ns == start * 1_000 and venue < start:
            # The vendor inserts the previous book at the start of each hour.
            seeds += 1
            continue
        if empty:
            empty_messages += 1
            observations.append((venue, received, np.nan, np.nan, 0.0, 0.0))
            if symbol == "TSLA":
                states.append(DepthState(venue, received, (), ()))
            continue
        if not book["bid"] or not book["ask"]:
            raise ValueError(f"{path.name}: incomplete depth snapshot")
        bids = sorted(book["bid"].items(), reverse=True)[:5]
        asks = sorted(book["ask"].items())[:5]
        if bids[0][0] >= asks[0][0]:
            raise ValueError(f"{path.name}: crossed depth snapshot")
        observations.append((venue, received, bids[0][0], asks[0][0], bids[0][1], asks[0][1]))
        if symbol == "TSLA":
            states.append(DepthState(
                venue, received,
                tuple((price, _lots(size, path)) for price, size in bids),
                tuple((price, _lots(size, path)) for price, size in asks),
            ))
    if len(observations) < 2:
        raise ValueError(f"{path.name}: no usable hourly snapshot bracket")
    audit = {"raw_rows": reader.metadata.num_rows, "seed_snapshots_removed": seeds,
             "empty_messages": empty_messages,
             "file_receipt_reversals": receipt_reversals, "file_venue_reversals": venue_reversals}
    return np.array(observations, dtype=QUOTE_DTYPE), states, audit


def _binance_hour(path, start, *, ceil_receipts=False):
    reader = _parquet(path, BN_SYMBOL)
    observations = []
    previous_receipt = 0
    last_id = None
    bridge_pending = False
    audit = {"raw_rows": reader.metadata.num_rows, "snapshots": 0,
             "seed_snapshots_removed": 0, "pre_bridge_updates_discarded": 0, "sequence_bridges": 0}
    rows = _rows(reader, BINANCE_COLUMNS)
    for (received_ns, event, transaction, kind, first, final, previous), group in groupby(rows, lambda row: row[:7]):
        venue, received = _clock(received_ns, event if transaction is None else transaction, start, path.name,
                                 ceil_receipts=ceil_receipts)
        buffered = received_ns < previous_receipt and kind == "update" and bridge_pending
        if (received_ns < previous_receipt and not buffered) or final is None or final <= 0:
            raise ValueError(f"{path.name}: invalid Binance receipt clock or update ID")
        previous_receipt = max(previous_receipt, received_ns)
        if kind == "snapshot":
            bid, ask = DepthSide(-1), DepthSide(1)
            bridge_pending = True
            audit["snapshots"] += 1
        elif kind != "update" or last_id is None or first is None or not 0 < first <= final:
            raise ValueError(f"{path.name}: invalid Binance sequence or missing snapshot")
        elif bridge_pending:
            # The first update can overlap the book snapshot's last applied ID.
            if final <= last_id:
                audit["pre_bridge_updates_discarded"] += 1
                continue
            if previous != last_id and not first <= last_id <= final:
                raise ValueError(f"{path.name}: no Binance bridge from {last_id} to {first}–{final}")
            if buffered:
                # The stream update was buffered before the REST snapshot.
                # Its reconstructed quote is only available after both arrive.
                audit["buffered_bridge_updates"] = audit.get("buffered_bridge_updates", 0) + 1
                received = _receipt_us(previous_receipt, ceil_receipts)
            bridge_pending = False
            audit["sequence_bridges"] += 1
        elif previous != last_id or final <= last_id:
            raise ValueError(f"{path.name}: Binance sequence gap after {last_id}")
        for *_, side, raw_price, raw_quantity in group:
            if side == "noop" and kind == "update":
                continue
            price, size = float(raw_price), float(raw_quantity)
            if side not in ("bid", "ask") or not math.isfinite(price + size) or price <= 0 or size < 0:
                raise ValueError(f"{path.name}: invalid Binance depth level")
            (bid if side == "bid" else ask).apply(price, size)
        last_id = final
        if kind == "snapshot" and received_ns == start * 1_000 and venue < start:
            audit["seed_snapshots_removed"] += 1
            continue
        best_bid, bid_size = bid.best()
        best_ask, ask_size = ask.best()
        observations.append((venue, received, best_bid, best_ask, bid_size, ask_size))
    if len(observations) < 2 or not audit["sequence_bridges"]:
        raise ValueError(f"{path.name}: no usable Binance quote bracket")
    quotes = np.array(observations, dtype=QUOTE_DTYPE)
    audit["file_venue_reversals"] = int((np.diff(quotes["venue"]) < 0).sum())
    return quotes, audit


def _trade_hour(path, start, prints, *, ceil_receipts=False):
    reader = _parquet(path, "xyz:TSLA")
    duplicate_count = 0
    for received_ns, venue_ms, identifier, raw_price, raw_size, buyer_maker in _rows(reader, TRADE_COLUMNS):
        venue, received = _clock(received_ns, venue_ms, start, path.name, ceil_receipts=ceil_receipts)
        price, size = _price_quantity(raw_price, raw_size, path)
        if identifier is None or identifier <= 0 or not isinstance(buyer_maker, bool):
            raise ValueError(f"{path.name}: invalid trade ID or aggressor side")
        trade = AggressiveTrade(venue, received, -1 if buyer_maker else 1, price, _lots(size, path))
        key = venue, identifier
        existing = prints.get(key)
        if existing is not None:
            duplicate_count += 1
            if (existing.venue, existing.side, existing.price, existing.lots) != (
                trade.venue, trade.side, trade.price, trade.lots,
            ):
                raise ValueError(f"{path.name}: conflicting duplicate trade {identifier}")
            if existing.receipt <= trade.receipt:
                continue
        prints[key] = trade
    return {"raw_rows": reader.metadata.num_rows, "duplicate_trade_rows": duplicate_count}


def _quote_audit(quotes):
    spacing = np.diff(quotes["receive"]) / US_PER_MS
    age = (quotes["receive"] - quotes["venue"]) / US_PER_MS
    return {
        "quote_messages": len(quotes),
        "first_receipt_unix_us": int(quotes[0]["receive"]),
        "last_receipt_unix_us": int(quotes[-1]["receive"]),
        "median_receipt_spacing_ms": float(np.median(spacing)),
        "p90_receipt_spacing_ms": float(np.quantile(spacing, 0.9)),
        "median_observed_age_ms": float(np.median(age)),
        "p90_observed_age_ms": float(np.quantile(age, 0.9)),
    }


def load_archive(root: Path, day: str, *, opening_only=False, ceil_receipts=False):
    """Load the complete session or only the hour containing the US equity open.

    Set ceil_receipts=True for the first microsecond at which each message
    was available. The default retains V1–V3's historical timestamp flooring.
    """
    root = Path(root)
    day = date.fromisoformat(day).isoformat()
    start_utc = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()) * 1_000_000
    first_hour = (timestamp(day, 9, 35) - start_utc) // US_PER_HOUR
    last_hour = (timestamp(day, 15, 57) - start_utc) // US_PER_HOUR
    hours = (first_hour,) if opening_only else tuple(range(first_hour, last_hour + 1))
    jobs = []
    for hour in hours:
        for exchange, symbol, kind in (
            *((HL, f"xyz:{name}", "orderbook") for name in HL_SYMBOLS),
            (BN, BN_SYMBOL, "orderbook"), (HL, "xyz:TSLA", "trades"),
        ):
            path = root / exchange / day / f"{hour:02d}" / f"{symbol}_{kind}.parquet"
            jobs.append((start_utc + hour * US_PER_HOUR, exchange, symbol, kind, path))
    missing = [path.relative_to(root).as_posix() for _, _, _, _, path in jobs if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"{day}: incomplete archive, missing {', '.join(missing)}")
    quote_parts = {symbol: [] for symbol in (*HL_SYMBOLS, BN_SYMBOL)}
    states, prints, files = [], {}, []
    for start, exchange, symbol, kind, path in jobs:
        if kind == "trades":
            detail = _trade_hour(path, start, prints, ceil_receipts=ceil_receipts)
        elif exchange == BN:
            quotes, detail = _binance_hour(path, start, ceil_receipts=ceil_receipts)
            quote_parts[symbol].append(quotes)
        else:
            key = symbol.removeprefix("xyz:")
            quotes, hourly_states, detail = _hl_hour(path, key, start, ceil_receipts=ceil_receipts)
            quote_parts[key].append(quotes)
            states.extend(hourly_states)
        files.append({**_source(root, path), **detail})
    quotes = {}
    for symbol, parts in quote_parts.items():
        rows = np.concatenate(parts)
        quotes[symbol] = rows[np.argsort(rows["receive"], kind="stable")]
    states.sort(key=lambda state: (state.venue, state.receipt))
    for previous, state in zip(states, states[1:]):
        if previous.venue == state.venue and (previous.bids, previous.asks) != (state.bids, state.asks):
            raise ValueError("ambiguous TSLA depth at one venue timestamp")
    trades = sorted(prints.values(), key=lambda trade: (trade.venue, trade.receipt))
    audit = {
        "day": day, "source": "CryptoHFTData public hourly Parquet",
        **({"receipt_rounding": "ceil_us"} if ceil_receipts else {}),
        "hours_utc": list(hours), "files": files,
        "quote_coverage": {symbol: _quote_audit(rows) for symbol, rows in quotes.items()},
        "tsla_depth_snapshots": len(states), "tsla_unique_aggressor_prints": len(trades),
    }
    return quotes, states, trades, audit
