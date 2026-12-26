"""Verify the V18 TSLA archives. Only --download requests public AWS clock columns."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from .tsla_cryptohft import load_archive
from .tsla_execution import SYMBOL
from .tsla_touch import touch_states
from .tsla_v5_data import supplemental_quotes
from .tsla_v6 import REPORTS, TRAINING, TRAINING_SHA256, load_day as fine_day
from .tsla_v6_clock import _download_day, aws_clock
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN
from .tsla_v10_days import _session
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest
from .tsla_v11_december import V4, _coverage
from .tsla_v11_fills import REFERENCES
from .tsla_v13 import PRIOR
from .tsla_v13_days import INPUT_SHA256, WEEKS, load_day as snapshot_day
from .tsla_v16_supplement import BOOKS
from .tsla_v17 import DAYS as COMPARISON, market as comparison_market


FINE = ("2026-05-01", "2026-06-01")
TRAIN = (FINE[0], *WEEKS[1], FINE[1])
LATE = ("2026-12-21", "2026-12-22", "2026-12-23")
DIRECTORY = Path("tsla-next/v18/aws")
PINS = {
    "fine": TRAINING_SHA256,
    "execution_only": {day: BOOKS[day][1] for day in FINE},
    "snapshots": {day: INPUT_SHA256[day] for day in WEEKS[1]},
    "comparison": PRIOR["regular"], "dec07": REFERENCES["dec07"], "dec14": REFERENCES["dec14"],
    "late": V4["diagnostic"],
    # All late TSLA trade times are already in the AWS clock. Pin both to the same digest.
    "blocks": {
        "2026-12-21": "c6e0560818461777f8801cb3e19d50586e11f3d8cc6b218f96db35832a3b209e",
        "2026-12-22": "9a30048f51b2a34c1b85f2c0e4de5f88e1181a65a5a2da2be8280754aa513c1f",
        "2026-12-23": "28e3ef70df6716b37e391d6570ca40465e3d35ad4489f394e3d7b0604da8988a",
    },
}


def _fine(root, day):
    base = root / "tsla-next"
    rows, states, prints, blocks, source = fine_day(root, base / "v5-new/clock", base / "v6/aws", None, day)
    expected = frozen(TRAINING, PINS["fine"])["by_day"][day]
    if source != {k: v for k, v in expected.items() if k != "coverage"}:
        raise ValueError(f"{day} training inputs changed")
    extra, hashes = supplemental_quotes(root / BOOKS[day][0], day, SYMBOL)
    if hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest() != PINS["execution_only"][day]:
        raise ValueError(f"{day} supplemental archive changed")
    # Extra snapshots are for matching only. Keep the original receipts and block clock.
    source["additional_execution_sha256"] = hashes
    return rows, touch_states(states, extra), prints, blocks, source


def _late(root, day):
    previous = frozen(REPORTS / "tsla-v4-diagnostic.json", PINS["late"])
    rows, states, prints, archive = load_archive(root / "tsla-fresh-cryptohft", day, ceil_receipts=True)
    hashes = {f["file"]: f["sha256"] for f in archive["files"]}
    if (len(hashes) != len(archive["files"]) or hashes != previous["by_day"][day]["sha256"]
            or archive["day"] != day or archive["receipt_rounding"] != "ceil_us"):
        raise ValueError(f"{day} market inputs differ from V4")
    clock, info = aws_clock(root / DIRECTORY, day)
    if info["sha256"] != PINS["blocks"][day]:
        raise ValueError(f"{day} AWS clock changed")
    source = dict(day=day, symbol="xyz:TSLA", source="CryptoHFTData", receipt_rounding="ceil_us",
                  sha256=hashes, aws=info, feed_valid_fraction_500ms=_coverage(rows, day))
    # As in V11 December, keep all received quotes while bounding the execution tape.
    _, states, prints, blocks, source = _session(day, rows[SYMBOL], states, prints, clock, source)
    source["block_sha256"] = _digest(blocks)
    if source["block_sha256"] != PINS["blocks"][day]:
        raise ValueError(f"{day} combined execution clock changed")
    return rows, states, prints, blocks, source


def market(root, day, capture):
    """Return received quotes, executable states, prints, block times and input audit."""
    root = Path(root)
    if day in COMPARISON:
        return comparison_market(root, day, capture)
    if day not in TRAIN + LATE:
        raise ValueError("unexpected V18 session")
    if capture.audit != frozen(REPORTS / "tsla-v11-regular.json", PINS["comparison"])["recording"]:
        raise ValueError("unexpected delivery recording")
    if day in FINE:
        return _fine(root, day)
    if day in LATE:
        return _late(root, day)
    return snapshot_day(root, day)


def download(root):
    folder = Path(root) / DIRECTORY
    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(partial(_download_day, folder), LATE))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="retrieve missing public December block times")
    args = parser.parse_args()
    if args.download:
        download(args.root)
    capture = recordings(args.root)[MEDIAN]
    for day in TRAIN + LATE:
        _, states, prints, blocks, _ = market(args.root, day, capture)
        print(day, len(states), "book states,", len(prints), "prints,", len(blocks), "block times", flush=True)


if __name__ == "__main__":
    main()
