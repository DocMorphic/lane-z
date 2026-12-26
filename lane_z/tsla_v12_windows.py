"""Additional TSLA paper windows on public monthly archives. Downloads require --download."""

import argparse
import gzip
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

import numpy as np

from .data import BINANCE, DATA_ROOT, HYPERLIQUID, US_PER_HOUR, fetch, timestamp
from .tsla_blocks import observed_blocks
from .tsla_cadence import TARDIS_CHECK, tardis_inputs, window_bounds
from .tsla_cryptohft import HL_SYMBOLS
from .tsla_execution import SYMBOL
from .tsla_v5_data import utc_bounds
from .tsla_v6 import REPORTS
from .tsla_v6_clock import _download_day, aws_clock
from .tsla_v9_windows import V6_SHA256
from .tsla_v10_windows import _window


DAYS = ("2026-08-01", "2026-09-01", "2026-10-01", "2026-11-01", "2026-12-01")
DIRECTORY = Path("tsla-next/v12/aws")
WEEKEND_SHA256 = {
    "2026-08-01": "783cc1c55fb7405d09f3165c260a91a224f85f3cb5b857162e4f85eb2eac01ab",
    "2026-11-01": "6ced1bf90dda8a6d63b4bd5e8cc0f0cb781d7d503305dba5a8813deab7c08611",
}
CLOCK_SHA256 = {
    ("2026-08-01", "weekend"): "37288a24a97005e6f9d9f6b232ea7d3fd7c2d14a0b675c40e062aa028fccdbcb",
    ("2026-09-01", "pre"): "d72a4658fc70d54412de6450636844b774ab3e038c70c44a7370d95c3fd70425",
    ("2026-09-01", "post"): "2e57b23587b54144ae5cd3a2eb85247fb29603c3d80a7b18bd8800f420165cf1",
    ("2026-10-01", "pre"): "a2cb70b4fb43b3bdf2c16d1f7676a536de705754f702f477df4d962778683c4d",
    ("2026-10-01", "post"): "77d20aed3104620c5885a7b4c3cdf495cefdd7ce5795d00793aec69f401cc78f",
    ("2026-11-01", "weekend"): "7a087503355e71fb31c3e40f9b2fae2961e275c38e0eb75caac784637b0f49b0",
    ("2026-12-01", "pre"): "454a41254f4b3c3f4c4801f19e989a32b4b236a20d1c48e8c0c312406b9875e8",
    ("2026-12-01", "post"): "c8bc6b5fcf0545fe145a4d3b9cb3e1e83e4636d5a0564b051bb3f29b55e51e6d",
}


def _market(root, days):
    """Fetch missing public first-of-month samples only. Never replace a recorded tape."""
    fetch(root / "tardis", days, tuple((s, HYPERLIQUID) for s in HL_SYMBOLS) + ((SYMBOL, BINANCE),))
    tasks = []
    for day in days:
        for kind in ("incremental_book_L2", "book_snapshot_5", "trades"):
            path = root / "tsla-depth" / f"{day}-XYZ-TSLA-{kind}.csv.gz"
            if not path.exists():
                url = f"{DATA_ROOT}/{HYPERLIQUID}/{kind}/{day.replace('-', '/')}/XYZ-TSLA.csv.gz"
                tasks.append((url, path))

    def download_one(task):
        url, path = task
        path.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(url, timeout=90) as reply:
            if reply.status != 200:
                raise ValueError(f"{path.name}: incomplete download")
            raw = reply.read(64 * 1024 * 1024 + 1)
        if len(raw) > 64 * 1024 * 1024 or not raw.startswith(b"\x1f\x8b"):
            raise ValueError(f"{path.name}: expected a gzip file below 64 MiB")
        with gzip.open(io.BytesIO(raw)) as stream:
            while stream.read(1024 * 1024):
                pass
        with path.open("xb") as stream:
            stream.write(raw)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(download_one, tasks))


