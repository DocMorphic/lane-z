"""Offline TSLA paper replay with paired route samples and ordered receipt clocks."""

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path

import numpy as np

from .data import US_PER_HOUR, US_PER_MS
from .tsla_cadence import CADENCE_MS, TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import MAX_AGE, polling_signals
from .tsla_execution import published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC, summary
from .tsla_v5 import WAIT_MS
from .tsla_v5_data import utc_bounds
from .tsla_v6 import REPORTS, load_day, pair
from .tsla_v7 import TracedSweep, sequential
from .tsla_v7_jitter import SEEDS, distribution
from .tsla_v7_matched import median


BIN_MS = 500
BIN_US = BIN_MS * US_PER_MS
PAIRS = 24


@dataclass(frozen=True)
class Case:
    feeds: str
    outbound: str
    extra_blocks: int = 0


CASES = {
    "original": Case("original", "half"),
    "fixed_100": Case("adjusted", "100"),
    "half": Case("adjusted", "half"),
    "half_extra": Case("adjusted", "half", 1),
    "full": Case("adjusted", "full"),
    "full_extra": Case("adjusted", "full", 1),
    "fixed_500": Case("adjusted", "500"),
    "uncertain": Case("uncertain", "half"),
    "uncertain_extra": Case("uncertain", "half", 1),
}


def samples(raw):
    """Validate the bounded timing probe. Never substitute snapshot age for transport."""
    info = json.loads(raw)
    if (info["measurement"] != "public_tsla_route" or info["spacing_ms"] != BIN_MS
            or len(info["samples"]) != PAIRS):
        raise ValueError("expected 24 paired warm public timing samples")
    clock = info["clock"]
    readings = [clock[bracket][source] for bracket in ("before", "after") for source in ("apple", "google")]
    offsets = np.array([r["offset_ms"] for r in readings])
    radii = np.array([r["uncertainty_ms"] for r in readings])
    center, radius = clock["offset_ms"], clock["uncertainty_ms"]
    if (not np.isfinite([*offsets, *radii, center, radius]).all()
            or np.any(radii <= 0) or np.any(radii > 100) or np.ptp(offsets) > 10
            or max(offsets - radii) > min(offsets + radii)
            or abs(center - np.mean(offsets)) > .00051
            or abs(radius - (max(abs(offsets - center) + radii) + 2)) > .00051):
        raise ValueError("inconsistent clock bracket")
    bn, age, hl, book = np.asarray([
        [s[k] for k in ("binance_rtt_ms", "binance_age_ms", "hl_rtt_ms", "hl_book_age_ms")]
        for s in info["samples"]
    ]).T
    if (bn.dtype.kind not in "iuf" or not np.isfinite([bn, age, hl, book]).all()
            or np.any(age < 0) or np.any(age > bn) or np.any(bn <= 0) or np.any(bn > 5000)
            or np.any(hl <= 0) or np.any(hl > EXEC.delay_ms) or np.any(book < 0) or np.any(book > 60000)):
        raise ValueError("invalid timing data or transport above 500 ms horizon")
    return {name: np.ceil(values).astype(np.int64) * US_PER_MS for name, values in (
        ("adjusted", age), ("uncertain", age + radius), ("half", hl / 2), ("full", hl)
    )}


