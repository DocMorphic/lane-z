"""Exploratory V17 comparison using the saved alerts and an inventory-aware response."""

import argparse
from collections import Counter
from functools import partial
from pathlib import Path

import numpy as np

from .tsla_cadence import window_bounds
from .tsla_execution import SYMBOL
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_replay import LocalQuotes
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import observe, read_ledger, save_ledger
from .tsla_v16 import summarize, totals
from .tsla_v16_review import pair_fills
from .tsla_v17 import DAYS, DIGEST, GROUPS, MODEL, market, replay_cases
from .tsla_v17_signal import warnings


ORIGINAL = MODEL.parent / "replay"
SHA256 = "5887c31c8ead654f3f29a5a44b5b616ebad31c8fecef80259cdc30dc35bb4654"
POLICIES = ("warning_500", "keep_exit_500")


def session(day, root, capture, threshold, download):
    baseline = frozen(ORIGINAL / "summary.json", SHA256)["daily"][day]
    saved = read_ledger(ORIGINAL / f"{day}.json.gz", baseline["ledger_sha256"])
    alerts = warnings(np.array(saved["seconds_us"]), np.array(saved["probabilities"]), threshold)
    data = market(root, day, capture)
    _, start, stop, _ = window_bounds(day, "regular")
    local = LocalQuotes(observe(data[0][SYMBOL], capture, start))
    policies = {name: (500, {}, dict(widen=alerts, audit_warnings=True, keep_exit=name == "keep_exit_500"))
                for name in POLICIES}
    _, ledger, checks = replay_cases(root, data, local, start, stop, policies, POLICIES, download)
    original = ledger.pop("warning_500")
    reducing = [path["counts"].pop("reducing_warnings", 0) for path in original]
    if original != saved["runs"]["warning_500"]:
        raise ValueError(f"{day} warning control no longer matches")
    print(day, "verified", flush=True)
    return dict(reducing=reducing, paths=ledger["keep_exit_500"], clock_checks=checks)


def compare(original, trial, reducing, costs):
    """No dropping losses within a matched interval. Incomplete pairs receive no P&L."""
    results = {}
    for name in POLICIES:
        paths, paired, count = [], Counter(), 0
        for a, b, alerts in zip(original, trial, reducing, strict=True):
            if (a["start"], a["stop"]) != (b["start"], b["stop"]):
                raise ValueError("unmatched intervals")
            if a["failure"] or b["failure"]:
                continue
            if name == "warning_500":
                path = a
                count += alerts
            else:
                path = b
                count += b["counts"].get("reducing_warnings", 0)
            paths.append(summarize(path))
            paired.update(pair_fills(path["fills"], costs))
        if paths:
            results[name] = dict(totals=totals(paths), paired=dict(paired), reducing_warnings=count)
    return results


def grouped(baseline, daily, days):
    original, trial, reducing = [], [], []
    for day in days:
        record = read_ledger(ORIGINAL / f"{day}.json.gz", baseline["daily"][day]["ledger_sha256"])
        original.extend(record["runs"]["warning_500"])
        trial.extend(daily[day]["paths"])
        reducing.extend(daily[day]["reducing"])
    return dict(full=totals([summarize(path) for path in trial]),
                paired_intervals_only=compare(original, trial, reducing, baseline["assumptions"]))


def study(root, output, workers, download):
    baseline = frozen(ORIGINAL / "summary.json", SHA256)
    threshold = frozen(MODEL, DIGEST)["model"]["threshold"]
    worker = partial(session, root=root, capture=recordings(root)[MEDIAN], threshold=threshold, download=download)
    daily = parallel(worker, DAYS, workers)
    groups = {name: grouped(baseline, daily, days) for name, days in GROUPS.items()}
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        paths = row.pop("paths")
        row["summary"] = totals([summarize(path) for path in paths])
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", paths)
    save(output / "summary.json", dict(mode="paper_only_archive_replay", version=17, exploratory=True,
         symbol="xyz:TSLA", replay_sha256=SHA256, daily=daily, groups=groups))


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
