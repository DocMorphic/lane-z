"""Offline Binance burst model and Hyperliquid execution study. No exchange clients."""

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path

import numpy as np

from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import polling_signals
from .tsla_execution import published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC, summary
from .tsla_v5_data import EARLY
from .tsla_v6 import REPORTS, load_day, pair
from .tsla_v7 import outcome, sequential
from .tsla_v7_jitter import SEEDS
from .tsla_v8_feeds import recordings
from .tsla_v9_exit import V9Replay
from .tsla_v9_model import DELAYS, errors, gates, labels, predict, train
from .tsla_v9_signal import detect
from .tsla_v9_trades import load_trades


TRAINING = REPORTS / "tsla-v9-training.json"
MEDIAN = "2026-11-25"


@dataclass(frozen=True)
class Data:
    root: Path
    clock_root: Path
    aws_root: Path
    supplement_root: Path
    v9_root: Path

    def tapes(self, day, group):
        symbol = "MU" if group == "mu" else "TSLA"
        tape, audit = load_trades(self.v9_root / "trades", day, symbol=symbol, binance_root=self.v9_root / "binance")
        if group == "windows":
            from .tsla_v9_windows import load_windows
            markets = load_windows(self.root, self.clock_root, self.aws_root, day)
        else:
            if group == "mu":
                from .tsla_v9_mu import load_mu
                market = load_mu(self.v9_root, self.clock_root, self.aws_root, day)
            else:
                market = load_day(self.root, self.clock_root, self.aws_root, self.supplement_root, day)
            markets = {"regular": (market, window_bounds(day, "regular"))}
        return markets, tape, audit


def inputs(rows, tape, bounds, capture, *, phase=None):
    """Binance quote timing is a proxy for its trades. Never alter the execution book."""
    warm, start, stop, _ = bounds
    begin, end = np.searchsorted(tape["receive"], (warm - 60_000_000, stop))
    if not begin or end == len(tape):
        raise ValueError("trade file does not bracket the decision window")
    method, seed = ("median", 0) if phase is None else ("trace", phase)
    local = capture.receipts(rows, warm, seed, method)
    delayed = capture.receipts({BN_SYMBOL: tape[begin:end]}, warm, seed, method)[BN_SYMBOL]
    books = pair(local)
    return local, books, detect(books, delayed, warm, start, stop)


def engine(day, data, bounds, books, signals, delay, skip=0, *, exit_rule="fade", recovery=True):
    _, states, prints, blocks, _ = data
    _, _, stop, flat_by = bounds
    return V9Replay(day, books, signals, stop, flat_by, EXEC, states, prints, blocks=blocks,
                    outbound_ms=delay, skip_blocks=skip, exit_rule=exit_rule, recovery=recovery)


def counts(bursts):
    s = bursts.signals
    return {"new_trade_polls": s.events, "qualifying_polls": s.usable, "bursts": len(s.times),
            "early": int(bursts.early.sum()), "early_liquid": int((s.liquid & bursts.early).sum())}


def training_day(day, paths, capture):
    markets, tape, audit = paths.tapes(day, "train")
    data, bounds = markets["regular"]
    _, books, bursts = inputs(data[0], tape, bounds, capture)
    report = {"inputs": data[-1], "binance_trades": audit, "signals": counts(bursts), "labels": {}}
    outcomes = {}
    for delay in DELAYS:
        sim = engine(day, data, bounds, books, bursts.signals, delay)
        outcomes[delay] = labels(sim, bursts.signals)
        report["labels"][str(delay)] = outcomes[delay].coverage()
        del sim
    return report, (bursts.matrix, outcomes)


def parallel(worker, days, workers):
    if workers == 1:
        return dict(zip(days, map(worker, days)))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return dict(zip(days, pool.map(worker, days)))


def training(paths, workers):
    capture = recordings(paths.root)[MEDIAN]
    results = parallel(partial(training_day, paths=paths, capture=capture), EARLY, workers)
    return {
        "mode": "paper_only_archive_replay", "group": "train", "symbol": "xyz:TSLA",
        "execution": asdict(EXEC), "median_source": capture.audit,
        "by_day": {d: r for d, (r, _) in results.items()},
        "model": train({d: x for d, (_, x) in results.items()}),
    }


TRAINING_SHA256 = "49d87781f10cc4439b6390eef1f3ad60fc4437aff54c08d0f72c57c318423104"
CONTROLS = {
    "v1": ("v1", False), "v1_recovery": ("v1", True), "v1_fade": ("fade", True),
}


def frozen(raw):
    if hashlib.sha256(raw).hexdigest() != TRAINING_SHA256:
        raise ValueError("use the published V9 training report")
    return json.loads(raw)["model"]


def compact(result):
    row = summary([result])
    if not row["scoreable"]:
        row = row["closed_only"]
        keys = ("attempts", "round_trips", "unknown_entry_attempts", "unresolved_positions", "funding_crossings")
    else:
        keys = ("attempts", "round_trips", "delayed_exits", "net_usd", "net_at_1bp_slippage_usd",
                "gross_before_fees_usd", "fees_usd", "slippage_reserve_usd")
    return {"scoreable": row["scoreable"], **{k: row[k] for k in keys}}


def select(signals, mask):
    return replace(signals, times=signals.times[mask], direction=signals.direction[mask],
                   forecast=signals.forecast[mask], liquid=signals.liquid[mask])


