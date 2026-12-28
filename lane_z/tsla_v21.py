"""Offline TSLA replay with a forced-exit forecast at every proposed opening order."""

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
from .tsla_v15 import CASH, read_ledger, save_ledger
from .tsla_v16 import evaluate_cases, totals
from .tsla_v18_train import inputs
from .tsla_v19 import STRESS, grouped, verified_clock
from .tsla_v20 import (DAYS, DELAY_MS, DIGEST as BASE_MODEL, FOLDER as PREVIOUS, GROUPS,
                       MAIN as BASE, history)
from .tsla_v21_data import TRAIN
from .tsla_v21_metrics import metrics
from .tsla_v21_policy import Entry, HIGH, MAIN, THIN, context
from .tsla_v21_train import PRIOR, join, setup


FOLDER = PREVIOUS.parent.parent / "tsla-v21"
MODEL = FOLDER / "model.json"
DIGEST = "7d6322600f37df0f215a19bbde2ef1b3a4d35c34183546c88969615c117cc189"
CONTROLS = (BASE, HIGH, THIN)


def cases(day, args):
    strategies = {}
    for key in (BASE, MAIN, HIGH, THIN, *(STRESS if day in TARDIS_CHECK else ())):
        rule = None if key == BASE else MAIN if key in STRESS else key
        policy = Entry(*args, rule=rule, record=key in (BASE, MAIN))
        strategies[key] = DELAY_MS, {}, dict(choose=policy, protect=True, **STRESS.get(key, {}))
    return strategies


def session(day, root, capture, base, fitted, reference, download):
    old = reference[day]
    data, blocks, _ = history(root, day, capture)
    if _digest(blocks) != old["initial_clock_sha256"]:
        raise ValueError(f"{day} initial clock changed")
    blocks = verified_clock(blocks, old["clock_checks"])
    if _digest(blocks) != old["clock_sha256"]:
        raise ValueError(f"{day} V20 clock changed")
    original = read_ledger(PREVIOUS / f"{day}.json.gz", old["ledger_sha256"])["runs"][BASE]
    _, states, prints, _, source = data
    local, start, stop, grid, matrix = inputs(data, day, capture)
    args = base, grid, matrix, context(local, start, stop, grid), fitted
    checks = []
    for _ in range(10):
        policies = cases(day, args)
        parts, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, policies, tuple(policies))
        if not checks:
            if runs[BASE] != original:
                raise ValueError(f"{day} V20 shadow path changed")
            shadow = join(original, policies[BASE][2]["choose"].proposals, fitted["assumptions"])
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    openings = join(runs[MAIN], policies[MAIN][2]["choose"].proposals, fitted["assumptions"])
    reused = runs[BASE] == original
    if reused:
        del runs[BASE]
    proposals = {k: dict(attempted=p.attempted, allowed=p.allowed)
                 for k, (_, _, options) in policies.items() for p in (options["choose"],)}
    print(day, "finished", flush=True)
    return dict(intervals=parts, summary={k: totals(rows) for k, rows in parts.items()},
                clock_checks=checks, clock_sha256=_digest(blocks), reused_v20=reused, proposals=proposals,
                ledger=dict(runs=runs, shadow=shadow, openings=openings))


def assess(daily, groups):
    if tuple(daily) != DAYS or len(set(DAYS)) != len(DAYS):
        raise ValueError("expected every day exactly once")
    comparison = groups["comparison"]["summary"]
    main, old = comparison[MAIN], comparison[BASE]
    checks = dict(beats_v20=(main.get("net_bps") is not None and old.get("net_bps") is not None
                             and main["net_usd"] > old["net_usd"] and main["net_bps"] > old["net_bps"]))
    for group, dates in GROUPS.items():
        required = (MAIN, *STRESS) if group == "comparison" else (MAIN,)
        checks[group + "_cash"] = all(daily[d]["summary"][k].get("net_usd", 0) > CASH
                                      for d in dates for k in required)
    checks["double_slippage"] = all(daily[d]["summary"][MAIN].get("net_double_usd", 0) > CASH
                                    for d in TARDIS_CHECK)
    coverage = all(daily[d]["summary"][MAIN].get("both_share", 0) >= .8 for d in TARDIS_CHECK)
    return dict(checks=checks, comparison_coverage=coverage,
                decision="needs_confirmation" if all(checks.values()) else "failed")


def statistics(daily, shadow, constant):
    groups = {name: grouped(daily, days, main=MAIN, controls=CONTROLS) for name, days in GROUPS.items()}
    forecasts = {name: metrics([r for d in days for r in shadow[d]], constant)
                 for name, days in {**GROUPS, "all": DAYS}.items()}
    return dict(forecasts=forecasts, groups=groups, assessment=assess(daily, groups))


def study(root, output, workers, download):
    capture, previous, base = setup(root)
    fitted = frozen(MODEL, DIGEST)
    if (fitted["v20_model_sha256"] != BASE_MODEL or fitted["v20_summary_sha256"] != PRIOR
            or fitted["delay_ms"] != DELAY_MS or fitted["floor_us"] != base["floor_us"]
            or tuple(fitted["days"]) != TRAIN or fitted["assumptions"] != previous["assumptions"]):
        raise ValueError("unexpected forecast inputs or timing")
    worker = partial(session, root=root, capture=capture, base=base["model"], fitted=fitted,
                     reference=previous["daily"], download=download)
    daily = parallel(worker, DAYS, workers)
    shadow = {d: row["ledger"]["shadow"] for d, row in daily.items()}
    stats = statistics(daily, shadow, fitted["model"]["constant"])
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", dict(
        mode="paper_only_archive_replay", version=21, symbol=SYMBOL, dates=GROUPS,
        assumptions=previous["assumptions"], model_sha256=DIGEST, v20_sha256=PRIOR, daily=daily, **stats))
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
