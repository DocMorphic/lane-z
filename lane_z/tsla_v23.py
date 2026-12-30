"""Offline TSLA paper replay of order selection using 30, 60 and 120 second liquidity forecasts."""

import argparse
import json
from collections import Counter
from functools import partial
from pathlib import Path

import numpy as np

from .tsla_cadence import TARDIS_CHECK
from .tsla_execution import SYMBOL
from .tsla_events import MAX_AGE
from .tsla_v9 import parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest, resolve
from .tsla_v13 import save
from .tsla_v15 import CASH, read_ledger, save_ledger
from .tsla_v16 import evaluate_cases, totals
from .tsla_v18_train import inputs
from .tsla_v19 import STRESS, grouped, verified_clock
from .tsla_v20 import DAYS, FOLDER as V20, GROUPS, MAIN as BASE, history
from .tsla_v21 import MAIN as GATE
from .tsla_v21_policy import Entry, THIN, context
from .tsla_v21_train import PRIOR
from .tsla_v22 import (DIGEST as EARLY_DIGEST, FOLDER as V22, MAIN as EARLY, MODEL as EARLY_MODEL,
                       PREVIOUS as V21, REFERENCE, references)
from .tsla_v22_policy import Earlier
from .tsla_v22_timing import REPLAY
from .tsla_v22_train import NAMES as MARKET, forecast, signals
from .tsla_v23_labels import outcomes
from .tsla_v23_liquidity import DELAY_MS, FOLDER, ORDERS, features, predict as project
from .tsla_v23_liquidity_metrics import counts, summary
from .tsla_v23_metrics import metrics
from .tsla_v23_model import predict
from .tsla_v23_policy import Filter, LOCAL, MAIN, SHORT, accept, projections
from .tsla_v23_train import LIQ_DIGEST, examples, models


MODEL = FOLDER / "model.json"
DIGEST = "4d1810edbff6d66d023052ff8fa3e751f8672a3a1fbaaf97e1b6f19662227d60"
PREVIOUS = V22 / "replay"
CONTROLS = (LOCAL, THIN, BASE, GATE, EARLY)


def previous_days():
    return [frozen(folder / "summary.json", digest)["daily"] for folder, digest in
            ((V20, PRIOR), (V21, REFERENCE), (PREVIOUS, REPLAY))]


def ledgers(day, originals):
    v20, v21, v22 = [ref[day] for ref in originals]
    expected = references(day, v20, v21)
    old = read_ledger(PREVIOUS / f"{day}.json.gz", v22["ledger_sha256"])["runs"]
    if set(v22["reused"]) != set(expected):
        raise ValueError("unrecognized historical clocks")
    return {**expected, EARLY: old[EARLY]}


def cases(day, base, gate, fitted, grid, matrix, recent, projected, alerts):
    args = base, grid, matrix, recent
    choices = {BASE: Filter(*args, projected), GATE: Entry(*args, gate, rule=GATE, record=False),
               EARLY: Earlier(base, grid, matrix, alerts)}
    for k in (MAIN, LOCAL, THIN, *(STRESS if day in TARDIS_CHECK else ())):
        choices[k] = Filter(*args, projected, fitted, mode=MAIN if k in STRESS else k, record=k == MAIN)
    return {k: (DELAY_MS, {}, dict(choose=p, protect=True, **STRESS.get(k, {}))) for k, p in choices.items()}


def predictions(paths, policy, fitted, *, filtered=False):
    """Use all eligible submissions as the denominator, even the rejected or unfilled ones."""
    rows, x, opened = examples(policy, paths, fitted["assumptions"])
    full = predict(fitted["full"], x)
    short = predict(fitted["short"], x[:, :len(SHORT)])
    if filtered:
        if sum(r[3] for r in rows) != len(opened):
            raise ValueError("opening outside forecast window")
        # Confirm decisions from the single-order predictor before recording a batch.
        online = [policy.proposals[r[0], r[1]][2] for r in rows]
        np.testing.assert_allclose(full, np.asarray(online).reshape(-1, 3), rtol=1e-10, atol=1e-10)
    for row, p, q in zip(rows, full.tolist(), short.tolist(), strict=True):
        keep = accept(p, fitted["cutoff"])
        if filtered and not keep:
            raise ValueError("vetoed entry in primary replay")
        row.extend([p, q, keep, accept(q, fitted["cutoff"])])
    return rows


