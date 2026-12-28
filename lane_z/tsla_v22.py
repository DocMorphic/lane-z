"""Historical paper test of joining the TSLA bid or ask ahead of a predicted quote move."""

import argparse
import json
from collections import Counter
from functools import partial
from pathlib import Path

import numpy as np

from .tsla_cadence import TARDIS_CHECK
from .tsla_execution import SYMBOL
from .tsla_v9 import parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest, resolve
from .tsla_v13 import save
from .tsla_v15 import CASH, read_ledger, save_ledger
from .tsla_v16 import evaluate_cases, totals
from .tsla_v18_train import inputs
from .tsla_v19 import STRESS, grouped, verified_clock
from .tsla_v20 import DAYS, FOLDER as V20, GROUPS, MAIN as BASE, history
from .tsla_v20_policy import Reentry
from .tsla_v21 import FOLDER as V21, MAIN as GATE
from .tsla_v21_policy import Entry, context
from .tsla_v21_train import PRIOR, setup
from .tsla_v22_audit import audit
from .tsla_v22_labels import outcomes
from .tsla_v22_metrics import counts, summary
from .tsla_v22_policy import Earlier, LATE, MAIN, ONLY, REVERSE
from .tsla_v22_train import (DELAY_MS, FOLDER, TRAIN, V21_DIGEST, V21_MODEL, changes, forecast,
                             observed, signals)


MODEL = FOLDER / "model.json"
DIGEST = "6d50cf98a777430c58e6ba7d2f1fb9ad056bcec5013f55e2636ec91bf25c6ae2"
PREVIOUS = V21 / "replay"
REFERENCE = "872e02a59c8200682b07d9d8d3d7de6c48276bcdf1af65fcaf78323951f7f11b"
CONTROLS = (BASE, GATE, LATE, REVERSE, ONLY)


def references(day, old, prior):
    original = read_ledger(V20 / f"{day}.json.gz", old["ledger_sha256"])["runs"][BASE]
    v21 = read_ledger(PREVIOUS / f"{day}.json.gz", prior["ledger_sha256"])["runs"]
    return {BASE: original if prior["reused_v20"] else v21[BASE], GATE: v21[GATE]}


def cases(day, base, gate, grid, matrix, recent, alerts):
    args = base, grid, matrix
    picks = {MAIN: Earlier(*args, alerts), BASE: Reentry(*args),
             GATE: Entry(*args, recent, gate, rule=GATE, record=False)}
    for mode in (LATE, REVERSE, ONLY):
        picks[mode] = Earlier(*args, alerts, mode)
    if day in TARDIS_CHECK:
        picks.update({name: Earlier(*args, alerts) for name in STRESS})
    return {k: (DELAY_MS, {}, dict(choose=p, protect=True, **STRESS.get(k, {}))) for k, p in picks.items()}


def log_requests(requested, grid, prediction, actual, endpoints):
    """Record submitted simulated prices, forecasts, relative book distances and subsequent moves."""
    arrival, prices, valid = endpoints
    lookup = dict(zip(grid.tolist(), range(len(grid)), strict=True))
    rows = []
    for (t, side), price in requested.items():
        i = lookup[t]
        mark = None
        if valid[i]:
            offset = np.rint((prices[i, 0] - price) * 100).astype(int).tolist()
            move = float(actual[i, :, 1].mean())
            mark = [int(arrival[i]), *offset, 0. if abs(move) < 1e-9 else move]
        rows.append([t, side, price, prediction[i].tolist(), mark])
    return rows


def reconcile(paths, rows, costs):
    requested, marks = {}, {}
    for t, side, price, _, mark in rows:
        key = t, side
        if key in requested:
            raise ValueError("duplicate join")
        requested[key] = price
        if mark is not None:
            arrival, bid, ask, move = mark
            marks[key] = (arrival, round(price + bid / 100, 2), round(price + ask / 100, 2), move)
    return audit(paths, requested, marks, costs)


