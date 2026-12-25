"""Evaluate trade pressure and the frozen ridge policy on observed Hyperliquid clocks."""

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from .data import US_PER_MS, Book
from .tsla_blocks import BlockReplay, observed_blocks
from .tsla_cadence import CADENCE_MS, FEED_STRESS_MS, ORDER_STRESS_MS, TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import EventReplay, polling_signals
from .tsla_execution import SYMBOL, execution_summary, published_model
from .tsla_flow import flow_signals
from .tsla_robustness import CHECK_MS
from .tsla_transfer import nvda_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC, summary
from .tsla_v5_data import EARLY, NEW_MARKETS, equity_day, native_clock, supplement


GROUPS = {"early": ("TSLA", EARLY), **{symbol.lower(): (symbol, TARDIS_CHECK)
                                      for symbol in ("TSLA", "NVDA", *NEW_MARKETS)}}
WAIT_MS = 500
EXTENDED_MS = 2_000


class NominalReplay(EventReplay):
    """Previous wall-clock arrival model for a like-for-like comparison."""

    def exit_send_index(self, index, side):
        if self.fixed_exit:
            return self.scheduled(self.arrival[index] + CHECK_MS * US_PER_MS)
        return super().exit_send_index(index, side)


class ObservedReplay(BlockReplay):
    """Log extra waits only when the policy actually submits an order."""

    def enter(self, index, side):
        self.entry_waits.append(float(self.wait_ms[index]) if self.block_known[index] else None)
        return super().enter(index, side)


def run_order(args, fixed_exit, blocks, wait_ms, *, block_replay=ObservedReplay):
    if wait_ms is None:
        replay = NominalReplay(*args)
        replay.fixed_exit = fixed_exit
    else:
        replay = block_replay(*args, blocks=blocks, fixed_exit=fixed_exit, max_wait_ms=wait_ms)
        replay.entry_waits = []
    sim, direction = replay.policy(args[2], guarded=False)
    result = sim.run(direction)
    output = {"eligible": len(sim.entries), "stats": execution_summary([result]), "trades": []}
    if wait_ms is not None:
        waits = [v for v in sim.entry_waits if v is not None]
        output["unknown_block_attempts"] = len(sim.entry_waits) - len(waits)
        output["median_entry_wait_ms"] = float(np.median(waits)) if waits else None
        output["max_entry_wait_ms"] = max(waits, default=None)
    for t in result.trades:
        output["trades"].append({
            **asdict(t), "net_usd": t.net_usd,
            "entry_wait_ms": (t.entry_time - t.decision - sim.delay) / US_PER_MS,
        })
    return result, output


def replay_day(day, data, clock, reference):
    rows, states, prints, hashes = data
    native, clock_hashes = clock
    blocks = np.union1d(observed_blocks(rows, prints), native)
    warm, start, stop, flat_by = window_bounds(day, "regular")
    if (not states or states[0].venue > start or states[-1].venue < stop
            or blocks[0] > start or blocks[-1] < stop or not any(start <= p.venue < stop for p in prints)):
        raise ValueError(f"{day}: market or clock does not cover the session")
    daily = {"sha256": hashes, "clock_sha256": clock_hashes, "signals": {}, "runs": {}}
    totals = {}
    for lag in (0, FEED_STRESS_MS):
        bn = rows[BN_SYMBOL].copy()
        bn["receive"] += lag * US_PER_MS
        local = {**rows, BN_SYMBOL: bn}
        books = {k: Book.observed(local[k]) for k in (SYMBOL, BN_SYMBOL)}
        methods = flow_signals(books, prints, start, stop, EXEC)
        if reference is not None:
            methods["v1"] = polling_signals(day, local, reference, EXEC, warm, start, stop)
        daily["signals"][str(lag)] = {name: len(sig.times) for name, sig in methods.items()}
        cases = (("lag", EXEC, WAIT_MS),) if lag else (
            ("nominal", EXEC, None), ("block", EXEC, WAIT_MS), ("extended", EXEC, EXTENDED_MS),
            ("slow", replace(EXEC, delay_ms=ORDER_STRESS_MS), WAIT_MS),
        )
        for name, signals in methods.items():
            runs = daily["runs"].setdefault(name, {})
            for scenario, execution, max_wait in cases:
                args = (day, books, signals, stop, flat_by, execution, states, prints)
                result, runs[scenario] = run_order(args, name != "v1", blocks, max_wait)
                totals[name, scenario] = result
    return daily, totals


def study(root, clock_root, group, *, supplement_root=None):
    target, dates = GROUPS[group]
    info = None
    if supplement_root is not None:
        raw_info = Path("results/follow-up/tsla-v5-clock.json").read_bytes()
        info = json.loads(raw_info)
        if info["day"] not in dates:
            raise ValueError("supplemental check requires a shared date")
        dates = (info["day"],)
    reference = digest = source = None
    if group != "early":
        source = "NVDA" if target == "NVDA" else SYMBOL
        raw = Path("results/binance.json" if source == "NVDA" else "results/tsla-execution-500ms.json").read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if source == "NVDA":
            _, reference = nvda_model(raw)
        else:
            if digest != TSLA_MODEL_SHA256:
                raise ValueError("unexpected frozen TSLA forecast")
            _, reference, _ = published_model(json.loads(raw))
    result = {
        "mode": "paper_only_archive_replay", "group": group, "symbol": "xyz:" + target,
        "v1_source": source, "v1_sha256": digest, "v1_execution": asdict(EXEC) if reference else None,
        "flow_execution": asdict(replace(EXEC, hold_ms=CHECK_MS)), "cadence_ms": CADENCE_MS,
        "max_block_wait_ms": WAIT_MS, "extended_wait_ms": EXTENDED_MS, "slow_order_ms": ORDER_STRESS_MS,
        "extra_binance_lag_ms": FEED_STRESS_MS, "summary": {}, "by_day": {},
    }
    outcomes = defaultdict(list)
    for day in dates:
        data, clock = equity_day(root, day, target), native_clock(clock_root, day)
        if info:
            data, clock, sources = supplement(data, clock, supplement_root, day, target, info)
            result["additional_execution_sha256"] = sources
            result["block_evidence_sha256"] = hashlib.sha256(raw_info).hexdigest()
        daily, runs = replay_day(day, data, clock, reference)
        del data, clock
        result["by_day"][day] = daily
        for key, replay in runs.items():
            outcomes[key].append(replay)
    for (name, scenario), runs in outcomes.items():
        result["summary"].setdefault(name, {})[scenario] = summary(runs)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=GROUPS, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--clock-root", type=Path, required=True)
    parser.add_argument("--supplement-root", type=Path,
                        help="cross-check December 1 execution using CryptoHFTData and explorer block times")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = study(args.root, args.clock_root, args.group, supplement_root=args.supplement_root)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
