"""Detect one-sided Binance trading bursts on receipt time, then inspect the local book."""

from dataclasses import dataclass

import numpy as np

from .data import BPS, US_PER_MS
from .model import delta_bps
from .replay import ENTRY_LIMIT_BPS, SPREAD_CAP_BPS
from .tsla_cadence import CADENCE_MS, LEADER_AGE_MS
from .tsla_events import HISTORY, MAX_AGE, Signals, visible_mid
from .tsla_v4 import EXEC
from .tsla_v6_features import _basis, _imbalance, _observed, _spread


STEP = CADENCE_MS * US_PER_MS
BURST = 250 * US_PER_MS
QUEUE = 500 * US_PER_MS
COOLDOWN = 1_000 * US_PER_MS
MIN_TRADES = 3
MIN_VOLUME = 1_000
MIN_MULTIPLE = 4
MIN_SHARE = .8
EARLY_BPS = 1.
HL_AGE = 750 * US_PER_MS
LEADER_AGE = LEADER_AGE_MS * US_PER_MS
FEATURES = (
    "log_volume", "log_count", "log_intensity", "dominant_share", "signed_flow_prior_1s",
    "binance_250ms_bps", "binance_1s_bps", "hl_1s_bps", "basis_bps", "basis_missing",
    "binance_imbalance", "hl_imbalance", "trade_age_ms", "binance_age_ms", "hl_age_ms",
    "hl_spread_bps", "log_displayed_usd", "reprice_bps", "retained_size", "incomplete_book_history",
)


@dataclass(frozen=True)
class Bursts:
    signals: Signals
    matrix: np.ndarray
    early: np.ndarray


def _bounds(clock, times, width):
    return np.searchsorted(clock, times - width, side="right"), np.searchsorted(clock, times, side="right")


def _starts(times):
    """Apply cooldown before looking at execution, model predictions or liquidity."""
    keep = []
    next_time = -1
    for i, t in enumerate(times):
        if t >= next_time:
            keep.append(i)
            next_time = t + COOLDOWN
    return np.asarray(keep, dtype=np.int64)


def liquidity(book, times, side):
    """Compare the entry touch to all locally visible states over the prior half second."""
    if not np.array_equal(book.clock, book.rows["receive"]):
        raise ValueError("liquidity decisions require the receipt clock")
    q = book.rows[np.r_[book.clock[1:] != book.clock[:-1], True]]
    begin, stop = _bounds(q["receive"], times, QUEUE)
    complete = np.zeros(len(times), dtype=bool)
    worse, retained, dollars = np.zeros((3, len(times)))
    for i, (t, sign, lo, hi) in enumerate(zip(times, side, begin, stop, strict=True)):
        if not lo or lo > hi:
            continue
        chunk = q[lo - 1:hi]
        if (t - QUEUE - chunk["venue"][0] > MAX_AGE or t - chunk["venue"][-1] > HL_AGE
                or np.any(chunk["receive"][1:] - chunk["venue"][:-1] > MAX_AGE)
                or np.any(chunk["ask"] <= chunk["bid"])
                or any(np.any(~np.isfinite(chunk[f]) | (chunk[f] <= 0))
                       for f in ("bid", "ask", "bid_size", "ask_size"))):
            continue
        key = "ask" if sign > 0 else "bid"
        prices, sizes = chunk[key], chunk[key + "_size"]
        best = prices.min() if sign > 0 else prices.max()
        worse[i] = int(sign) * BPS * (prices[-1] / best - 1)
        retained[i] = sizes[-1] / max(sizes[prices == prices[-1]])
        dollars[i] = prices[-1] * sizes[-1]
        complete[i] = True
    liquid = complete & (dollars >= EXEC.notional_usd) & (worse <= ENTRY_LIMIT_BPS + 1e-9) & (retained > .5)
    return liquid, (np.log1p(dollars), worse, retained, ~complete)


