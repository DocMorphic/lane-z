"""Offline TSLA paper study of order speed, visible liquidity and Binance pressure."""

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from .data import US_PER_MS
from .model import delta_bps
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS
from .tsla_arrival import LIQUIDITY_AGE_MS, stale_liquidity_stress
from .tsla_blocks import SweepReplay
from .tsla_cadence import CADENCE_MS, FEED_STRESS_MS, ORDER_STRESS_MS, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import polling_signals, visible_mid
from .tsla_execution import execution_summary, published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC, summary
from .tsla_v5 import WAIT_MS
from .tsla_v5_data import EARLY
from .tsla_v6 import load_day, pair, session_dates
from .tsla_v7_flow import MIN_QUEUES, flow, precursor
from .tsla_v7_matched import DELAYS, describe, reprice, starts


class TracedSweep(SweepReplay):
    """The 5 and 30 second timers cover both possible V1 exit submissions."""

    submitted = None

    def _grid(self, decisions, target, sentinel):
        self.checks = self.checks[[0, -1]]
        return super()._grid(decisions, target, sentinel)

    def enter(self, index, side):
        if self.submitted is not None:
            self.submitted.append((int(self.session.grid[index]), int(side)))
        return super().enter(index, side)


def sequential(sim, signals, guard=None):
    """Each run owns a new inventory and pending-order clock."""
    if guard is not None:
        signals = replace(signals, liquid=guard)
    policy, directions = sim.policy(signals, guarded=guard is not None)
    policy.submitted = []
    result = policy.run(directions)
    return result, policy.submitted


def outcome(result):
    return {
        "stats": execution_summary([result]),
        "trades": [{**asdict(t), "net_usd": t.net_usd} for t in result.trades],
    }


def subsequent_move(book, signals):
    """Receipt-time Binance change after each pressure signal. Never a trading input."""
    before = visible_mid(book, signals.times)
    after = visible_mid(book, signals.times + EXEC.delay_ms * US_PER_MS)
    delta = signals.direction * delta_bps(after, before)
    return {
        "signals": len(delta), "unknown": int((~np.isfinite(delta)).sum()),
        "same_direction": int((delta > 0).sum()), "opposite": int((delta < 0).sum()),
        "unchanged": int((delta == 0).sum()), "sum_signed_bps": float(np.nansum(delta)),
    }


def session(day, data, bounds, reference):
    rows, states, prints, blocks, source = data
    warm, start, stop, flat_by = bounds
    daily = {"inputs": source, "runs": {}, "signals": {}, "fixed_orders": []}
    results = {}

    def record(rule, case, run):
        result, submitted = run
        daily["runs"].setdefault(rule, {})[case] = outcome(result)
        results[rule, case] = result
        return submitted

    for lag in (0, FEED_STRESS_MS):
        bn = rows[BN_SYMBOL].copy()
        bn["receive"] += lag * US_PER_MS
        local = {**rows, BN_SYMBOL: bn}
        books = pair(local)
        counts = daily["signals"][str(lag)] = {}

        def simulator(signals, ms):
            return TracedSweep(day, books, signals, stop, flat_by, replace(EXEC, delay_ms=ms),
                               states, prints, blocks=blocks, max_wait_ms=WAIT_MS)

        if reference is not None:
            poll = polling_signals(day, local, reference, EXEC, warm, start, stop)
            change = flow(books, poll.times, poll.direction)["hl_size_change"]
            # The same entry price throughout the window and no net loss of size.
            stable = np.isfinite(change) & (change >= 0)
            counts.update(v1=len(poll.times), stable=int(stable.sum()))
            # Rebuild the 500 ms order list first. Its decisions never drive another
            # portfolio. They only index the isolated entry comparison below.
            for delay in (EXEC.delay_ms, *(d for d in DELAYS if d != EXEC.delay_ms)):
                case = str(delay)
                sim = simulator(poll, delay)
                orders = record("v1_lag" if lag else "v1", case, sequential(sim, poll))
                if not lag:
                    if delay == EXEC.delay_ms:
                        daily["fixed_orders"] = starts(orders, states, books)
                    reprice(sim, daily["fixed_orders"])
                    record("v1_expiry", case, sequential(stale_liquidity_stress(sim), poll))
                if delay == EXEC.delay_ms or (not lag and delay == ORDER_STRESS_MS):
                    record("stable", "lag" if lag else case, sequential(sim, poll, stable))
                del sim

        pressure = precursor(books, start, stop)
        counts["pressure"] = len(pressure.times)
        if not lag:
            daily["subsequent_binance_move"] = subsequent_move(books[BN_SYMBOL], pressure)
        for delay in ((EXEC.delay_ms,) if lag else (EXEC.delay_ms, ORDER_STRESS_MS)):
            sim = simulator(pressure, delay)
            record("pressure", "lag" if lag else str(delay), sequential(sim, pressure))
            del sim
    return daily, results


def study(group, root, clock_root, aws_root, *, supplement_root=None, trade_root=None, days=()):
    if group == "windows":
        from .tsla_v7_windows import WINDOWS, window_data
        if days or trade_root is None:
            raise ValueError("use the two recorded windows and supply their trade root")
        dates = tuple(sorted(WINDOWS))
    elif group == "early":
        if days:
            raise ValueError("the early pressure comparison uses fixed dates")
        dates = EARLY
    else:
        if group not in ("check", "later"):
            raise ValueError("unsupported study")
        dates = session_dates(group, days)
    reference = None
    if group != "early":
        raw = Path("results/tsla-execution-500ms.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != TSLA_MODEL_SHA256:
            raise ValueError("changed V1 forecast")
        _, reference, _ = published_model(json.loads(raw))
    result = {
        "mode": "paper_only_archive_replay", "group": group, "symbol": "xyz:TSLA",
        "v1_sha256": TSLA_MODEL_SHA256 if reference is not None else None,
        "baseline_execution": asdict(EXEC), "transport_ms": list(DELAYS), "cadence_ms": CADENCE_MS,
        "binance_lag_ms": FEED_STRESS_MS, "max_block_wait_ms": WAIT_MS,
        "expiry_ms": LIQUIDITY_AGE_MS, "min_queues": MIN_QUEUES,
        "entry_limit_bps": ENTRY_LIMIT_BPS, "exit_limit_bps": EXIT_LIMIT_BPS,
        "by_day": {}, "summary": {},
    }
    totals = defaultdict(list)
    fixed = []
    for day in dates:
        if group == "windows":
            data, bounds = window_data(root, aws_root, trade_root, day)
        else:
            data = load_day(root, clock_root, aws_root, supplement_root, day)
            bounds = window_bounds(day, "regular")
        daily, runs = session(day, data, bounds, reference)
        del data
        result["by_day"][day] = daily
        fixed.extend(daily["fixed_orders"])
        for key, value in runs.items():
            totals[key].append(value)
    for (name, case), rows in totals.items():
        result["summary"].setdefault(name, {})[case] = summary(rows)
    if reference is not None:
        result["fixed_entries"] = describe(fixed)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=("check", "early", "windows", "later"), required=True)
    for name in ("root", "aws-root", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("clock-root", "supplement-root", "trade-root"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--days", nargs="+", default=())
    args = parser.parse_args()
    if args.group != "windows" and args.clock_root is None:
        parser.error("supply --clock-root for full sessions")
    result = study(args.group, args.root, args.clock_root, args.aws_root, supplement_root=args.supplement_root,
                   trade_root=args.trade_root, days=args.days)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
