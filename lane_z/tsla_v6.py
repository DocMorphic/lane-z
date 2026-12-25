"""Offline TSLA paper replay. Fit on April–July probes, then score later dates without refitting."""

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import numpy as np

from .data import US_PER_MS, Book
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS, SPREAD_CAP_BPS
from .tsla_blocks import observed_blocks
from .tsla_cadence import CADENCE_MS, FEED_STRESS_MS, ORDER_STRESS_MS, TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import polling_signals
from .tsla_execution import (
    EXIT_RETRY_MS, REGULARIZATION, SCREEN_BPS, SYMBOL, execution_summary, published_model,
)
from .tsla_gate import sample
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC, summary
from .tsla_v5 import WAIT_MS
from .tsla_v5_data import EARLY, equity_day, native_clock, supplement
from .tsla_v6_features import PROBE_MS, features, probes
from .tsla_v6_model import DecisionReplay, Examples, examples, predict, score, train


REPORTS = Path("results/follow-up")
TRAINING = REPORTS / "tsla-v6-training.json"
TRAINING_SHA256 = "2548726b2deb29c8d1d05b1ce9ed19a5afe6c186afba59f1a557b7becab53621"
CASES = {"block": (EXEC.delay_ms, 0), "slow": (ORDER_STRESS_MS, 0), "lag": (EXEC.delay_ms, FEED_STRESS_MS)}
SETTINGS = {
    "mode": "paper_only_archive_replay", "version": 6, "symbol": "xyz:TSLA",
    "execution": asdict(EXEC), "max_block_wait_ms": WAIT_MS, "probe_ms": PROBE_MS,
    "probe_min_gap_bps": SCREEN_BPS, "spread_cap_bps": SPREAD_CAP_BPS,
    "entry_limit_bps": ENTRY_LIMIT_BPS, "exit_limit_bps": EXIT_LIMIT_BPS,
    "regularization": REGULARIZATION, "minimum_expected_net_usd": 0.0,
}


def session_dates(group, days):
    if group == "later":
        dates = [date.fromisoformat(d) for d in days]
        if (not dates or dates != sorted(set(dates)) or dates[0] <= date(2026, 12, 25)
                or any(d.weekday() > 4 or d.isocalendar()[:2] != dates[0].isocalendar()[:2] for d in dates)):
            raise ValueError("use distinct increasing full-session weekdays in one later week")
        return tuple(d.isoformat() for d in dates)
    if days or group not in ("train", "check"):
        raise ValueError("only later sessions take dates")
    return EARLY if group == "train" else TARDIS_CHECK


def load_day(root, clock_root, aws_root, supplement_root, day):
    from .tsla_v6_clock import aws_clock

    data = equity_day(root, day, SYMBOL, later=day > TARDIS_CHECK[-1])
    clock = native_clock(clock_root, day)
    source = {}
    if day == "2026-12-01":
        if supplement_root is None:
            raise ValueError("December 1 requires the V5 December execution cross-check")
        evidence = (REPORTS / "tsla-v5-clock.json").read_bytes()
        data, clock, extra = supplement(data, clock, supplement_root, day, SYMBOL, json.loads(evidence))
        source["block_evidence_sha256"] = hashlib.sha256(evidence).hexdigest()
        source["additional_execution_sha256"] = extra
    rows, states, prints, hashes = data
    native, clock_hashes = clock
    timestamps, source["aws"] = aws_clock(aws_root, day)
    previous = np.union1d(observed_blocks(rows, prints), native)
    blocks = np.union1d(previous, timestamps)
    _, start, stop, _ = window_bounds(day, "regular")
    last = stop + (EXEC.hold_ms + EXIT_RETRY_MS + 2 * (ORDER_STRESS_MS + WAIT_MS)) * US_PER_MS
    if (not states or states[0].venue > start or states[-1].venue < last
            or not any(start <= p.venue < stop for p in prints)
            or any(t[0] > start or t[-1] < last for t in (blocks, timestamps))):
        raise ValueError(f"{day}: execution tape or clock does not cover the session and possible exits")

    def gaps(t):
        span = t[np.searchsorted(t, start, side="right") - 1:np.searchsorted(t, last) + 1]
        return int((np.diff(span) > WAIT_MS * US_PER_MS).sum())

    source.update(sha256=hashes, clock_sha256=clock_hashes,
                  old_gaps_over_500ms=gaps(previous), combined_gaps_over_500ms=gaps(blocks))
    return rows, states, prints, blocks, source


def pair(rows):
    return {k: Book.observed(rows[k]) for k in (SYMBOL, BN_SYMBOL)}


class SubmittedReplay(DecisionReplay):
    """Trace actual paper submissions separately from overlapping examples."""

    submitted = None

    def enter(self, index, side):
        requested, lots, price = super().enter(index, side)
        if self.submitted is not None:
            flag = bool(lots) if self.valid[index] else None
            self.submitted.append((int(self.session.grid[index]), flag))
        return requested, lots, price