def evaluate(day, data, bounds, tape, capture, model, reference, phase=None):
    """Run every position path independently, with one common decision clock per feed."""
    local, books, bursts = inputs(data[0], tape, bounds, capture, phase=phase)
    poll = None if reference is None else polling_signals(day, local, reference, EXEC, *bounds[:3])
    del local
    s = bursts.signals
    daily = {"signals": counts(bursts), "forecast": {}, "runs": {}}
    results = {}

    def record(name, portfolio, *, detailed=False):
        result, submitted = portfolio
        results[name] = result
        r = outcome(result) if detailed else compact(result)
        daily["runs"][name] = r
        return submitted, r

    for delay in DELAYS:
        estimates = predict(model, day, delay, bursts.matrix)
        masks = gates(bursts, estimates)
        for extra in ((0, 1) if phase is None else (0,)):
            suffix = f"_{delay}" + ("_extra" if extra else "")
            if poll is not None:
                for control, (rule, recovery) in CONTROLS.items():
                    sim = engine(day, data, bounds, books, poll, delay, extra, exit_rule=rule, recovery=recovery)
                    record(control + suffix, sequential(sim, poll), detailed=phase is None)
                    del sim
            if phase is not None:
                # The trace compares only frozen V9 to the three V1 controls.
                # Filter using known forecasts before building the timer grid.
                chosen = select(s, masks["v9"])
                sim = engine(day, data, bounds, books, chosen, delay, extra)
                record("v9" + suffix, sequential(sim, chosen))
                del sim
                continue
            sim = engine(day, data, bounds, books, s, delay, extra)
            if not extra:
                daily["forecast"][str(delay)] = {
                    "selected": {name: int(mask.sum()) for name, mask in masks.items()},
                    "diagnostics": errors(model, delay, labels(sim, s), estimates),
                }
            for name, mask in masks.items():
                orders, result = record(name + suffix, sequential(sim, s, mask), detailed=name == "v9")
                if name == "v9":
                    ids = np.searchsorted(s.times, [t for t, _ in orders])
                    result["orders"] = [
                        {"decision": int(s.times[i]), "side": int(s.direction[i]),
                         "forecast_5s_bps": float(estimates[0, i]), "forecast_30s_bps": float(estimates[1, i])}
                        for i in ids
                    ]
            del sim
    return daily, results


def test_day(day, group, paths, captures, model, reference):
    markets, tape, audit = paths.tapes(day, group)
    observations = {"binance_trades": audit, "windows": {}}
    results = {}
    for window, (data, bounds) in markets.items():
        record = observations["windows"][window] = {"inputs": data[-1]}
        if group == "trace":
            record["runs"] = {}
            for date, capture in captures.items():
                for phase in range(SEEDS):
                    daily, _ = evaluate(day, data, bounds, tape, capture, model, reference, phase)
                    for name, row in daily["runs"].items():
                        record["runs"].setdefault(date + "_" + name, []).append(row)
        else:
            daily, results[window] = evaluate(day, data, bounds, tape, captures[MEDIAN], model, reference)
            record.update(daily)
    return observations, results


def study(group, paths, workers=1):
    if group == "train":
        return training(paths, workers)
    if group not in ("check", "windows", "mu", "trace"):
        raise ValueError("unsupported V9 study")
    model = frozen(TRAINING.read_bytes())
    captures = recordings(paths.root)
    reference = None
    if group != "mu":
        raw = Path("results/tsla-execution-500ms.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != TSLA_MODEL_SHA256:
            raise ValueError("unexpected V1 model")
        _, reference, _ = published_model(json.loads(raw))
    dates = TARDIS_CHECK[:2] if group == "windows" else TARDIS_CHECK
    worker = partial(test_day, group=group, paths=paths, captures=captures, model=model, reference=reference)
    output = parallel(worker, dates, workers)
    daily = {day: rows for day, (rows, _) in output.items()}
    totals = {}
    for name in daily[dates[0]]["windows"]:
        if group == "trace":
            from .tsla_v8 import aggregate
            windows = {d: rec["windows"][name] for d, rec in daily.items()}
            totals[name] = aggregate(windows, windows[dates[0]]["runs"])
        else:
            totals[name] = {case: summary([runs[name][case] for _, runs in output.values()])
                            for case in output[dates[0]][1][name]}
    return {
        "mode": "paper_only_archive_replay", "group": group,
        "symbol": "xyz:MU" if group == "mu" else "xyz:TSLA",
        "training_sha256": TRAINING_SHA256, "v1_sha256": TSLA_MODEL_SHA256 if reference else None,
        "execution": asdict(EXEC), "outbound_ms": list(DELAYS), "ack_ms": EXEC.delay_ms,
        "timing": "recorded_trace" if group == "trace" else "recorded_median",
        "recordings": {d: c.audit for d, c in captures.items() if d == MEDIAN or group == "trace"},
        "summary": totals, "by_day": daily,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", required=True, choices=("train", "check", "windows", "mu", "trace"))
    for name, default in (("root", "data"), ("clock-root", "data/tsla-next/v5-new/clock"),
                          ("aws-root", "data/tsla-next/v6/aws"), ("supplement-root", "data/tsla-fresh-cryptohft"),
                          ("v9-root", "data/tsla-next/v9")):
        parser.add_argument("--" + name, type=Path, default=Path(default))
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    paths = Data(args.root, args.clock_root, args.aws_root, args.supplement_root, args.v9_root)
    report = study(args.group, paths, args.workers)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
