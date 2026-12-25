"""Sensitivity of the fast V1 paper replay to unequal order times and later inclusion."""

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from .data import US_PER_HOUR, US_PER_MS
from .tsla_cadence import CADENCE_MS, FEED_STRESS_MS, TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import polling_signals
from .tsla_execution import published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC, summary
from .tsla_v5 import WAIT_MS
from .tsla_v6 import load_day, pair
from .tsla_v7 import TracedSweep, sequential


SEEDS = 32
DELAY_MS = (100, 250, 500)
PERCENT = (80, 15, 5)
CASES = {"variable": (0, 0), "next_block": (0, 1),
         "lag": (FEED_STRESS_MS, 0), "both": (FEED_STRESS_MS, 1)}
STEP = CADENCE_MS * US_PER_MS


class VariableReplay(TracedSweep):
    """Fixed 500 ms acknowledgment and worst-case headroom, varying outbound delay."""

    def __init__(self, day, books, signals, stop, flat_by, execution, states, prints, *,
                 seed, skip_blocks, **kwargs):
        if not isinstance(seed, int) or seed < 0 or skip_blocks not in (0, 1):
            raise ValueError("use a nonnegative seed and zero or one extra block")
        if execution != EXEC or max(DELAY_MS) != EXEC.delay_ms:
            raise ValueError("expected the original 500 ms acknowledgment and time buffer")
        self.skip_blocks = skip_blocks
        self.seed = seed
        self.buckets = np.repeat(DELAY_MS, PERCENT) * US_PER_MS
        super().__init__(day, books, signals, stop, flat_by, execution, states, prints, **kwargs)

    def _grid(self, decisions, target, sentinel):
        # A draw belongs to a clock bin, independent of order selection or a
        # changed retry path. Reuse the same path for all four sensitivity cases.
        self.origin = sentinel // (24 * US_PER_HOUR) * (24 * US_PER_HOUR)
        n = (sentinel - self.origin) // STEP + 1
        self.draws = np.random.default_rng([self.seed, self.origin // 1_000_000]).integers(
            0, len(self.buckets), size=n, dtype=np.uint8)
        return super()._grid(decisions, target, sentinel)

    def transport_us(self, sends):
        bins = (sends - self.origin) // STEP
        if np.any(bins < 0) or np.any(bins >= len(self.draws)):
            raise ValueError("send outside the latency path")
        return self.buckets[self.draws[bins]]


def run_day(day, data, reference):
    rows, states, prints, blocks, source = data
    warm, start, stop, flat_by = window_bounds(day, "regular")
    records, simulations = {}, {}
    for lag in (0, FEED_STRESS_MS):
        bn = rows[BN_SYMBOL].copy()
        bn["receive"] += lag * US_PER_MS
        local = {**rows, BN_SYMBOL: bn}
        books = pair(local)
        signals = polling_signals(day, local, reference, EXEC, warm, start, stop)
        for name, (extra, skip) in CASES.items():
            if lag != extra:
                continue
            records[name], simulations[name] = [], []
            for seed in range(SEEDS):
                simulator = VariableReplay(day, books, signals, stop, flat_by, EXEC, states, prints,
                                           blocks=blocks, seed=seed, skip_blocks=skip, max_wait_ms=WAIT_MS)
                result, _ = sequential(simulator, signals)
                simulations[name].append(result)
                row = summary([result])
                if row["scoreable"]:
                    row = {k: row[k] for k in ("scoreable", "attempts", "round_trips", "net_usd",
                                               "net_at_1bp_slippage_usd", "fees_usd", "gross_before_fees_usd")}
                records[name].append(row)
                del simulator
    return {"inputs": source, "runs": records}, simulations


def distribution(periods):
    known = [r for r in periods if r["scoreable"]]
    result = {"paths": len(periods), "scoreable": len(known)}
    if len(known) < len(periods) or not periods:
        return result
    result.update(positive=sum(r["net_usd"] > 0 for r in periods),
                  all_dates_positive=sum(r["positive_days"] == len(TARDIS_CHECK) for r in periods),
                  positive_at_1bp_slippage=sum(r["net_at_1bp_slippage_usd"] > 0 for r in periods))
    for k in ("net_usd", "round_trips", "net_without_best_day_usd", "net_at_1bp_slippage_usd"):
        values = [r[k] for r in periods]
        result[k] = {"min": min(values), "median": float(np.median(values)), "max": max(values)}
    return result


def study(root, clock_root, aws_root, supplement_root):
    raw = Path("results/tsla-execution-500ms.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != TSLA_MODEL_SHA256:
        raise ValueError("unexpected V1 model")
    _, reference, _ = published_model(json.loads(raw))
    result = {
        "mode": "paper_only_archive_replay", "symbol": "xyz:TSLA", "v1_sha256": TSLA_MODEL_SHA256,
        "seeds": SEEDS, "bin_ms": CADENCE_MS, "outbound_ms": list(DELAY_MS), "percent": list(PERCENT),
        "ack_ms": EXEC.delay_ms, "cases": {name: {"binance_lag_ms": lag, "extra_blocks": skip}
                                          for name, (lag, skip) in CASES.items()},
        "by_day": {}, "summary": {},
    }
    outcomes = defaultdict(list)
    for day in TARDIS_CHECK:
        data = load_day(root, clock_root, aws_root, supplement_root, day)
        daily, runs = run_day(day, data, reference)
        del data
        result["by_day"][day] = daily
        for name, simulations in runs.items():
            for seed, run in enumerate(simulations):
                outcomes[name, seed].append(run)
    for name in CASES:
        result["summary"][name] = distribution([summary(outcomes[name, seed]) for seed in range(SEEDS)])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "clock-root", "aws-root", "supplement-root", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    report = study(args.root, args.clock_root, args.aws_root, args.supplement_root)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
