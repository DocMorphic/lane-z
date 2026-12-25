"""Retrospective price and fill diagnostics on frozen V9 regular-session candidates."""

import argparse
import hashlib
import json
from functools import partial
from pathlib import Path

import numpy as np

from .data import BPS, US_PER_MS
from .tsla_cadence import TARDIS_CHECK
from .tsla_events import MAX_AGE
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, TRAINING, Data, engine, frozen, inputs, parallel
from .tsla_v9_model import DELAYS, TIMERS, gates, labels, predict


CHECK = REPORTS / "tsla-v9-check.json"
CHECK_SHA256 = "a1574259d9aef3a93a1bb9218cbb12f4eb470684f45744ac31b6c927b59980c6"


def probes(sim, signals, approval):
    """One hypothetical order per eligible event. Ignore inventory only for diagnosis."""
    observed = labels(sim, signals)
    ids = np.flatnonzero(observed.eligible)
    index = sim.entries[observed.eligible[sim.selection]]
    if np.any(~sim.valid[index]):
        raise ValueError("this comparison requires complete entry coverage")
    sends = signals.times[ids]
    direction = signals.direction[ids]
    states = sim.states
    clock = np.array([s.venue for s in states], dtype=np.int64)
    positions = np.searchsorted(clock, sends, side="right") - 1
    entry = np.where(direction > 0, sim.observed["ask"][index], sim.observed["bid"][index])
    limit = sim.entry_limit(index, direction, entry)
    touch = np.where(direction > 0, sim.quotes["ask"][index], sim.quotes["bid"][index])
    # Venue state at decision time is for attribution only. It can differ
    # from the last local quote and is never passed to the strategy.
    at_send = np.full(len(ids), np.nan)
    for i, j in enumerate(positions):
        if j >= 0 and sends[i] - clock[j] <= MAX_AGE and states[j].bids and states[j].asks:
            at_send[i] = (states[j].asks if direction[i] > 0 else states[j].bids)[0][0]
    outside = direction * (touch - limit) > 0
    hit = observed.filled[ids] == 1
    if np.any(hit & outside):
        raise ValueError("simulated entry violated limit")
    result = {
        "filled": hit, "outside": outside, "decision": sends, "side": direction,
        "visible": entry, "limit": limit, "venue_at_send": at_send, "venue_at_match": touch,
        "match": sim.arrival[index], "age_ms": (sends - sim.observed["venue"][index]) / US_PER_MS,
        "already_outside": direction * (at_send - limit) > 0,
        "unknown_at_send": ~np.isfinite(at_send), "approved": approval[ids],
    }
    for j, seconds in enumerate(TIMERS):
        exit_idx = sim.scheduled(sim.arrival[index] + seconds * 1_000_000)
        book = sim.quotes[exit_idx]
        exit_px = np.where(direction > 0, book["bid"], book["ask"])
        result[f"from_screen_{seconds}s"] = np.where(
            sim.valid[exit_idx], (exit_px / entry - 1) * direction * BPS, np.nan)
        result[f"from_fill_{seconds}s"] = observed.returns[j, ids]
    return result


def describe(rows):
    hit, outside = rows["filled"], rows["outside"]
    result = {"events": len(hit), "fills": int(hit.sum()), "outside_at_match": int(outside.sum()),
              "no_size": int((~outside & ~hit).sum()), "unknown_at_send": int(rows["unknown_at_send"].sum()),
              "outside_at_send": int(rows["already_outside"].sum()),
              "outside_at_both": int((rows["already_outside"] & outside).sum())}
    for seconds in TIMERS:
        key = f"{seconds}s"
        for name, mask, price in (("hit_screen", hit, "screen"), ("miss_screen", ~hit, "screen"),
                                  ("hit_vwap", hit, "fill")):
            moves = rows[f"from_{price}_{key}"][mask]
            known = moves[np.isfinite(moves)]
            result[f"{name}_{key}"] = {"known": len(known),
                                        "mean_bps": float(known.mean()) if len(known) else None}
    return result


def one_day(day, paths, capture, model, prior):
    markets, tape, audit = paths.tapes(day, "check")
    data, bounds = markets["regular"]
    expected = prior[day]["windows"]["regular"]
    if prior[day]["binance_trades"] != audit or expected["inputs"] != data[-1]:
        raise ValueError("changed V9 inputs")
    _, books, bursts = inputs(data[0], tape, bounds, capture)
    results, examples = {}, {}
    for delay in DELAYS:
        signals = bursts.signals
        sim = engine(day, data, bounds, books, signals, delay)
        approved = gates(bursts, predict(model, day, delay, bursts.matrix))["v9"]
        rows = results[str(delay)] = probes(sim, signals, approved)
        original = expected["runs"][f"v9_{delay}"]["orders"]
        examples[str(delay)] = []
        for order in original:
            i, = np.flatnonzero(rows["decision"] == order["decision"])
            if not rows["approved"][i] or rows["side"][i] != order["side"]:
                raise ValueError("unexpected submitted order")
            examples[str(delay)].append({**order, **{k: v[i].item() if np.isfinite(v[i]) else None
                                                   for k, v in rows.items()}})
        del sim
    return results, examples


def study(paths, workers):
    raw = CHECK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CHECK_SHA256:
        raise ValueError("use the frozen V9 regular session report")
    worker = partial(one_day, paths=paths, capture=recordings(paths.root)[MEDIAN],
                     model=frozen(TRAINING.read_bytes()), prior=json.loads(raw)["by_day"])
    daily = parallel(worker, TARDIS_CHECK, workers)
    total = {}
    for delay in map(str, DELAYS):
        combined = {k: np.concatenate([r[delay][k] for r, _ in daily.values()])
                    for k in daily[TARDIS_CHECK[0]][0][delay]}
        total[delay] = describe(combined)
    return {
        "mode": "paper_only_post_decision_diagnostic", "v9_sha256": CHECK_SHA256, "summary": total,
        "by_day": {d: {"probes": {k: describe(v) for k, v in rows.items()}, "submitted": events}
                   for d, (rows, events) in daily.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base = args.root / "tsla-next"
    paths = Data(args.root, base / "v5-new/clock", base / "v6/aws", args.root / "tsla-fresh-cryptohft", base / "v9")
    result = study(paths, args.workers)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