class PathTiming:
    """One draw per UTC bin, shared by every feed, order, exit and retry."""

    def __init__(self, day, seed, timings):
        self.origin, _ = utc_bounds(day)
        self.timings = timings
        rng = np.random.default_rng([seed, self.origin // 1_000_000])
        self.draws = rng.integers(PAIRS, size=24 * US_PER_HOUR // BIN_US, dtype=np.uint8)

    def delay(self, times, key):
        bins = (times - self.origin) // BIN_US
        if np.any(bins < 0) or np.any(bins >= self.draws.size):
            raise ValueError("timestamp outside UTC route sample day")
        return self.timings[key][self.draws[bins]]

    def receipts(self, rows, feeds):
        """Apply a minimum age once. A slow message can hold up all following messages."""
        if feeds == "original":
            return rows
        if feeds not in ("adjusted", "uncertain"):
            raise ValueError("unknown feed scenario")
        local = {}
        for symbol, quotes in rows.items():
            delay = self.delay(quotes["venue"], feeds if symbol == BN_SYMBOL else "half")
            floor = quotes["venue"] + delay
            if np.all(floor <= quotes["receive"]):
                local[symbol] = quotes
                continue
            changed = quotes.copy()
            changed["receive"] = np.maximum.accumulate(np.maximum(quotes["receive"], floor))
            local[symbol] = changed
        return local


class RouteReplay(TracedSweep):
    """Variable outbound orders. BlockReplay retains the full 500 ms acknowledgment."""

    def __init__(self, *args, timing, case, **kwargs):
        self.timing = timing
        self.outbound = case.outbound
        self.skip_blocks = case.extra_blocks
        super().__init__(*args, **kwargs)
        if self.execution != EXEC:
            raise ValueError("use the frozen V1 costs and 500 ms acknowledgment")

    def transport_us(self, sends):
        if self.outbound in ("100", "500"):
            return int(self.outbound) * US_PER_MS
        return self.timing.delay(sends, self.outbound)


def measure(sim, poll):
    result, orders = sequential(sim, poll)
    stats = summary([result])
    if not stats["scoreable"]:
        return stats
    out = {k: stats[k] for k in (
        "scoreable", "attempts", "round_trips", "gross_before_fees_usd", "fees_usd",
        "slippage_reserve_usd", "net_usd", "net_at_1bp_slippage_usd",
    )}
    sends = np.asarray([t for t, _ in orders], dtype=np.int64)
    leader, valid = sim.leader.asof(sends, MAX_AGE)
    matches = sim.arrival[sim.scheduled(sends)]
    if not valid.all() or len(sends) != stats["attempts"]:
        raise ValueError("missing leader or unaccounted submission")
    out.update(signals=len(poll.times),
               median_binance_age_at_send_ms=median((sends - leader["venue"]) / US_PER_MS),
               median_send_to_block_ms=median((matches - sends) / US_PER_MS),
               median_binance_to_block_ms=median((matches - leader["venue"]) / US_PER_MS))
    return out


def recorded_cases(captures):
    return {
        f"{date}_{method}_{name}": Case(f"{date}_{method}", CASES[name].outbound, CASES[name].extra_blocks)
        for date in captures for method in ("median", "trace")
        for name in ("half", "half_extra", "full", "fixed_500")
    }


def session(day, data, reference, timings, *, captures=None):
    rows, states, prints, blocks, source = data
    warm, start, stop, flat_by = window_bounds(day, "regular")
    cases = recorded_cases(captures) if captures else CASES
    records = {name: [] for name in cases}
    for feeds in dict.fromkeys(case.feeds for case in cases.values()):
        static = feeds == "original" or feeds.endswith("_median")
        for seed in range(SEEDS):
            timing = PathTiming(day, seed, timings)
            if seed == 0 or not static:
                if captures:
                    date, method = feeds.split("_")
                    local = captures[date].receipts(rows, warm, seed, method)
                else:
                    local = timing.receipts(rows, feeds)
                books = pair(local)
                poll = polling_signals(day, local, reference, EXEC, warm, start, stop)
                del local
            for name, case in cases.items():
                if case.feeds != feeds:
                    continue
                sim = RouteReplay(day, books, poll, stop, flat_by, EXEC, states, prints,
                                  blocks=blocks, timing=timing, case=case, max_wait_ms=WAIT_MS)
                records[name].append(measure(sim, poll))
                del sim
            if not static or seed == SEEDS - 1:
                del books, poll
    ages = {sym: float(np.median(q["receive"] - q["venue"]) / US_PER_MS) for sym, q in rows.items()}
    return {"inputs": source, "median_archive_age_ms": ages, "runs": records}


def aggregate(days, cases=CASES):
    """Combine the same path across dates, keeping any unknowns in the denominator."""
    if tuple(days) != TARDIS_CHECK:
        raise ValueError("expected the three fixed V7 comparison dates")
    report = {}
    for case in cases:
        by_day = {d: r["runs"][case] for d, r in days.items()}
        if any(len(rows) != SEEDS for rows in by_day.values()):
            raise ValueError("incomplete set of timing paths")
        periods = []
        for rows in zip(*by_day.values()):
            if not all(r["scoreable"] for r in rows):
                periods.append({"scoreable": False})
                continue
            nets = [r["net_usd"] for r in rows]
            periods.append({
                "scoreable": True, "positive_days": sum(net > 0 for net in nets),
                "round_trips": sum(r["round_trips"] for r in rows),
                "net_usd": sum(nets), "net_without_best_day_usd": sum(nets) - max(nets),
                "net_at_1bp_slippage_usd": sum(r["net_at_1bp_slippage_usd"] for r in rows),
            })
        total = report[case] = distribution(periods)
        if total["scoreable"] == SEEDS:
            total["by_day"] = {
                day: {"positive": sum(r["net_usd"] > 0 for r in rows),
                      "median_net_usd": median(r["net_usd"] for r in rows),
                      "median_round_trips": median(r["round_trips"] for r in rows)}
                for day, rows in by_day.items()
            }
    return report


def run_day(day, *, root, clock_root, aws_root, supplement_root, reference, timings, captures):
    data = load_day(root, clock_root, aws_root, supplement_root, day)
    return session(day, data, reference, timings, captures=captures)


def study(root, clock_root, aws_root, supplement_root, route, workers=1, *, recorded=False):
    timings = samples(route)
    captures, cases = None, CASES
    if recorded:
        from .tsla_v8_feeds import recordings

        captures = recordings(root)
        cases = recorded_cases(captures)
    raw = Path("results/tsla-execution-500ms.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != TSLA_MODEL_SHA256:
        raise ValueError("unexpected V1 model")
    _, reference, _ = published_model(json.loads(raw))
    run = partial(run_day, root=root, clock_root=clock_root, aws_root=aws_root,
                  supplement_root=supplement_root, reference=reference, timings=timings, captures=captures)
    if workers == 1:
        days = {day: run(day) for day in TARDIS_CHECK}
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            days = dict(zip(TARDIS_CHECK, pool.map(run, TARDIS_CHECK)))
    result = {
        "mode": "paper_only_archive_replay", "symbol": "xyz:TSLA", "v1_sha256": TSLA_MODEL_SHA256,
        "route_sha256": hashlib.sha256(route).hexdigest(), "seeds": SEEDS, "bin_ms": BIN_MS,
        "cadence_ms": CADENCE_MS, "ack_ms": EXEC.delay_ms, "max_block_wait_ms": WAIT_MS,
        "execution": asdict(EXEC), "cases": {name: asdict(case) for name, case in cases.items()},
        "summary": aggregate(days, cases), "by_day": days,
    }
    if captures:
        result["recordings"] = {date: c.audit for date, c in captures.items()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "clock-root", "aws-root", "supplement-root", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--route", type=Path, default=REPORTS / "tsla-v8-route.json")
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--recorded", action="store_true", help="use both archived local timing traces")
    args = parser.parse_args()
    report = study(args.root, args.clock_root, args.aws_root, args.supplement_root,
                   args.route.read_bytes(), args.workers, recorded=args.recorded)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