def windows(day):
    if day not in DAYS:
        raise ValueError("use August through December 1, 2026")
    return ("pre", "post") if day in TARDIS_CHECK else ("weekend",)


def bounds(day, name):
    """Fixed New York windows. Start and stop are decision limits, flat_by is exclusive."""
    if name not in windows(day):
        raise ValueError("unexpected date/window pair")
    if name == "weekend":
        warm, start, stop, _ = window_bounds(day, "regular")
    else:
        first, last = (4, 7) if name == "pre" else (18, 18)
        warm = timestamp(day, first, 0)
        start = timestamp(day, first, 1)
        stop = timestamp(day, last, 59)
    return warm, start, stop, stop


def _clock(root, day, name):
    warm, _, stop, _ = bounds(day, name)
    folder = root / DIRECTORY
    if name == "weekend":
        return folder, None
    base = utc_bounds(day)[0]
    hours = {(u - base) // US_PER_HOUR: u for u in range(warm, stop, US_PER_HOUR)}
    return folder / name, hours


def download(root):
    """Fetch missing public first-of-month samples and only the required AWS clock columns."""
    def clocks(pair):
        day, name = pair
        folder, hours = _clock(root, day, name)
        folder.mkdir(parents=True, exist_ok=True)
        _download_day(folder, day, hours=hours)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(clocks, ((d, name) for d in DAYS for name in windows(d))))
    _market(root, DAYS)


def _sources(day, audit):
    hashes = {f["file"]: f["sha256"] for f in audit["files"]}
    if len(hashes) != 8 or len(hashes) != len(audit["files"]):
        raise ValueError(f"{day}: expected eight distinct daily market files")
    if day in TARDIS_CHECK:
        raw = (REPORTS / "tsla-v6-check.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != V6_SHA256 or json.loads(raw)["by_day"][day]["sha256"] != hashes:
            raise ValueError(f"{day}: V6 market files changed")
        return {"sha256": hashes, "v6_sha256": V6_SHA256}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    if digest != WEEKEND_SHA256[day]:
        raise ValueError(f"{day}: weekend market files changed")
    return {"sha256": hashes, "weekend_files_sha256": digest}


def _verified_clock(root, day, name):
    folder, hours = _clock(root, day, name)
    ticks, audit = aws_clock(folder, day, hours=hours)
    if audit["sha256"] != CLOCK_SHA256[day, name]:
        raise ValueError(f"{day} {name}: unexpected AWS clock digest")
    return ticks, audit


def load_windows(root: Path, day: str):
    """Keep decisions separate from the full exchange-time execution evidence."""
    clocks = {name: _verified_clock(root, day, name) for name in windows(day)}
    rows, depth, prints, audit = tardis_inputs(root, day)
    source = _sources(day, audit)
    begin, end = utc_bounds(day)
    if (any(np.any(q["receive"] < begin) or np.any(q["receive"] >= end) for q in rows.values())
            or any(not begin <= p.receipt < end for tape in (depth, prints) for p in tape)):
        raise ValueError(f"{day}: unexpected UTC receipt date")
    # Include first exchange-time events beyond the decision window, even
    # when archived receipt latency would truncate a local quote stream.
    observed = observed_blocks(rows, prints)
    return {name: _window(day, name, rows, depth, prints, observed, clock, source, limits=bounds(day, name))
            for name, clock in clocks.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="fetch missing public samples and AWS clock columns")
    args = parser.parse_args()
    if args.download:
        download(args.root)
    for day in DAYS:
        for name, (data, _) in load_windows(args.root, day).items():
            audit = data[-1]
            print(day, name, audit["decision_window_prints"], "trades,", audit["book_updates"], "book updates,",
                  audit["combined_gaps_over_500ms"], "gaps >500ms,", audit["max_block_gap_ms"],
                  "ms max gap", flush=True)


if __name__ == "__main__":
    main()
