"""Frozen V18 TSLA order-value policy, paired shadow checks and stateful paper replays."""

import argparse
import json
from functools import partial
from pathlib import Path

import numpy as np

from .tsla_cadence import TARDIS_CHECK
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import resolve
from .tsla_v13 import save
from .tsla_v13_order import TimedBook
from .tsla_v15 import CASH, read_ledger, save_ledger
from .tsla_v16 import CASES, evaluate_cases, totals
from .tsla_v17 import DIGEST as V17_DIGEST, GROUPS as V17_GROUPS, MODEL as V17_MODEL, STRESSES
from .tsla_v17_inventory import ORIGINAL, SHA256 as V17_SHA256
from .tsla_v17_signal import predict, warnings
from .tsla_v18_data import TRAIN, LATE, PINS, market
from .tsla_v18_train import examples, inputs
from .tsla_v18_value import Policy, select


MODEL = REPORTS / "tsla-v18/model.json"
DIGEST = "2dd8a5a2f367abe86d55cfeed4c1e8a749dee72728d3cbc54a5ccf2b2eed831c"
GROUPS = {**V17_GROUPS, "dec21": LATE}
DAYS = sum(GROUPS.values(), ())
CONTROLS = ("v16_500", "v17_500", "wide_500")
PAIRED = ("value_500", *CONTROLS)


def cases(day, model, grid, matrix, alerts):
    live = Policy(model, grid, matrix, record=True)
    samples = [] if day in TARDIS_CHECK else None
    result = {"value_500": (500, {}, {"choose": live}),
              "v16_500": (500, {}, {"samples": samples}),
              "v17_500": (500, {}, {"widen": alerts}),
              "wide_500": (500, {}, {"choose": lambda *_: (1, -1)})}
    if day in TARDIS_CHECK:
        policy = Policy(model, grid, matrix)
        for k in STRESSES:
            delay, timing, flags = CASES[k]
            result[k] = (delay, timing, dict(flags, choose=policy))
    return result, live, samples


def check_previous(day, runs):
    """Reuse unchanged V17 controls by reference only after full order and fill equality."""
    if day in LATE:
        return
    row = frozen(ORIGINAL / "summary.json", V17_SHA256)["daily"][day]
    earlier = read_ledger(ORIGINAL / f"{day}.json.gz", row["ledger_sha256"])["runs"]
    for current, prior in (("v16_500", "v16_500"), ("v17_500", "warning_500")):
        if runs.pop(current) != earlier[prior]:
            raise ValueError(f"{day} {current} control changed")


def shadow_stats(rows):
    """Means over matched decisions, never portfolio returns. Rows store bid first."""
    pred = np.array([r[1:5] for r in rows]).reshape(-1, 2, 2)
    truth = np.array([r[5:9] for r in rows]).reshape(-1, 2, 2)
    choices = [select(scores) for scores in pred]
    ix = [(i, 0 if side[0] == 1 else 1) for i, side in enumerate(choices) if side]
    result = dict(complete=len(rows), selected=len(ix))
    if not ix:
        return result
    times, sides = zip(*ix)
    estimates = pred[times, sides]
    actual = truth[times, sides]
    change = actual[:, 1] - actual[:, 0]
    result.update(predicted_normal_usd=float(estimates[:, 0].mean()), predicted_wide_usd=float(estimates[:, 1].mean()),
                  normal_usd=float(actual[:, 0].mean()), wide_usd=float(actual[:, 1].mean()),
                  predicted_delta_usd=float((estimates[:, 1] - estimates[:, 0]).mean()),
                  actual_delta_usd=float(change.mean()), better=int((change > 0).sum()),
                  worse=int((change < 0).sum()), same=int((change == 0).sum()))
    return result


