"""Exploratory execution checks on the fixed wide control with two historical TSLA feeds."""

import argparse
from functools import partial
from pathlib import Path

from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_days import _download_archive, _hourly_files, _load_archive
from .tsla_v10_replay import LocalQuotes
from .tsla_v11 import frozen
from .tsla_v11_december import load_day
from .tsla_v11_fills import REFERENCES
from .tsla_v13 import save
from .tsla_v13_days import _digest
from .tsla_v15 import observe, read_ledger, save_ledger
from .tsla_v16 import CASES, totals
from .tsla_v17 import STRESSES, replay_cases
from .tsla_v18 import MODEL, market


PRIMARY = "7db0713ff6a5f25e5b095cbb85b4d8f72409c8cc9b993f395380c77e9b40925f"
FOLDER = MODEL.parent / "replay"
BASE = Path("tsla-next/v18")
PINS = {
    "2026-09-01": "c7610107874b8607d95f9fb9e6f369f8cdac8aa9ebc2f2660662bf9740c3e1dc",
    "2026-10-01": "5d5726f6412a92093368f6bd077c6793b7d03553926a10ba712d5454fe4e7fcb",
    "2026-12-01": REFERENCES["nov30"],
}


def alternate(root, day, capture):
    if day == "2026-12-01":
        previous = frozen(REPORTS / "tsla-v11-v1-nov30.json", PINS[day])
        data = load_day(root, day)
        if previous["by_day"][day]["inputs"] != data[-1] or capture.audit != previous["recording"]:
            raise ValueError("unexpected December inputs")
    else:
        data = _load_archive(root / BASE, day, _hourly_files(day))
        if _digest(day, data[-1]) != PINS[day]:
            raise ValueError(f"{day} alternate input mismatch")
    return data


def wide(*_):
    return (1, -1)


def session(day, root, capture, download):
    _, start, stop, _ = window_bounds(day, "regular")
    reference = frozen(FOLDER / "summary.json", PRIMARY)["daily"][day]
    original = read_ledger(FOLDER / f"{day}.json.gz", reference["ledger_sha256"])["runs"]["wide_500"]
    intervals, clocks, ledgers = {}, {}, {}
    for feed in ("original", "alternate"):
        data = (market if feed == "original" else alternate)(root, day, capture)
        local = LocalQuotes(observe(data[0][SYMBOL], capture, start))
        cases = {"wide_500": (500, {}, {"choose": wide})}
        if feed == "original":
            for k in STRESSES:
                delay, timing, policy = CASES[k]
                cases[k] = (delay, timing, dict(policy, choose=wide))
        parts, runs, clocks[feed] = replay_cases(root, data, local, start, stop, cases, tuple(cases), download)
        for k, paths in parts.items():
            name = k if feed == "original" else "alternate_500"
            intervals[name] = paths
            if name == "wide_500":
                if runs[k] != original:
                    raise ValueError("original control changed")
            else:
                ledgers[name] = runs[k]
    print(day, "verified", flush=True)
    return dict(intervals=intervals, clock_checks=clocks, ledger=ledgers,
                summary={k: totals(parts) for k, parts in intervals.items()})


def paired(daily):
    matches = []
    for row in daily.values():
        parts = row["intervals"]
        for a, b in zip(parts["wide_500"], parts["alternate_500"], strict=True):
            if (a["start"], a["stop"]) != (b["start"], b["stop"]):
                raise ValueError("different coverage windows")
            if not (a["failure"] or b["failure"]):
                matches.append((a, b))
    return {k: totals(list(rows)) for k, rows in zip(("original", "alternate"), zip(*matches))}


def study(root, output, workers, download):
    if download:
        _download_archive(root / BASE, TARDIS_CHECK[:2])
    worker = partial(session, root=root, capture=recordings(root)[MEDIAN], download=download)
    daily = parallel(worker, TARDIS_CHECK, workers)
    summary = {k: totals([p for r in daily.values() for p in r["intervals"][k]])
               for k in daily[TARDIS_CHECK[0]]["intervals"]}
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", dict(mode="paper_only_archive_replay", version=18, exploratory=True,
         symbol="xyz:TSLA", replay_sha256=PRIMARY, alternate_pins=PINS, daily=daily,
         summary=summary, paired_intervals_only=paired(daily)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 4), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public books, prints and clocks")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output path")
    study(args.root, args.output_dir, args.workers, args.download)


if __name__ == "__main__":
    main()
