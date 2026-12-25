"""Reprice the V2 open with venue best quotes and compare a five-second breakout."""

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from .data import US_PER_MS, Book
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS, price_limit
from .tsla_arrival import event_priority_stress, stale_liquidity_stress
from .tsla_cadence import CADENCE_MS, DEVELOPMENT, RECHECK, TARDIS_CHECK, window_bounds
from .tsla_events import EventReplay
from .tsla_execution import EXECUTION, SYMBOL, execution_summary, published_model
from .tsla_latency import DELAY_MS, DELAY_WEIGHTS, LatencyReplay
from .tsla_open_data import DIAGNOSTIC, EARLY, opening_inputs
from .tsla_robustness import CHECK_MS, HOLD_MS, summarize_period
from .tsla_touch import touch_states
from .tsla_v2 import HALF_DAY, TSLA_MODEL_SHA256
from .tsla_value import control, fair_orders, matched, opening_breakout


GROUPS = {
    "development": ("cryptohft", DEVELOPMENT),
    "recheck": ("cryptohft", RECHECK),
    "diagnostic": ("cryptohft", DIAGNOSTIC),
    "half-day": ("cryptohft", (HALF_DAY,)),
    "tardis": ("tardis", TARDIS_CHECK),
    "early": ("tardis", EARLY),
}
EXEC = replace(EXECUTION, hold_ms=HOLD_MS)
SEEDS = range(32)


class OpeningOrders:
    """Bind the time-indexed entry limits to one fixed or variable replay clock."""

    def bind(self, orders, fixed_exit, *, guarded=True):
        self.cushions = dict(zip(self.entries, orders.cushion_bps[self.selection]))
        self.fixed_exit = fixed_exit
        return self.policy(orders.signals, guarded=guarded)

    def entry_limit(self, index, side, reference):
        return price_limit(reference, side, self.cushions[index])

    def exit_send_index(self, index, side):
        if self.fixed_exit:
            return self.scheduled(self.arrival[index] + CHECK_MS * US_PER_MS)
        return super().exit_send_index(index, side)


class FixedReplay(OpeningOrders, EventReplay):
    pass


class MixedReplay(OpeningOrders, LatencyReplay):
    pass


def policies(day, rows, books, bybit, reference, development):
    """Only the fixed five-second breakout travels to the earlier, model-free set."""
    persistent = opening_breakout(day, rows, books, bybit, EXEC, persistent=True)
    tight = replace(persistent, cushion_bps=np.full_like(persistent.cushion_bps, ENTRY_LIMIT_BPS))
    rules = {"v3": (persistent, True), "v3_tight": (tight, True)}
    if reference is None:
        return rules
    v2 = control(day, rows, books, bybit, EXEC, reference)
    rules["v2_bybit"] = (v2, False)
    if development:
        gap = fair_orders(day, rows, books, bybit, EXEC)
        fixed = replace(gap, cushion_bps=np.full_like(gap.cushion_bps, ENTRY_LIMIT_BPS))
        breakout = opening_breakout(day, rows, books, bybit, EXEC)
        fade = opening_breakout(day, rows, books, bybit, EXEC, persistent=True, fade=True)
        rules.update({
            "v2_with_gap": (matched(v2, gap), False), "gap_fixed": (fixed, False),
            "gap_flexible": (gap, False), "breakout": (breakout, False),
            "breakout_5s": (breakout, True), "persistent": (persistent, False),
            "fade": (fade, False), "fade_5s": (fade, True),
        })
    return rules


def ledger(result, states, orders, books):
    clocks = np.array([s.venue for s in states], dtype=np.int64)
    trades = []
    for trade in result.trades:
        index = np.searchsorted(clocks, trade.entry_time, side="right") - 1
        query = np.array([trade.decision])
        quote, valid = books[SYMBOL].asof(query, EXEC.max_venue_age_ms * US_PER_MS)
        if index < 0 or not valid[0]:
            raise ValueError("trade missing decision quote or arrival book")
        reference = quote["ask" if trade.side > 0 else "bid"][0]
        offset = np.searchsorted(orders.signals.times, trade.decision)
        limit = price_limit(reference, trade.side, orders.cushion_bps[offset])
        trades.append({
            **asdict(trade), "net_usd": trade.net_usd, "entry_limit": float(limit),
            "arrival_book_age_ms": (trade.entry_time - int(clocks[index])) / US_PER_MS,
        })
    return {**execution_summary([result]), "trades": trades}


def audit_original(trades, quotes):
    """Compare old entries to an exchange-clock BBO. Never select orders with this."""
    if not trades:
        return []
    arrival = np.array([t["entry_time"] for t in trades])
    q, valid = Book.executed(quotes).asof(arrival, EXEC.max_venue_age_ms * US_PER_MS)
    checks = []
    for trade, quote, ok in zip(trades, q, valid):
        side = trade["side"]
        touch = quote["ask" if side > 0 else "bid"]
        checks.append({
            "decision": trade["decision"], "venue": int(quote["venue"]) if ok else None,
            "touch": float(touch) if ok else None,
            "within_limit": bool(side * (touch - trade["entry_limit"]) <= 0) if ok else None,
        })
    return checks