def detect(books, trades, warm, start, stop):
    """Poll only bins with new executions. All volume intervals are left-open and right-closed."""
    target, leader = _observed(books)
    clock = trades["receive"]
    if (not len(clock) or np.any(np.diff(clock) < 0) or np.any(clock < trades["venue"])
            or np.any(np.diff(trades["venue"]) < 0) or not np.isin(trades["side"], (-1, 1)).all()):
        raise ValueError("use validated, ordered Binance trades and receipt clocks")
    polls = np.unique(start + ((clock - start + STEP - 1) // STEP) * STEP)
    polls = polls[(polls >= max(start, warm + HISTORY + BURST)) & (polls < stop)]
    lo, hi = _bounds(clock, polls, BURST)
    base = np.searchsorted(clock, polls - BURST - HISTORY, side="right")
    notional = trades["price"] * trades["size"]
    gross = np.r_[0., np.cumsum(notional)]
    signed = np.r_[0., np.cumsum(notional * trades["side"])]
    volume = gross[hi] - gross[lo]
    net = signed[hi] - signed[lo]
    typical = (gross[lo] - gross[base]) * (BURST / HISTORY)
    share = .5 + .5 * np.abs(net) / np.maximum(volume, 1e-10)
    latest = trades["venue"][hi - 1]
    active = ((hi - lo >= MIN_TRADES) & (volume >= MIN_VOLUME) & (volume >= MIN_MULTIPLE * typical)
              & (share >= MIN_SHARE) & (polls - latest <= LEADER_AGE)
              & (polls - trades["venue"][lo] <= QUEUE))
    idx = np.flatnonzero(active)
    times = polls[idx]
    bn, fresh = leader.asof(times, LEADER_AGE)
    hl, valid = target.asof(times, HL_AGE)
    previous = visible_mid(leader, times - BURST)
    bn_1s = visible_mid(leader, times - COOLDOWN)
    hl_1s = visible_mid(target, times - COOLDOWN)
    usable = np.flatnonzero(fresh & valid & (_spread(hl) <= SPREAD_CAP_BPS + 1e-9)
                            & np.isfinite(previous) & np.isfinite(bn_1s) & np.isfinite(hl_1s))
    use = usable[_starts(times[usable])]
    ids = idx[use]
    times = polls[ids]
    side = np.sign(net[ids]).astype(np.int8)
    bn, hl = bn[use], hl[use]
    bn_mid = (bn["bid"] + bn["ask"]) / 2
    hl_mid = (hl["bid"] + hl["ask"]) / 2
    move = delta_bps(bn_mid, previous[use])
    basis = _basis(target, leader, times)
    leading = lo[ids]
    prior = np.searchsorted(clock, times - BURST - COOLDOWN, side="right")
    past_flow = (signed[leading] - signed[prior]) / np.maximum(1., gross[leading] - gross[prior])
    liquid, queue = liquidity(target, times, side)
    x = np.column_stack((
        np.log1p(volume[ids]), np.log1p(hi[ids] - leading), np.log1p(volume[ids] / np.maximum(typical[ids], 1)),
        share[ids], side * past_flow, side * move, side * delta_bps(bn_mid, bn_1s[use]),
        side * delta_bps(hl_mid, hl_1s[use]), side * np.nan_to_num(basis, nan=0.), ~np.isfinite(basis),
        side * _imbalance(bn), side * _imbalance(hl), (times - latest[ids]) / US_PER_MS,
        (times - bn["venue"]) / US_PER_MS, (times - hl["venue"]) / US_PER_MS, _spread(hl), *queue,
    ))
    if x.shape != (len(times), len(FEATURES)) or not np.isfinite(x).all():
        raise ValueError("invalid burst features")
    signals = Signals(times, side, np.zeros(len(times)), liquid, len(polls), len(usable))
    return Bursts(signals, x, np.abs(move) <= EARLY_BPS + 1e-9)
