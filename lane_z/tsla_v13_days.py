"""Verify two fixed weeks of TSLA books, trades and AWS block times for offline V13 replay."""

import argparse
import hashlib
import json
from pathlib import Path

from .tsla_v10_days import _download_archive, _hourly_files, _load_archive
from .tsla_v11_days import _trade_times


WEEKS = (tuple(f"2026-04-{n}" for n in range(20, 25)), tuple(f"2026-05-{n:02d}" for n in range(4, 9)))
DAYS = WEEKS[0] + WEEKS[1]
DIRECTORY = Path("tsla-next/v13/days")
INPUT_SHA256 = {
    "2026-04-20": "06fccdc5ff7036b8c3ce4dc06425053f2ed3707e03554b500dbf6c5bf58173e1",
    "2026-04-21": "61f90eaf46377d52d6d589ddee7ecf5cae887b4452d824db85830d27e39355ff",
    "2026-04-22": "39b24aa5f0eafe032df25f372c96a6740e6d6f8f270de4d3dbe8a9f764fce09b",
    "2026-04-23": "f7b5a668a493678d00376e0c224f50101a6a80fa0eba21c7318231da5b58302f",
    "2026-04-24": "f3e29d070b24c8032455d22dd55c69408ef4e27eea9bf852932f872fa7f5e9cb",
    "2026-05-04": "633bff73b7b769e76c5a06a409c9b8e29ac45dd9b54ad869c8c6e3c46a0d8026",
    "2026-05-05": "10acca2b94b9cd8809b6607543219c10c585cddf3408082b75a1a7fd6032ede2",
    "2026-05-06": "fb4cfed9bd31991280d65d9873b1b84711fd61c4fba03d850a92c52520b285c7",
    "2026-05-07": "1945d582503079293618036e86d6b5f8a78fa6d67b2daf8d4c4c63ce71d6f591",
    "2026-05-08": "6a7db32531b00174f03f055fa988ab2f74ac94cf072b37d3547dad82b3bef448",
}


def _digest(day, audit):
    """Pin all market file hashes and the exact clock used in execution, independent of local paths."""
    files = audit["files"]
    market = {f["file"]: f["sha256"] for f in files}
    if len(market) != len(files) or set(market) != {p.as_posix() for _, _, p in _hourly_files(day)}:
        raise ValueError(f"{day}: expected all fourteen market files exactly once")
    inputs = {"market": market, "clock": audit["aws"]["sha256"]}
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def load_day(root: Path, day: str):
    """Read the fixed regular session and retain coverage gaps in the audit. No network."""
    if day not in DAYS:
        raise ValueError("use April 20–24 or May 4–8, 2026")
    rows, states, prints, blocks, audit = _load_archive(Path(root) / DIRECTORY, day, _hourly_files(day))
    digest = _digest(day, audit)
    if digest != INPUT_SHA256[day]:
        raise ValueError(f"{day}: V13 market inputs or block times changed")
    audit.update(input_sha256=digest, regular_trades=_trade_times(day, prints))
    return rows, states, prints, blocks, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="Download missing public archives before auditing")
    args = parser.parse_args()
    if args.download:
        _download_archive(args.root / DIRECTORY, DAYS)
    for day in DAYS:
        audit = load_day(args.root, day)[-1]
        print(day, json.dumps({k: v for k, v in audit.items() if k not in ("aws", "files")}, allow_nan=False),
              flush=True)


if __name__ == "__main__":
    main()