def day_replay(day, data, source, reference, development):
    rows, snapshots, prints, hashes, bybit = data
    books = {k: Book.observed(q) for k, q in rows.items()}
    quotes = rows[SYMBOL]
    states = touch_states(snapshots, quotes) if source == "tardis" else snapshots
    _, start, stop, _ = window_bounds(day, "open")
    if not states or states[0].venue > start or states[-1].venue < stop:
        raise ValueError(f"{day}: execution tape does not bracket the open")
    daily = {"sha256": hashes, "rules": {}}
    totals, mixed = {}, {}
    for name, (orders, fixed) in policies(day, rows, books, bybit, reference, development).items():
        signals = orders.signals
        report = {"signals": len(signals.times), "runs": {}}

        def record(key, replay, tape):
            sim, direction = replay.bind(orders, fixed)
            result = sim.run(direction)
            totals[name, key] = result
            report["runs"][key] = ledger(result, tape, orders, books)

        primary = FixedReplay(day, books, signals, stop, stop, EXEC, states, prints)
        record("500ms", primary, states)
        record("priority", event_priority_stress(primary), states)
        record("expiry", stale_liquidity_stress(primary), states)
        slow = FixedReplay(day, books, signals, stop, stop, replace(EXEC, delay_ms=750), states, prints)
        record("750ms", slow, states)
        if source == "tardis" and snapshots:
            prior = FixedReplay(day, books, signals, stop, stop, EXEC, snapshots, prints)
            record("depth_only", prior, snapshots)
            report["depth_only_bbo_audit"] = audit_original(report["runs"]["depth_only"]["trades"], quotes)
        if name in ("v2_bybit", "v3"):
            mixed[name] = []
            for seed in SEEDS:
                replay = MixedReplay(day, books, signals, stop, stop, EXEC, states, prints, seed=seed)
                sim, direction = replay.bind(orders, fixed)
                mixed[name].append(sim.run(direction))
        daily["rules"][name] = report
    return daily, totals, mixed


def delay_summary(paths):
    """One net result per seed over the same dates. Never count them as more dates."""
    rows = []
    for seed, days in enumerate(zip(*paths, strict=True)):
        stats = execution_summary(days)
        rows.append({"seed": seed, "scoreable": stats["scoreable"], "fills": stats["round_trips"],
                     "net_usd": stats["net_usd"] if stats["scoreable"] else None})
    net = [r["net_usd"] for r in rows if r["scoreable"]]
    result = {"paths": rows, "scoreable": len(net) == len(SEEDS)}
    if result["scoreable"]:
        result.update({"positive_paths": sum(v > 0 for v in net),
                       "min_net_usd": min(net), "median_net_usd": float(np.median(net)), "max_net_usd": max(net)})
    return result


def study(root, group):
    source, days = GROUPS[group]
    reference = None
    if group != "early":
        raw = Path("results/tsla-execution-500ms.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != TSLA_MODEL_SHA256:
            raise ValueError("unexpected frozen TSLA model")
        _, reference, _ = published_model(json.loads(raw))
    out = {
        "mode": "paper_only_archive_replay", "symbol": "xyz:TSLA", "group": group,
        "source": source, "v2_model_sha256": TSLA_MODEL_SHA256 if reference else None,
        "execution_book": {"early": "best_quotes", "tardis": "depth_plus_best_quotes"}.get(group, "snapshots"),
        "v3": {"order_delay_ms": EXEC.delay_ms, "entry_limit_bps": EXIT_LIMIT_BPS, "hold_ms": CHECK_MS,
               "decision_ms": CADENCE_MS, "notional_usd": EXEC.notional_usd,
               "fee_bps_per_leg": EXEC.fee_bps, "slippage_bps_per_leg": EXEC.slippage_bps},
        "jitter": {"delays_ms": DELAY_MS, "weights": DELAY_WEIGHTS, "ack_ms": EXEC.delay_ms},
        "summary": {}, "by_day": {},
    }
    groups, paths = defaultdict(list), defaultdict(list)
    for day in days:
        data = opening_inputs(root, day, source)
        daily, results, mixed = day_replay(day, data, source, reference, group == "development")
        out["by_day"][day] = daily
        for key, result in results.items():
            groups[key].append(result)
        for key, runs in mixed.items():
            paths[key].append(runs)
    for (name, scenario), results in groups.items():
        stats = summarize_period(results, EXEC)
        stats.pop("early_closes", None)
        out["summary"].setdefault(name, {})[scenario] = stats
    out["delay_sensitivity"] = {name: delay_summary(runs) for name, runs in paths.items()}
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--group", required=True, choices=GROUPS)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = study(args.root, args.group)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
