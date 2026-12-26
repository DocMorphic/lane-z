"""Frozen maker warnings on archived TSLA sessions. No order or account clients."""

import argparse
import json
from collections import Counter
from functools import partial
from pathlib import Path

from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_replay import LocalQuotes
from .tsla_v11 import frozen, inputs
from .tsla_v11_clock import resolve
from .tsla_v11_december import WEEKS, load_day
from .tsla_v11_fills import REFERENCES
from .tsla_v13 import PRIOR, save
from .tsla_v15 import CASH, observe, read_ledger, save_ledger
from .tsla_v16 import CASES, evaluate_cases, totals
from .tsla_v16_supplement import PRIMARY
from .tsla_v17_signal import audit, features, labels, predict, warnings


MODEL = REPORTS / "tsla-v17/model.json"
DIGEST = "61b52462ee6318932dd2a673ea58ed5e0d3ba79f040684d032f3eac82301017a"
GROUPS = {"comparison": TARDIS_CHECK, "dec07": WEEKS[1], "dec14": WEEKS[2]}
DAYS = sum(GROUPS.values(), ())
CONTROLS = ("v16_500", "opposite_500")
PAIRED = ("warning_500", *CONTROLS)
STRESSES = tuple(k for k in CASES if k not in ("base_500", "unskewed_500"))


def market(root, day, capture):
    if day in TARDIS_CHECK:
        data, _ = inputs(root, day, capture)
        prior = frozen(REPORTS / "tsla-v11-regular.json", PRIOR["regular"])
    else:
        group = next(k for k, dates in GROUPS.items() if day in dates)
        data = load_day(root, day)
        prior = frozen(REPORTS / f"tsla-v11-v1-{group}.json", REFERENCES[group])
    if data[-1] != prior["by_day"][day]["inputs"] or capture.audit != prior["recording"]:
        raise ValueError(f"{day} changed market data or delivery clock")
    return data


def cases(alerts, stress):
    result = {"warning_500": (500, {}, {"widen": alerts}), "v16_500": CASES["base_500"],
              "opposite_500": (500, {}, {"widen": {t: -s for t, s in alerts.items()}})}
    if stress:
        for name in STRESSES:
            delay, timing, policy = CASES[name]
            result[name] = (delay, timing, dict(policy, widen=alerts))
    return result


def replay_cases(root, data, local, start, stop, policies, keep, download):
    _, states, prints, blocks, source = data
    checks = []
    for _ in range(10):
        paths, ledger, failures = evaluate_cases(states, prints, blocks, local, start, stop, policies, keep)
        if not failures:
            break
        updated, audit_clock = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit_clock)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    return paths, ledger, checks


def session(day, root, capture, model, download):
    data = market(root, day, capture)
    rows, states, prints, _, _ = data
    _, start, stop, _ = window_bounds(day, "regular")
    local = LocalQuotes(observe(rows[SYMBOL], capture, start))
    grid, matrix, prices = features(local.book, prints, start, stop, capture.clocks[SYMBOL].median_age)
    probs = predict(model, matrix)
    alerts = warnings(grid, probs, model["threshold"])
    policies = cases(alerts, day in TARDIS_CHECK)
    paths, ledger, checks = replay_cases(root, data, local, start, stop, policies, PAIRED, download)
    if day in TARDIS_CHECK:
        folder = REPORTS / "tsla-v16"
        reference = frozen(folder / "summary.json", PRIMARY)["daily"][day]
        if read_ledger(folder / f"{day}.json.gz", reference["ledger_sha256"]) != ledger["v16_500"]:
            raise ValueError(f"{day} V16 control changed")
    # Keep the entire delayed signal and label audit downstream of the replay.
    y = labels(grid, prices, prints, states)
    record = dict(seconds_us=grid.tolist(), probabilities=probs.tolist(), labels=y.tolist(), runs=ledger)
    print(day, "finished", flush=True)
    return dict(signal=audit(grid, alerts, y), intervals=paths, clock_checks=checks, ledger=record,
                summary={key: totals(parts) for key, parts in paths.items()})


def grouped(daily, days):
    signal = Counter()
    for day in days:
        signal.update(daily[day]["signal"])
    cases_by_day = [daily[d]["intervals"] for d in days]
    results = {k: totals([p for r in cases_by_day for p in r[k]]) for k in cases_by_day[0]}
    pairs = []
    for r in cases_by_day:
        for paths in zip(*(r[k] for k in PAIRED), strict=True):
            if len({(p["start"], p["stop"]) for p in paths}) != 1:
                raise ValueError("interval mismatch")
            if not any(p["failure"] for p in paths):
                pairs.append(paths)
    diagnostic = {k: totals([p[i] for p in pairs]) for i, k in enumerate(PAIRED)} if pairs else {}
    return dict(signal=dict(signal), summary=results, paired_intervals_only=diagnostic)


def assess(daily, groups):
    if set(daily) != set(DAYS):
        raise ValueError("expected all V17 sessions")
    first = groups["comparison"]
    scores = first["summary"]
    signal = first["signal"]
    warning = scores["warning_500"]
    checks = dict(coverage=all(daily[d]["summary"]["warning_500"].get("both_share", 0) >= .8
                               for d in TARDIS_CHECK),
                  direction=signal["warned_events"] > signal["opposite_events"])
    for key in CONTROLS:
        control = scores[key]
        checks["beats_" + key] = (warning.get("net_bps") is not None and control.get("net_bps") is not None
                                  and warning["net_usd"] > control["net_usd"]
                                  and warning["net_bps"] > control["net_bps"])
    for group, days in GROUPS.items():
        required = ("warning_500", *STRESSES) if group == "comparison" else ("warning_500",)
        checks[group + "_cash"] = all(daily[d]["summary"][k].get("net_usd", 0) > CASH
                                      for d in days for k in required)
    checks["double_slippage"] = all(daily[d]["summary"]["warning_500"].get("net_double_usd", 0) > CASH
                                    for d in TARDIS_CHECK)
    return dict(checks=checks, decision="needs_confirmation" if all(checks.values()) else "failed")


def study(root, output, workers, download):
    fitted = frozen(MODEL, DIGEST)
    capture = recordings(root)[MEDIAN]
    if fitted["floor_us"] != capture.clocks[SYMBOL].median_age or max(fitted["days"]) >= min(DAYS):
        raise ValueError("invalid delivery floor or date overlap")
    worker = partial(session, root=root, capture=capture, model=fitted["model"], download=download)
    daily = parallel(worker, DAYS, workers)
    groups = {name: grouped(daily, days) for name, days in GROUPS.items()}
    verdict = assess(daily, groups)
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", {
        "mode": "paper_only_archive_replay", "version": 17, "symbol": "xyz:TSLA",
        "model_sha256": DIGEST, "v16_sha256": PRIMARY,
        "assumptions": frozen(REPORTS / "tsla-v16/summary.json", PRIMARY)["assumptions"],
        "input_sha256": dict(comparison=PRIOR["regular"], dec07=REFERENCES["dec07"], dec14=REFERENCES["dec14"]),
        "dates": GROUPS, "daily": daily, "groups": groups, "assessment": verdict,
    })
    print(json.dumps(verdict))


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
