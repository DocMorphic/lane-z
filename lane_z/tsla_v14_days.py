"""Fixed Bybit and Binance comparison calendars and auditable TSLA data sources."""

import argparse
from pathlib import Path

import numpy as np

from .data import read_quotes, sample_path
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_execution import SYMBOL
from .tsla_touch import touch_states
from .tsla_v5_data import file_hash
from .tsla_v6 import REPORTS
from .tsla_v10_days import _download_archive, _hourly_files, _load_archive
from .tsla_v11 import frozen, inputs
from .tsla_v11_december import WEEKS, load_day as december
from .tsla_v11_fills import REFERENCES
from .tsla_v13 import PRIOR, save
from .tsla_v13_days import _digest
from .tsla_v14_bybit import DIRECTORY as BYBIT_DIR, load as bybit


DIRECTORY = Path("tsla-next/v14/days")
RESERVED = {
    "apr27": tuple(f"2026-04-{i}" for i in range(27, 31)) + ("2026-05-01",),
    "jun01": tuple(f"2026-06-0{i}" for i in range(1, 6)),
}
WEEKLY = {**dict(zip(REFERENCES, WEEKS, strict=True)), **RESERVED}
FINE = {"fine_binance": TARDIS_CHECK, "fine_bybit": TARDIS_CHECK}
GROUPS = {**WEEKLY, **FINE}
BYBIT = (*RESERVED, "fine_bybit")
OVERLAP = ("2026-05-01", "2026-06-01", "2026-12-01")
MANIFEST = REPORTS / "tsla-v14-inputs.json"
DIGEST = "0265ab2d196417f6036a6dd2b231ce10792e252a2e53c052e1e4444d5e3c2fa1"


def manifest(root):
    """Fingerprint new weekly market files, the block clock and auxiliary price files."""
    result = {"weekly": {}, "bybit": {}, "execution_only": {}}
    for day in sum(RESERVED.values(), ()):
        audit = _load_archive(root / DIRECTORY, day, _hourly_files(day))[-1]
        result["weekly"][day] = _digest(day, audit)
    for day in (*result["weekly"], *TARDIS_CHECK):
        result["bybit"][day] = file_hash(root / BYBIT_DIR / f"{day}_TSLAUSDT_ob200.data.zip")
    for day in OVERLAP:
        result["execution_only"][day] = file_hash(sample_path(root / "tardis", day, SYMBOL))
    return result


def load_day(root, group, day, capture):
    if day not in GROUPS[group]:
        raise ValueError("unexpected group or date")
    pins = frozen(MANIFEST, DIGEST)
    if group in RESERVED:
        data = _load_archive(root / DIRECTORY, day, _hourly_files(day))
        if _digest(day, data[-1]) != pins["weekly"][day]:
            raise ValueError("weekly Hyperliquid inputs changed")
    else:
        if group in FINE:
            data, _ = inputs(root, day, capture)
            previous = frozen(REPORTS / "tsla-v11-regular.json", PRIOR["regular"])
        else:
            data = december(root, day)
            previous = frozen(REPORTS / f"tsla-v11-v1-{group}.json", REFERENCES[group])
        if previous["by_day"][day]["inputs"] != data[-1] or previous["recording"] != capture.audit:
            raise ValueError("market archive or feed recording changed")
    rows, states, prints, blocks, audit = data
    # Retain exactly one reference, even if the fine control loader validated other files.
    ref = rows.get(BN_SYMBOL)
    if group in BYBIT:
        ref, info = bybit(root, day)
        if info["sha256"] != pins["bybit"][day]:
            raise ValueError("Bybit quotes changed")
        audit["bybit"] = info
    _, start, stop, _ = window_bounds(day, "regular")
    if (ref is None or ref["receive"][0] > start or ref["receive"][-1] < stop
            or np.any(np.diff(ref["receive"]) < 0) or np.any(ref["receive"] < ref["venue"])):
        raise ValueError("invalid or incomplete reference clock")
    rows = {SYMBOL: rows[SYMBOL], BN_SYMBOL: ref}
    alternate = None
    if group in WEEKLY and day in OVERLAP:
        path = sample_path(root / "tardis", day, SYMBOL)
        digest = file_hash(path)
        if digest != pins["execution_only"][day]:
            raise ValueError("finer execution tape changed")
        quotes = read_quotes(path, SYMBOL)
        times = quotes["venue"]
        quotes = quotes[(times >= start - 10_000_000) & (times <= stop + 70_000_000)]
        alternate = touch_states(states, quotes)
        audit["finer"] = {"sha256": digest, "original_states": len(states), "merged_states": len(alternate),
                          "unknown_states": sum(not s.bids or not s.asks for s in alternate)}
    return rows, states, prints, blocks, audit, alternate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="download missing new public archives")
    parser.add_argument("--manifest", type=Path, help="write the input digests to an unused path")
    args = parser.parse_args()
    if args.download:
        days = sum(RESERVED.values(), ())
        _download_archive(args.root / DIRECTORY, days)
        for day in (*days, *TARDIS_CHECK):
            bybit(args.root, day, download=True)
    observed = manifest(args.root)
    if args.manifest:
        print(save(args.manifest, observed))
    elif observed != frozen(MANIFEST, DIGEST):
        raise ValueError("V14 file hashes changed")
    else:
        print("Verified V14 archive hashes")


if __name__ == "__main__":
    main()
