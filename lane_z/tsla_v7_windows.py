"""Two short, previously collected TSLA quote tapes for a separate BBO-only timing check."""

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from .data import BINANCE, HYPERLIQUID, US_PER_HOUR, US_PER_MS, read_quotes, sample_path
from .tsla_blocks import observed_blocks
from .tsla_cadence import ORDER_STRESS_MS
from .tsla_cryptohft import BN_SYMBOL, HL, HL_SYMBOLS, _trade_hour
from .tsla_events import HISTORY
from .tsla_execution import EXIT_RETRY_MS, SYMBOL
from .tsla_robustness import HOLD_MS
from .tsla_touch import touch_states
from .tsla_v5 import WAIT_MS
from .tsla_v5_data import file_hash, utc_bounds
from .tsla_v6_clock import aws_clock


# UTC warmup, exclusive decision stop, end of contiguous quote capture.
# The November 24 recorder stopped updating at 16:27:58 for over three minutes.
WINDOWS = {
    "2026-11-24": ("16:20:52", "16:27:14", "16:27:59"),
    "2026-11-25": ("17:51:54", "18:01:07", "18:01:51"),
}
CAPTURES = {
    "2026-11-24": ("agent-equity-fast-today/regular-02", "monotonic_followup"),
    "2026-11-25": ("equity-fast/2026-11-25-clock-checked", "clock_checked"),
}
HEADROOM = (HOLD_MS + EXIT_RETRY_MS + 2 * (ORDER_STRESS_MS + WAIT_MS)) * US_PER_MS


def _bounds(day):
    if day not in WINDOWS:
        raise ValueError("use a receipt-checked November TSLA capture")
    warm, stop, end = [int(datetime.fromisoformat(f"{day}T{s}").replace(tzinfo=UTC).timestamp()) * 1_000_000
                       for s in WINDOWS[day]]
    return warm, warm + HISTORY, stop, stop + HEADROOM, end


def _quotes(root, day, warm, stop, flat_by, end):
    folder, label = CAPTURES[day]
    report = Path(__file__).resolve().parents[1] / "results/follow-up" / f"hip3-regular-{day}.json"
    audit = json.loads(report.read_bytes())[label]["replay"]["quote_audit"]
    expected = {(r["exchange"], r["symbol"]): r["sha256"] for r in audit}
    rows, hashes, quality = {}, {}, {}
    for key in (*HL_SYMBOLS, BN_SYMBOL):
        symbol, exchange = (SYMBOL, BINANCE) if key == BN_SYMBOL else (key, HYPERLIQUID)
        path = sample_path(root / folder, day, symbol, exchange)
        digest = file_hash(path)
        if digest != expected[exchange, symbol]:
            raise ValueError(f"{day} {key}: quote file differs from the original capture")
        q = read_quotes(path, symbol, exchange)
        q = q[q["receive"] < end]
        until = flat_by if key in (SYMBOL, BN_SYMBOL) else stop
        if (len(q) < 2 or q["receive"][0] > warm or q["venue"][-1] < until
                or (q["venue"] > q["receive"]).any() or (np.diff(q["venue"]) < 0).any()):
            raise ValueError(f"{day} {key}: invalid or incomplete quote clocks")
        rows[key] = q
        hashes[path.name] = digest
        quality[key] = {
            "rows": len(q), "max_receipt_gap_ms": float(np.diff(q["receive"]).max() / US_PER_MS),
            "max_venue_gap_ms": float(np.diff(q["venue"]).max() / US_PER_MS),
            "stale_at_receipt": int(np.count_nonzero(q["receive"] - q["venue"] > 2_000 * US_PER_MS)),
        }
    return rows, hashes, quality


def window_data(root, aws_root, trade_root, day):
    """Match observed best quotes with independent execution-only trades and block times."""
    warm, start, stop, flat_by, end = _bounds(day)
    rows, hashes, quality = _quotes(root, day, warm, stop, flat_by, end)
    states = touch_states([], rows[SYMBOL])
    first, _ = utc_bounds(day)
    trades, trade_hashes = {}, {}
    for hour in range((warm - first) // US_PER_HOUR, (flat_by - first) // US_PER_HOUR + 1):
        path = trade_root / HL / day / f"{hour:02d}" / f"xyz:{SYMBOL}_trades.parquet"
        _trade_hour(path, first + hour * US_PER_HOUR, trades, ceil_receipts=True)
        trade_hashes[path.relative_to(trade_root).as_posix()] = file_hash(path)
    prints = sorted((t for t in trades.values() if states[0].venue <= t.venue <= flat_by),
                    key=lambda t: (t.venue, t.receipt))
    aws, audit = aws_clock(aws_root, day)
    if (not any(start <= t.venue < stop for t in prints)
            or not len(aws) or aws[0] > warm or aws[-1] < flat_by):
        raise ValueError(f"{day}: insufficient print or block coverage")
    blocks = np.union1d(observed_blocks(rows, prints), aws)
    source = {
        "execution_book": "bbo_only", "quote_sha256": hashes, "trade_sha256": trade_hashes,
        "clock_sources": "hyperliquid_bbo_target_prints_and_aws_fills", "aws": audit,
        "quotes": quality, "unique_trade_prints": len(prints),
        "utc_us": {"warm": warm, "start": start, "stop": stop, "flat_by": flat_by},
    }
    return (rows, states, prints, blocks, source), (warm, start, stop, flat_by)
