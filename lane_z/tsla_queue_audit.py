"""Measure passive and marketable order errors from sampling a verified TSLA book."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path

import numpy as np

from .data import QUOTE_DTYPE, US_PER_MS, Book
from .model import Features
from .replay import ENTRY_LIMIT_BPS, Session, price_limit
from .tsla_depth import DepthReplay, top_quote
from .tsla_depth_data import LOTS_PER_UNIT, AggressiveTrade, DepthState
from .tsla_execution import EXECUTION


SAMPLE_MS = 500
POLL_MS = 50
DELAY_MS = 500
COIN = "xyz:TSLA"
SIDES = ("B", "A")
DIGESTS = {
    "l4_checkpoints": "4d3f2de6c409fe189d5c1af330102988374d09fbcc7641199cdc19800ed9d18f",
    "l4_orderbook": "1a366caca550d7cd1c40fb3b0482f4ecefe4dbf3c093649148e7cc99bb98d24c",
    "trades": "ddc1da7d7985c8fca6f115c56519ea9e347510c312fb0f97b3d2508b1d84ffb7",
}


def _lots(value):
    scaled = float(value) * LOTS_PER_UNIT
    if scaled <= 0 or abs(scaled - round(scaled)) > 1e-7:
        raise ValueError("invalid TSLA size")
    return round(scaled)


def checkpoint(data):
    orders = {}
    for side, entries in zip(SIDES, json.loads(data), strict=True):
        for _, order in entries:
            oid = int(order["oid"])
            if order["coin"] != COIN or order["side"] != side or oid in orders:
                raise ValueError("inconsistent checkpoint")
            orders[oid] = side, float(order["limitPx"]), _lots(order["sz"])
    return orders


def _apply(orders, levels, row):
    oid, side, price = row["oid"], row["side"], row["price"]
    action = row["diff_type"]
    prior = orders.get(oid)
    if action not in ("new", "update", "remove") or (action == "new") != (prior is None):
        raise ValueError("unknown or conflicting order")
    if prior is not None:
        if prior[:2] != (side, price):
            raise ValueError("order changed sides or price")
        levels[side][price] -= prior[2]
        if levels[side][price] == 0:
            del levels[side][price]
        del orders[oid]
    if action != "remove":
        # Fully executed orders may report a zero-size update before removal.
        lots = 0 if action == "update" and row["new_size"] == 0 else _lots(row["new_size"])
        orders[oid] = side, price, lots
        if lots:
            levels[side][price] += lots


def _snapshot(levels):
    return {s: {px: levels[s][px] for px in sorted(levels[s], reverse=s == "B")[:5]} for s in SIDES}


def compare(side, limit, sample, full, stats):
    """Compare acceptance and displayed lots at the exact same limit on both tapes."""
    stats["probes"] += 1
    if side == "B":
        reject = limit >= min(full["A"])
        apparent = limit >= min(sample["A"])
        covered = limit >= min(sample["B"])
    else:
        reject = limit <= max(full["B"])
        apparent = limit <= max(sample["B"])
        covered = limit <= max(sample["A"])
    stats["l4_rejections"] += int(reject)
    stats["sample_rejections"] += int(apparent)
    stats["missed_rejections"] += int(reject and not apparent)
    stats["false_rejections"] += int(apparent and not reject)
    if reject or apparent:
        return
    if not covered:
        stats["queue_beyond_five_levels"] += 1
        return
    stats["comparable_queues"] += 1
    delta = sample[side].get(limit, 0) - full[side].get(limit, 0)
    stats["queue_underestimates"] += int(delta < 0)
    stats["queue_overestimates"] += int(delta > 0)
    stats["absolute_queue_error_lots"] += abs(delta)


def paired_prints(rows, changes, first, last):
    """Keep one taker per trade after verifying the opposite resting order."""
    updates = {(x["block_time"], x["oid"], x["side"], x["price"]) for x in changes
               if x["diff_type"] in ("update", "remove")}
    pairs = defaultdict(list)
    for row in rows:
        if first < row["timestamp"] <= last:
            pairs[row["trade_id"]].append(row)
    prints = []
    for pair in pairs.values():
        if len(pair) != 2 or {x["crossed"] for x in pair} != {False, True}:
            raise ValueError("unpaired trade")
        maker, taker = sorted(pair, key=lambda x: x["crossed"])
        if ({maker["side"], taker["side"]} != set(SIDES) or maker["coin"] != COIN
                or any(maker[k] != taker[k] for k in ("timestamp", "price", "size", "coin"))
                or (maker["timestamp"], maker["order_id"], maker["side"], maker["price"]) not in updates):
            raise ValueError("trade mismatch with maker or L4 update")
        t = taker["timestamp"] * US_PER_MS
        prints.append(AggressiveTrade(t, t, 1 if taker["side"] == "B" else -1, taker["price"], _lots(taker["size"])))
    return sorted(prints, key=lambda x: x.venue)


def visible_lots(observed, levels):
    """Count all resting lots within each decision limit using the reconstructed order map."""
    amounts = {}
    for sign, side in ((1, "A"), (-1, "B")):
        limit = price_limit(next(iter(observed[side])), sign, ENTRY_LIMIT_BPS)
        amounts[sign] = sum(size for price, size in levels[side].items() if sign * (price - limit) <= 0)
    return amounts


def ioc_audit(snapshots, arrivals, prints):
    """Probe executable size up to the paper budget. No simulated holdings or exits."""
    states = [DepthState(t * US_PER_MS, t * US_PER_MS, tuple(s["B"].items()), tuple(s["A"].items()))
              for t, s in snapshots.items()]
    book = Book.observed(np.array([top_quote(s) for s in states], dtype=QUOTE_DTYPE))
    grid = (np.array(list(arrivals)) - DELAY_MS) * US_PER_MS
    observed, valid = book.asof(grid, SAMPLE_MS * US_PER_MS)
    if not valid.all() or DELAY_MS != EXECUTION.delay_ms:
        raise ValueError("invalid decision grid")
    empty = np.empty((len(grid), 0))
    features = Features(empty, empty, (observed["bid"] + observed["ask"]) / 2, observed)
    day = datetime.fromtimestamp(next(iter(arrivals)) / 1_000, UTC).date().isoformat()
    session = Session(day, "TSLA", grid, states[-1].venue, features, book)
    result = {"entry_limit_bps": ENTRY_LIMIT_BPS, "notional_usd": EXECUTION.notional_usd,
              "verified_prints": len(prints)}
    for label, trades in (("sample_only", ()), ("sample_with_prints", prints)):
        sim = DepthReplay(session, EXECUTION, states, trades)
        if not sim.valid.all():
            raise ValueError("missing arrival coverage")
        stats = Counter()
        for i, depth in enumerate(arrivals.values()):
            for sign, field in ((1, "ask"), (-1, "bid")):
                price = observed[field][i]
                limit = price_limit(price, sign, ENTRY_LIMIT_BPS)
                requested = int(EXECUTION.notional_usd / price / EXECUTION.lot_size)
                filled, _ = sim.cross(i, sign, limit, requested)
                available = min(depth[sign], requested)
                marketable, actual = bool(filled), bool(available)
                stats["sample_full"] += filled == requested
                stats["l4_full"] += available == requested
                stats["false_full"] += filled == requested and available < requested
                stats["size_overstated"] += filled > available
                stats["size_understated"] += filled < available
                stats["probes"] += 1
                stats["l4_marketable"] += actual
                stats["sample_marketable"] += marketable
                stats["false_marketable"] += marketable and not actual
                stats["missed_marketable"] += actual and not marketable
        result[label] = dict(stats)
    return result


def audit(checkpoints, changes, prints=(), *, on_state=None):
    """Use complete blocks at or before each grid time. Checkpoints verify all order IDs."""
    if len(checkpoints) < 2:
        raise ValueError("two order checkpoints required")
    begin, end = checkpoints[0], checkpoints[-1]
    orders = dict(begin["orders"])
    levels = {s: Counter() for s in SIDES}
    for side, price, lots in orders.values():
        levels[side][price] += lots
    pending = iter(checkpoints[1:])
    expected = next(pending)
    first, last = begin["timestamp"], end["timestamp"]
    if on_state is not None:
        # Borrow the live levels only until the callback returns.
        on_state(first, levels)
    start = ((first + SAMPLE_MS - 1) // SAMPLE_MS) * SAMPLE_MS
    grid = start
    by_age = {age: Counter(queue_beyond_five_levels=0) for age in range(0, SAMPLE_MS, POLL_MS)}
    snapshots, arrivals = {}, {}
    count = blocks = verified = 0
    previous_time, previous_block = first, begin["last_block_number"]
    for block, events in groupby(changes, key=lambda x: x["block_number"]):
        if block <= begin["last_block_number"] or block > end["last_block_number"]:
            continue
        rows = list(events)
        now = rows[0]["block_time"]
        if now < previous_time or now > last or block <= previous_block:
            raise ValueError("out-of-order block")
        # No diff from this block may affect a probe strictly before its timestamp.
        while grid < now:
            tick = grid - grid % SAMPLE_MS
            if grid == tick:
                snapshots[tick] = _snapshot(levels)
            if grid >= start + DELAY_MS:
                observed = snapshots[tick - DELAY_MS]
                arrivals[grid] = visible_lots(observed, levels)
                for side in SIDES:
                    compare(side, next(iter(observed[side])), snapshots[tick], levels, by_age[grid - tick])
            grid += POLL_MS
        seq = -1
        for row in rows:
            if row["block_time"] != now or row["seq"] <= seq or row["coin"] != COIN:
                raise ValueError("invalid order update sequence")
            seq = row["seq"]
            _apply(orders, levels, row)
        if max(levels["B"]) >= min(levels["A"]):
            raise ValueError("crossed order book")
        if block == expected["last_block_number"]:
            if expected["timestamp"] != now or expected["orders"] != orders:
                raise ValueError("order checkpoint mismatch")
            verified += 1
            expected = next(pending, None)
        if on_state is not None:
            on_state(now, levels)
        previous_time, previous_block = now, block
        count += len(rows)
        blocks += 1
    if expected is not None or grid <= start + DELAY_MS:
        raise ValueError("incomplete checkpoint interval")
    total = Counter()
    for age in by_age.values():
        total.update(age)
    # This final verified state brackets coverage. Every arrival is strictly earlier.
    snapshots[last] = _snapshot(levels)
    return {
        "mode": "paper_only_book_audit", "symbol": COIN,
        "start_unix_ms": first, "stop_exclusive_unix_ms": last,
        "verified_endpoints": verified, "updates": count, "blocks_with_updates": blocks,
        "order_delay_ms": DELAY_MS, "poll_ms": POLL_MS,
        "sample_interval_ms": SAMPLE_MS, "sample_levels": 5, "lots_per_unit": LOTS_PER_UNIT,
        "all": dict(total), "by_snapshot_age_ms": {str(k): dict(v) for k, v in by_age.items()},
        "ioc": ioc_audit(snapshots, arrivals, prints),
    }


def load_sample(root):
    import pyarrow.parquet as pq

    def read(name, columns):
        path = root / f"sample-{name}.parquet"
        if hashlib.sha256(path.read_bytes()).hexdigest() != DIGESTS[name]:
            raise ValueError(f"unverified {name} sample")
        table = pq.read_table(path, columns=columns)
        clock = columns[0]
        return table.set_column(0, clock, table[clock].cast("int64")).to_pylist()

    checkpoints = read("l4_checkpoints", ["timestamp", "coin", "last_block_number", "data"])
    for row in checkpoints:
        if row["coin"] != COIN:
            raise ValueError("unexpected instrument")
        row["orders"] = checkpoint(row.pop("data"))
    changes = read("l4_orderbook", ["block_time", "block_number", "seq", "coin",
                                    "oid", "side", "price", "diff_type", "new_size"])
    trades = read("trades", ["timestamp", "coin", "side", "price", "size", "trade_id", "order_id", "crossed"])
    prints = paired_prints(trades, changes, checkpoints[0]["timestamp"], checkpoints[-1]["timestamp"])
    return checkpoints, changes, prints


def study(root):
    checkpoints, changes, prints = load_sample(root)
    return {**audit(checkpoints, changes, prints), "sha256": DIGESTS,
            "source": "https://0xarchive.io/samples/evaluation/manifest.json"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = study(args.root)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