def run_policy(sim, signals, matrix, forecasts, *, gated, save_predictions):
    probability, conditional, expected = forecasts
    selected = replace(signals, liquid=expected > SETTINGS["minimum_expected_net_usd"])
    policy, directions = sim.policy(selected, guarded=gated)
    policy.submitted = []
    result = policy.run(directions)
    cohort = sample(sim.session.day, signals.times, matrix, policy.submitted, result)
    obs = Examples(cohort.day, cohort.x, cohort.filled, cohort.net)
    ids = np.searchsorted(signals.times, [time for time, _ in policy.submitted])
    row = {
        "stats": execution_summary([result]), "predicted_fills": float(probability[ids].sum()),
        "predicted_net_usd": float(expected[ids].sum()),
        "trades": [{**asdict(t), "net_usd": t.net_usd} for t in result.trades],
    }
    if save_predictions:
        row["orders"] = [
            {"decision": ts, "side": int(signals.direction[i]), "filled": filled,
             "fill_probability": float(probability[i]), "conditional_net_usd": float(conditional[i]),
             "expected_net_usd": float(expected[i])}
            for (ts, filled), i in zip(policy.submitted, ids, strict=True)
        ]
    return result, row, obs


def session(day, data, gate=None, reference=None):
    rows, states, prints, blocks, source = data
    warm, start, stop, flat_by = window_bounds(day, "regular")
    daily = {**source}
    if gate is None:
        if day not in EARLY:
            raise ValueError("unexpected training day")
        books = pair(rows)
        probe = probes(books, start, stop)
        sim = DecisionReplay(day, books, probe, stop, flat_by, EXEC, states, prints, blocks=blocks,
                             max_wait_ms=WAIT_MS)
        cohort = examples(sim, books, probe)
        daily["coverage"] = cohort.coverage()
        return daily, {}, {"probes": cohort}

    daily["runs"] = {}
    results, samples = {}, {}
    for case, (delay, lag) in CASES.items():
        bn = rows[BN_SYMBOL].copy()
        bn["receive"] += lag * US_PER_MS
        local = {**rows, BN_SYMBOL: bn}
        books = pair(local)
        execution = replace(EXEC, delay_ms=delay)
        poll = polling_signals(day, local, reference, EXEC, warm, start, stop)
        for control, signals in (("v1", poll), ("probes", probes(books, start, stop))):
            sim = SubmittedReplay(day, books, signals, stop, flat_by, execution, states, prints,
                                  blocks=blocks, max_wait_ms=WAIT_MS)
            matrix = features(books, signals.times, signals.direction)
            forecasts = predict(gate, day, matrix)
            if control == "probes" and case == "block":
                samples["probes"] = examples(sim, books, signals)
                daily["coverage"] = samples["probes"].coverage()
            # The broad probes serve as an independent forecast check. Only positive
            # forecasts from that stream are allowed to open a sequential position.
            names = ("v1", "v6") if control == "v1" else ("v6_gap",)
            for name in names:
                result, row, obs = run_policy(sim, signals, matrix, forecasts, gated=name != "v1",
                                              save_predictions=case == "block")
                daily["runs"].setdefault(name, {})[case] = row
                results[name, case] = result
                if case == "block":
                    samples[name] = obs
            del sim
    return daily, results, samples


def frozen(raw):
    if hashlib.sha256(raw).hexdigest() != TRAINING_SHA256:
        raise ValueError("use the archived V6 training report")
    report = json.loads(raw)
    if (report["group"] != "train" or report["settings"] != SETTINGS
            or tuple(report["model"]["train_dates"]) != EARLY or tuple(report["by_day"]) != EARLY):
        raise ValueError("training dates or execution settings changed")
    return report["model"]


def study(group, root, clock_root, aws_root, *, supplement_root=None, training=None, days=()):
    dates = session_dates(group, days)
    if (training is None) != (group == "train"):
        raise ValueError("only later evaluation groups require a fixed model")
    report = {"group": group, "settings": SETTINGS, "by_day": {}}
    gate = reference = None
    if training is not None:
        gate = frozen(training)
        raw = Path("results/tsla-execution-500ms.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != TSLA_MODEL_SHA256:
            raise ValueError("unexpected V1 model")
        _, reference, _ = published_model(json.loads(raw))
        report.update(v1_sha256=TSLA_MODEL_SHA256, training_sha256=hashlib.sha256(training).hexdigest(),
                      v1_cadence_ms=CADENCE_MS, slow_order_ms=ORDER_STRESS_MS, feed_stress_ms=FEED_STRESS_MS)
    totals, cohorts = defaultdict(list), defaultdict(list)
    for day in dates:
        data = load_day(root, clock_root, aws_root, supplement_root, day)
        daily, results, samples = session(day, data, gate, reference)
        del data
        report["by_day"][day] = daily
        for key, result in results.items():
            totals[key].append(result)
        for key, cohort in samples.items():
            cohorts[key].append(cohort)
    if gate is None:
        report["model"] = train(cohorts["probes"])
    else:
        report["forecast_errors"] = {name: score(gate, rows) for name, rows in cohorts.items()}
        report["summary"] = {}
        for (name, case), rows in totals.items():
            report["summary"].setdefault(name, {})[case] = summary(rows)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=("train", "check", "later"), required=True)
    for name in ("root", "clock-root", "aws-root", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--supplement-root", type=Path)
    parser.add_argument("--days", nargs="+", default=())
    args = parser.parse_args()
    training = None if args.group == "train" else TRAINING.read_bytes()
    result = study(args.group, args.root, args.clock_root, args.aws_root, training=training,
                   supplement_root=args.supplement_root, days=args.days)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
