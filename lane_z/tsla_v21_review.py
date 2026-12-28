"""Reconcile V21 forecasts, matched intervals and realized exit costs without market data."""

import argparse
import json
from collections import Counter
from math import fsum, isclose
from pathlib import Path

import numpy as np

from .data import BPS
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import read_ledger
from .tsla_v16 import summarize, totals
from .tsla_v16_review import pair_fills
from .tsla_v21 import (BASE, CONTROLS, DAYS, DIGEST, FOLDER, GROUPS, MAIN, MODEL, PREVIOUS, PRIOR,
                       TRAIN, statistics)
from .tsla_v21_model import Predictor
from .tsla_v21_policy import accept
from .tsla_v21_train import estimate, join


def check_fit(fitted):
    samples = read_ledger(FOLDER / "openings.json.gz", fitted["samples_sha256"])
    if tuple(samples) != TRAIN or any(len(samples[d]) != fitted["daily"][d]["openings"] for d in TRAIN):
        raise ValueError("training calendar or count mismatch")
    refit, cap = estimate([r for day in TRAIN for r in samples[day]])
    for field in ("constant", "center", "scale", "intercept", "slopes"):
        np.testing.assert_allclose(refit[field], fitted["model"][field], rtol=1e-10, atol=1e-10)
    days = fitted["daily"].values()
    rate = sum(d["kept"] for d in days) / sum(d["proposals"] for d in days)
    if rate != fitted["keep_rate"] or not isclose(cap, fitted["cost_q75_bps"]):
        raise ValueError("control threshold mismatch")


def check_openings(paths, rows, fitted, gated):
    predictor = Predictor(fitted["model"])
    proposals = {}
    for r in rows:
        key = r["sent"], r["side"]
        pred = r["forecast"]
        np.testing.assert_allclose(predictor(r["x"]), pred, rtol=1e-10, atol=1e-10)
        keep = not gated or accept(MAIN, fitted, pred, *key)
        proposals[key] = r["price"], r["x"], pred, keep
    if join(paths, proposals, fitted["assumptions"]) != rows:
        raise ValueError("opening forecast or outcome mismatch")


def breakdown(intervals, exits):
    result = totals(intervals)
    cash = Counter()
    for part in exits:
        cash.update(part)
    if not isclose(result["net_usd"], cash["resting_net_usd"] + cash["forced_net_usd"], abs_tol=1e-9):
        raise ValueError("unreconciled exit cash")
    keys = ("intervals", "net_usd", "net_double_usd", "net_bps", "turnover_usd", "gross_usd",
            "fees_usd", "slippage_usd", "both_share", "filled_orders")
    return {**{k: result[k] for k in keys},
            **{k: cash[k] for k in ("resting_net_usd", "forced_net_usd", "resting_lots", "forced_lots", "forced_exits")}}


def common(daily, exits, days, names):
    """Report a separate denominator for each comparison. Never assign zero to a gap."""
    valid, complete, full = [], [], []
    for day in days:
        groups = [daily[day]["intervals"][k] for k in names]
        aligned = list(zip(*groups, strict=True))
        good = []
        for i, parts in enumerate(aligned):
            if len({(p["start"], p["stop"]) for p in parts}) != 1:
                raise ValueError("misaligned interval")
            if all(not p["failure"] for p in parts):
                good.append((day, i))
        valid.extend(good)
        if good and len(good) == len(aligned):
            complete.append(day)
            full.extend(good)

    def combine(pairs):
        return {k: breakdown([daily[d]["intervals"][k][i] for d, i in pairs],
                             [exits[d][k][i] for d, i in pairs]) for k in names} if pairs else {}

    return dict(complete_dates=complete, full=combine(full), matched=combine(valid))


def cash_forecast(rows, costs):
    """Report the same opening-order estimates in USDC, retaining zero-cost outcomes."""
    size = costs["size_lots"] * costs["lot_size"]
    forced = [r for r in rows if r["forced_lots"]]
    result = dict(openings=len(rows), forced_openings=len(forced))
    for group, items in (("conditional", forced), ("all", rows)):
        expected = []
        for r in items:
            p, cost, _ = r["forecast"]
            value = size * r["price"] * cost / BPS
            expected.append(value if group == "conditional" else p * value)
        result[group] = dict(predicted_cost_usd=fsum(expected)/len(items),
                             observed_cost_usd=fsum(r["forced_cost_usd"] for r in items)/len(items)) if items else None
    return result


def review(folder):
    fitted = frozen(MODEL, DIGEST)
    check_fit(fitted)
    old = frozen(PREVIOUS / "summary.json", PRIOR)
    report = json.loads((folder / "summary.json").read_bytes())
    costs = fitted["assumptions"]
    if report["model_sha256"] != DIGEST or report["v20_sha256"] != PRIOR or report["assumptions"] != costs:
        raise ValueError("changed model, baseline or costs")
    daily, shadow, exits, entered = report["daily"], {}, {}, []
    for d, info in daily.items():
        ledger = read_ledger(folder / f"{d}.json.gz", info["ledger_sha256"])
        original = read_ledger(PREVIOUS / f"{d}.json.gz", old["daily"][d]["ledger_sha256"])["runs"][BASE]
        runs = ledger["runs"]
        if info["reused_v20"]:
            if BASE in runs:
                raise ValueError("duplicate V20 paths")
            runs[BASE] = original
        if set(runs) != set(info["intervals"]):
            raise ValueError("unexpected policy list")
        shadow[d] = ledger["shadow"]
        check_openings(original, shadow[d], fitted, False)
        check_openings(runs[MAIN], ledger["openings"], fitted, True)
        entered.extend(ledger["openings"])
        exits[d] = {}
        for case, paths in runs.items():
            parts = [summarize(path) for path in paths]
            if parts != info["intervals"][case] or totals(parts) != info["summary"][case]:
                raise ValueError(f"{d} unreconciled {case}")
            by_interval = []
            for p in paths:
                if p["failure"]:
                    by_interval.append(None)
                    continue
                cash = pair_fills(p["fills"], costs)
                cash["forced_exits"] = sum(not f["maker"] for f in p["fills"])
                by_interval.append(cash)
            exits[d][case] = by_interval
    stats = statistics(daily, shadow, fitted["model"]["constant"])
    if any(v != report[k] for k, v in stats.items()):
        raise ValueError("inconsistent forecast scores, assessment or grouped totals")
    return dict(shadow_cash=cash_forecast([r for d in DAYS for r in shadow[d]], costs),
                primary_cash=cash_forecast(entered, costs),
                primary=common(daily, exits, DAYS, (MAIN,)),
                paired=common(daily, exits, DAYS, (MAIN, BASE)),
                controls=common(daily, exits, DAYS, (MAIN, *CONTROLS)),
                comparison=common(daily, exits, GROUPS["comparison"], tuple(daily[DAYS[0]]["intervals"])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=FOLDER / "replay")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = review(args.folder)
    if args.output:
        save(args.output, result)
    else:
        print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
