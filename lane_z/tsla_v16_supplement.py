"""Cross-check early V16 placement and exit prices with a second TSLA book archive."""

import argparse
import hashlib
import json
from pathlib import Path
from time import sleep

from .tsla_execution import SYMBOL
from .tsla_v5_data import supplemental_quotes
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN
from .tsla_v10_days import _fetch, _hourly_files
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v14_days import DIRECTORY as EXISTING
from .tsla_v15 import save_ledger
from .tsla_v16 import CASES, session, totals


PRIMARY = "fc75d5675300ab9a3a1d08e42dd76ac3a32b8e74fd6b561f80f6cdd57216c908"
BOOKS = {
    "2026-05-01": (EXISTING, "c36d7294f75c234514bcd8b807146274ffdd42ff949144f2ca51471682077dc2"),
    "2026-06-01": (EXISTING, "f3137f29651bb698c61da80f40093cf7db0502efcb3e0d91752e916d67222e80"),
    "2026-07-01": (Path("tsla-next/v16/days"), "270baa2d6f7289dcf5dd2bd325dc20b424597c5dbf690640bf01ac98d0f053fa"),
}


def study(root, output, download):
    original = frozen(REPORTS / "tsla-v16/summary.json", PRIMARY)
    capture = recordings(root)[MEDIAN]
    if capture.audit != original["recording"]:
        raise ValueError("unexpected recording")
    daily = {}
    for day, (folder, expected) in BOOKS.items():
        base = root / folder
        if download:
            for _, kind, name in _hourly_files(day):
                if kind == "orderbook" and not (base / name).exists():
                    _fetch(base, name)
                    sleep(1)
        extra, hashes = supplemental_quotes(base, day, SYMBOL)
        if hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest() != expected:
            raise ValueError(f"{day} supplemental archive changed")
        row = session(day, root, capture, download, extra=extra)
        row["books_sha256"] = hashes
        daily[day] = row
    summary = {k: totals([p for r in daily.values() for p in r["intervals"][k]]) for k in CASES}
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", {
        "mode": "paper_only_archive_replay", "version": 16, "symbol": original["symbol"],
        "execution_cross_check_only": True, "primary_sha256": PRIMARY,
        "assumptions": original["assumptions"], "daily": daily, "summary": summary,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--download", action="store_true", help="retrieve missing public books and clock evidence")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output path")
    study(args.root, args.output_dir, args.download)


if __name__ == "__main__":
    main()