def session(day, root, capture, base, gate, fitted, reference, previous, download):
    old, prior = reference[day], previous[day]
    data, blocks, _ = history(root, day, capture)
    if _digest(blocks) != old["initial_clock_sha256"]:
        raise ValueError("original clock changed")
    for item in (old, prior):
        blocks = verified_clock(blocks, item["clock_checks"])
        if _digest(blocks) != item["clock_sha256"]:
            raise ValueError("reference block clock changed")
    expected = references(day, old, prior)
    _, states, prints, _, source = data
    local, start, stop, grid, matrix = inputs(data, day, capture)
    quotes, x = observed(local, grid, matrix)
    prediction = forecast(fitted, x)
    choices = signals(prediction, quotes, fitted["threshold_bps"])
    alerts = dict(zip(grid.tolist(), choices.tolist(), strict=True))
    recent = context(local, start, stop, grid)
    # Forecast accuracy uses the frozen clock. Repairs for new order times only affect
    # the shared trading simulations and their order-specific execution audit.
    endpoints = outcomes(grid, states, blocks, stop)
    actual = changes(quotes, endpoints[1])
    score = counts(actual, prediction, endpoints[2], choices)
    checks = []
    for _ in range(10):
        policies = cases(day, base, gate, grid, matrix, recent, alerts)
        parts, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, policies, tuple(policies))
        if not checks and any(runs[k] != paths for k, paths in expected.items()):
            raise ValueError(f"{day} original V20 or V21 ledger changed")
        if not failures:
            break
        updated, audit_clock = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit_clock)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    if _digest(blocks) != prior["clock_sha256"]:
        endpoints = outcomes(grid, states, blocks, stop)
        actual = changes(quotes, endpoints[1])
    joins = log_requests(policies[MAIN][2]["choose"].requested, grid, prediction, actual, endpoints)
    joined = reconcile(runs[MAIN], joins, gate["assumptions"])
    reused = [k for k, paths in expected.items() if runs[k] == paths]
    for k in reused:
        del runs[k]
    print(day, "finished", flush=True)
    return dict(intervals=parts, summary={k: totals(rows) for k, rows in parts.items()},
                clock_checks=checks, clock_sha256=_digest(blocks), reused=reused, forecast=score,
                joined=joined, ledger=dict(runs=runs, joins=joins))


def pooled(daily, days):
    scores, joined = Counter(), Counter()
    wins = Counter(bid=0, ask=0, both=0)
    for d in days:
        scores.update(daily[d]["forecast"])
        joined.update(daily[d]["joined"])
        errors = summary(daily[d]["forecast"])["errors"]
        wins.update({k: int(v["post"]["improved"]) for k, v in errors.items()})
        wins["both"] += int(all(v["post"]["improved"] for v in errors.values()))
    return dict(forecast=summary(scores), days_improved=wins, joined=joined)


def assess(daily, groups, all_dates):
    if tuple(daily) != DAYS or len(set(DAYS)) != len(DAYS):
        raise ValueError("expected every day exactly once")
    scores = groups["comparison"]["summary"]
    main = scores[MAIN]
    checks = dict(quote_errors=all(v["post"]["improved"] for v in all_dates["forecast"]["errors"].values()))
    for k in (BASE, GATE, LATE):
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


def statistics(daily):
    groups = {name: {**grouped(daily, days, main=MAIN, controls=CONTROLS), **pooled(daily, days)}
              for name, days in GROUPS.items()}
    all_dates = pooled(daily, DAYS)
    return dict(groups=groups, all_dates=all_dates, assessment=assess(daily, groups, all_dates))


def study(root, output, workers, download):
    capture, reference, base = setup(root)
    gate, previous = frozen(V21_MODEL, V21_DIGEST), frozen(PREVIOUS / "summary.json", REFERENCE)
    fitted = frozen(MODEL, DIGEST)
    if (previous["model_sha256"] != V21_DIGEST or previous["v20_sha256"] != PRIOR
            or fitted["v21_model_sha256"] != V21_DIGEST or fitted["delay_ms"] != DELAY_MS
            or fitted["floor_us"] != base["floor_us"] or tuple(fitted["days"]) != TRAIN
            or fitted["horizon_seconds"] != 5 or gate["assumptions"] != reference["assumptions"]):
        raise ValueError("unexpected forecast inputs or timing")
    worker = partial(session, root=root, capture=capture, base=base["model"], gate=gate, fitted=fitted,
                     reference=reference["daily"], previous=previous["daily"], download=download)
    daily = parallel(worker, DAYS, workers)
    stats = statistics(daily)
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", dict(
        mode="paper_only_archive_replay", version=22, symbol=SYMBOL, dates=GROUPS,
        assumptions=gate["assumptions"], model_sha256=DIGEST, v21_sha256=REFERENCE, daily=daily, **stats))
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