def session(day, root, capture, base, gate, liquidity, early, fitted, originals, download):
    expected = ledgers(day, originals)
    data, blocks, _ = history(root, day, capture)
    if _digest(blocks) != originals[0][day]["initial_clock_sha256"]:
        raise ValueError("changed initial clock")
    for ref in originals:
        old = ref[day]
        blocks = verified_clock(blocks, old["clock_checks"])
        if _digest(blocks) != old["clock_sha256"]:
            raise ValueError("changed reference block clock")
    _, states, prints, _, source = data
    local, start, stop, grid, matrix = inputs(data, day, capture)
    x = features(local, grid, matrix)
    moves = project(liquidity, x)
    projected = projections(grid, stop, moves)
    recent = context(local, start, stop, grid)
    # Recreate V22 with its original short-term signals on the same received book.
    quotes, ok = local.book.asof(grid, MAX_AGE)
    if not ok.all():
        raise ValueError("unavailable price on eligible grid")
    received = np.column_stack((quotes["bid"], quotes["ask"]))
    choices = signals(forecast(early, x[:, :, :len(MARKET)]), received, early["threshold_bps"])
    alerts = dict(zip(grid.tolist(), choices.tolist(), strict=True))
    # No order decision sees either the archive labels or the future coverage mask.
    actual, valid = outcomes(grid, states, blocks, stop)
    observed = counts(actual, moves, project(liquidity, x, simple=True), valid)
    checks = []
    for _ in range(10):
        policies = cases(day, base, gate, fitted, grid, matrix, recent, projected, alerts)
        parts, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, policies, tuple(policies))
        if not checks:
            if any(runs[k] != paths for k, paths in expected.items()):
                raise ValueError(f"{day} historical ledger changed")
            shadow = predictions(runs[BASE], policies[BASE][2]["choose"], fitted)
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    entries = predictions(runs[MAIN], policies[MAIN][2]["choose"], fitted, filtered=True)
    reused = [k for k, paths in expected.items() if runs[k] == paths]
    for k in reused:
        del runs[k]
    decisions = {}
    for key in (BASE, MAIN, LOCAL, THIN):
        policy = policies[key][2]["choose"]
        decisions[key] = dict(eligible=policy.attempted, kept=policy.allowed, too_late=policy.out_of_window)
    print(day, "finished", flush=True)
    return dict(intervals=parts, summary={k: totals(rows) for k, rows in parts.items()},
                clock_checks=checks, clock_sha256=_digest(blocks), reused=reused,
                liquidity=observed, decisions=decisions, ledger=dict(runs=runs, shadow=shadow, entries=entries))


def pooled(daily, days, forecasts, constant):
    scores = Counter()
    for d in days:
        scores.update(daily[d]["liquidity"])
    return dict(liquidity=summary(scores), **{
        k: metrics([r for d in days for r in forecasts[d][k]], constant) for k in ("shadow", "entries")})


def assess(daily, groups, all_dates):
    if tuple(daily) != DAYS or len(set(DAYS)) != len(DAYS):
        raise ValueError("expected every day exactly once")
    scores = groups["comparison"]["summary"]
    main = scores[MAIN]
    checks = dict(forecasts=all_dates["shadow"]["forecast_pass"])
    for k in (BASE, GATE, EARLY, LOCAL):
        other = scores[k]
        checks["beats_" + k] = (main.get("net_bps") is not None and other.get("net_bps") is not None
                                and main["net_usd"] > other["net_usd"] and main["net_bps"] > other["net_bps"])
    for group, dates in GROUPS.items():
        required = (MAIN, *STRESS) if group == "comparison" else (MAIN,)
        checks[group + "_cash"] = all(daily[d]["summary"][k].get("net_usd", 0) > CASH
                                      for d in dates for k in required)
    checks["double_slippage"] = all(daily[d]["summary"][MAIN].get("net_double_usd", 0) > CASH
                                    for d in TARDIS_CHECK)
    coverage = all(daily[d]["summary"][MAIN].get("both_share", 0) >= .8 for d in TARDIS_CHECK)
    return dict(checks=checks, comparison_coverage=coverage,
                decision="needs_confirmation" if all(checks.values()) else "failed")


def statistics(daily, forecasts, constant):
    groups = {name: {**grouped(daily, days, main=MAIN, controls=CONTROLS), **pooled(daily, days, forecasts, constant)}
              for name, days in GROUPS.items()}
    all_dates = pooled(daily, DAYS, forecasts, constant)
    return dict(groups=groups, all_dates=all_dates, assessment=assess(daily, groups, all_dates))


def study(root, output, workers, download):
    capture, _, base, gate, liquidity = models(root)
    early = frozen(EARLY_MODEL, EARLY_DIGEST)
    fitted = frozen(MODEL, DIGEST)
    if (fitted["liquidity_sha256"] != LIQ_DIGEST or fitted["delay_ms"] != DELAY_MS
            or fitted["floor_us"] != base["floor_us"] or tuple(fitted["days"]) != ORDERS
            or fitted["assumptions"] != gate["assumptions"] or max(ORDERS) >= min(DAYS)):
        raise ValueError("unexpected forecast inputs or timing")
    worker = partial(session, root=root, capture=capture, base=base["model"], gate=gate, liquidity=liquidity,
                     early=early, fitted=fitted, originals=previous_days(), download=download)
    daily = parallel(worker, DAYS, workers)
    stats = statistics(daily, {d: row["ledger"] for d, row in daily.items()}, fitted["full"]["constant"])
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", dict(
        mode="paper_only_archive_replay", version=23, symbol=SYMBOL, dates=GROUPS, assumptions=gate["assumptions"],
        model_sha256=DIGEST, liquidity_sha256=LIQ_DIGEST, v22_sha256=REPLAY, daily=daily, **stats))
    print(json.dumps(stats["assessment"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public clock evidence only")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output path")
    study(args.root, args.output_dir, args.workers, args.download)


if __name__ == "__main__":
    main()
