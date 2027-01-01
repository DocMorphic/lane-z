"""Offline TSLA paper replay of earlier exits based on predicted losses and net exit advantage."""

import argparse
import json
from functools import partial
from pathlib import Path

from .tsla_cadence import TARDIS_CHECK
from .tsla_execution import SYMBOL
from .tsla_v9 import parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest, resolve
from .tsla_v13 import save
from .tsla_v13_order import TimedBook
from .tsla_v15 import CASH, read_ledger, save_ledger
from .tsla_v16 import evaluate_cases, totals
from .tsla_v18_train import inputs
from .tsla_v19 import STRESS, grouped, paired, verified_clock
from .tsla_v20 import DAYS, GROUPS, history
from .tsla_v21_data import TRAIN
from .tsla_v21_policy import context
from .tsla_v23 import DIGEST as ENTRY_DIGEST, MODEL as ENTRY_MODEL, previous_days
from .tsla_v23_liquidity import DELAY_MS, FOLDER as PRIOR, V21_DIGEST, features, predict as project
from .tsla_v23_policy import Filter, LOCAL, MAIN as BASE, projections
from .tsla_v23_train import models
from .tsla_v24_metrics import metrics
from .tsla_v24_policy import Exit, LATE, MAIN, RISK, STOP
from .tsla_v24_train import FOLDER, comparisons


MODEL = FOLDER / "model.json"
DIGEST = "41521a966cffa4b80564a211ee9ecb0ccce768367976304b0f3f6885fe9f4b38"
PREVIOUS = PRIOR / "replay"
REFERENCE = "1dd1841844c1be6714f1a228e319117522a5002d33e2d33308a1c7b52626d9e6"
SHORT_EXIT = "short_exit_500"
CONTROLS = (BASE, RISK, STOP, LATE, LOCAL, SHORT_EXIT)


def reference(day, original):
    ledger = read_ledger(PREVIOUS / f"{day}.json.gz", original[day]["ledger_sha256"])
    return {k: ledger["runs"][k] for k in (BASE, LOCAL)}


def cases(day, base, grid, matrix, recent, projected, entry, fitted):
    policies = {}
    for key in (MAIN, *CONTROLS, *(STRESS if day in TARDIS_CHECK else ())):
        rule = LOCAL if key in (LOCAL, SHORT_EXIT) else BASE
        policy = Filter(base, grid, matrix, recent, projected, entry, mode=rule, record=False)
        mode = MAIN if key in STRESS or key == SHORT_EXIT else key
        observe = Exit(policy.market, recent, fitted["assumptions"], fitted,
                       mode=None if key in (BASE, LOCAL) else mode, record=key in (BASE, MAIN),
                       on_fire=policy.history.observe)
        policies[key] = (DELAY_MS, {}, dict(choose=policy, protect=True, decide_exit=observe,
                                            exit_samples={} if key == BASE else None, **STRESS.get(key, {})))
    return policies


def session(day, root, capture, base, liquidity, entry, fitted, originals, download):
    expected = reference(day, originals[-1])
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
    projected = projections(grid, stop, project(liquidity, features(local, grid, matrix)))
    recent = context(local, start, stop, grid)
    checks = []
    for _ in range(10):
        policies = cases(day, base, grid, matrix, recent, projected, entry, fitted)
        parts, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, policies, tuple(policies))
        if not checks:
            if any(runs[k] != paths for k, paths in expected.items()):
                raise ValueError(f"{day} historical ledger changed")
            # Score the model on the original positions before any repairs for new policies.
            baseline = policies[BASE][2]
            book = TimedBook(states, prints, blocks, outbound_ms=DELAY_MS)
            shadow = comparisons(runs[BASE], baseline["decide_exit"].log, baseline["exit_samples"],
                                 book, local, fitted["assumptions"])
            omitted = len(baseline["decide_exit"].log) - len(shadow)
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    reused = [k for k, paths in expected.items() if runs[k] == paths]
    for k in reused:
        del runs[k]
    decisions = list(policies[MAIN][2]["decide_exit"].log.values())
    print(day, "finished", flush=True)
    return dict(intervals=parts, summary={k: totals(rows) for k, rows in parts.items()},
                clock_checks=checks, clock_sha256=_digest(blocks), reused=reused, incomplete_checks=omitted,
                ledger=dict(runs=runs, shadow=shadow, decisions=decisions))


def assess(daily, forecasts):
    if tuple(daily) != DAYS or len(set(DAYS)) != len(DAYS):
        raise ValueError("expected every day exactly once")
    scores = paired(daily, DAYS, BASE, main=MAIN)["matched_intervals"]
    main, base = scores.get(MAIN, {}), scores.get(BASE, {})
    checks = dict(forecasts=forecasts["forecast_pass"],
                  beats_v23=main.get("net_bps") is not None and base.get("net_bps") is not None
                  and main["net_usd"] > base["net_usd"] and main["net_bps"] > base["net_bps"])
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
    def pooled(days):
        return metrics([r for d in days for r in forecasts[d]["shadow"]], constant)

    groups = {name: dict(grouped(daily, days, main=MAIN, controls=CONTROLS), shadow=pooled(days))
              for name, days in GROUPS.items()}
    all_dates = pooled(DAYS)
    return dict(groups=groups, all_dates=all_dates, assessment=assess(daily, all_dates))


def study(root, output, workers, download):
    capture, _, base, gate, liquidity = models(root)
    entry, fitted = frozen(ENTRY_MODEL, ENTRY_DIGEST), frozen(MODEL, DIGEST)
    previous = frozen(PREVIOUS / "summary.json", REFERENCE)
    if (fitted["v21_sha256"] != V21_DIGEST or fitted["delay_ms"] != DELAY_MS
            or fitted["floor_us"] != base["floor_us"] or tuple(fitted["days"]) != TRAIN
            or fitted["assumptions"] != gate["assumptions"] or max(TRAIN) >= min(DAYS)
            or previous["model_sha256"] != ENTRY_DIGEST or entry["assumptions"] != fitted["assumptions"]):
        raise ValueError("unexpected forecast inputs or timing")
    worker = partial(session, root=root, capture=capture, base=base["model"], liquidity=liquidity,
                     entry=entry, fitted=fitted, originals=[*previous_days(), previous["daily"]], download=download)
    daily = parallel(worker, DAYS, workers)
    stats = statistics(daily, {d: row["ledger"] for d, row in daily.items()}, fitted["model"]["constant"])
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", dict(
        mode="paper_only_archive_replay", version=24, symbol=SYMBOL, dates=GROUPS, assumptions=gate["assumptions"],
        model_sha256=DIGEST, entry_sha256=ENTRY_DIGEST, v23_sha256=REFERENCE, daily=daily, **stats))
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