def session(day, root, capture, model, previous, download):
    data = market(root, day, capture)
    _, states, prints, blocks, source = data
    local, start, stop, grid, matrix = inputs(data, day, capture)
    alerts = warnings(grid, predict(previous, matrix), previous["threshold"])
    checks = []
    for _ in range(10):
        policies, live, samples = cases(day, model, grid, matrix, alerts)
        paths, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, policies, PAIRED)
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    check_previous(day, runs)
    ledger = dict(runs=runs, decisions=[[t, *entry] for t, entry in live.log.items()])
    row = dict(clock_checks=checks, ledger=ledger, intervals=paths,
               summary={k: totals(parts) for k, parts in paths.items()})
    if samples is not None:
        # The model's actual session has finished before any shadow outcomes are computed.
        book = TimedBook(states, prints, blocks, outbound_ms=500)
        times, x, y, reasons = examples(samples, book, local, stop, grid, matrix)
        estimates = live.predict(x)
        ledger["shadow"] = [[t, *p.ravel().tolist(), *v.ravel().tolist()]
                            for t, p, v in zip(times, estimates, y, strict=True)]
        row["shadow"] = dict(shadow_stats(ledger["shadow"]), omitted=len(samples)-len(times), reasons=reasons)
    print(day, "finished", flush=True)
    return row


def grouped(daily, days):
    paths = [daily[d]["intervals"] for d in days]
    scores = {k: totals([p for r in paths for p in r[k]]) for k in paths[0]}
    shared = []
    for r in paths:
        for ps in zip(*(r[k] for k in PAIRED), strict=True):
            if len({(p["start"], p["stop"]) for p in ps}) != 1:
                raise ValueError("mismatched intervals")
            if all(not p["failure"] for p in ps):
                shared.append(ps)
    matched = {k: totals([p[i] for p in shared]) for i, k in enumerate(PAIRED)} if shared else {}
    return dict(summary=scores, paired_intervals_only=matched)


def assess(daily, groups, shadow):
    if tuple(daily) != DAYS:
        raise ValueError("missing or reordered dates")
    main = groups["comparison"]["summary"]
    value = main["value_500"]
    checks = dict(coverage=all(daily[d]["summary"]["value_500"].get("both_share", 0) >= .8 for d in TARDIS_CHECK),
                  local_improvement=shadow.get("actual_delta_usd", 0) > 0)
    for k in CONTROLS:
        control = main[k]
        checks["beats_" + k] = (value.get("net_bps") is not None and control.get("net_bps") is not None
                                and value["net_usd"] > control["net_usd"] and value["net_bps"] > control["net_bps"])
    for group, days in GROUPS.items():
        required = ("value_500", *STRESSES) if group == "comparison" else ("value_500",)
        checks[group + "_cash"] = all(daily[d]["summary"][k].get("net_usd", 0) > CASH
                                      for d in days for k in required)
    checks["double_slippage"] = all(daily[d]["summary"]["value_500"].get("net_double_usd", 0) > CASH
                                    for d in TARDIS_CHECK)
    return dict(checks=checks, decision="needs_confirmation" if all(checks.values()) else "failed")


def study(root, output, workers, download):
    fitted = frozen(MODEL, DIGEST)
    previous = frozen(V17_MODEL, V17_DIGEST)
    capture = recordings(root)[MEDIAN]
    if (tuple(fitted["days"]) != TRAIN or max(TRAIN) >= min(DAYS)
            or fitted["floor_us"] != capture.clocks[SYMBOL].median_age
            or previous["floor_us"] != fitted["floor_us"]):
        raise ValueError("unexpected training dates or feed timing")
    worker = partial(session, root=root, capture=capture, model=fitted["model"],
                     previous=previous["model"], download=download)
    daily = parallel(worker, DAYS, workers)
    groups = {name: grouped(daily, days) for name, days in GROUPS.items()}
    shadow = shadow_stats([r for d in TARDIS_CHECK for r in daily[d]["ledger"]["shadow"]])
    verdict = assess(daily, groups, shadow)
    output.mkdir(parents=True, exist_ok=False)
    for day, info in daily.items():
        info["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", info.pop("ledger"))
    save(output / "summary.json", dict(
        mode="paper_only_archive_replay", version=18, symbol="xyz:TSLA", dates=GROUPS,
        assumptions=frozen(ORIGINAL / "summary.json", V17_SHA256)["assumptions"],
        model_sha256=DIGEST, v17_model_sha256=V17_DIGEST, v17_sha256=V17_SHA256, inputs=PINS,
        daily=daily, groups=groups, shadow=shadow, assessment=verdict))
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
