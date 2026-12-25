"""Model paper IOC execution at the next observed Hyperliquid block timestamp."""

import numpy as np

from .data import US_PER_HOUR, US_PER_MS, Book
from .model import Features
from .replay import Session
from .tsla_cryptohft import BN_SYMBOL, HL_SYMBOLS
from .tsla_depth import DepthReplay
from .tsla_events import MAX_AGE
from .tsla_execution import EXIT_RETRY_MS, SYMBOL
from .tsla_latency import LatencyReplay
from .tsla_robustness import CHECK_MS, HOLD_MS


def observed_blocks(rows, prints):
    """Union exchange clocks from Hyperliquid BBO changes and trades.

    Supply Tardis-style best quotes keyed by local symbol. Do not pass periodic
    snapshots as evidence of blocks. A quiet block can leave no timestamp on
    these feeds. This is a timing sensitivity, not a complete block history.
    """
    clocks = [rows[key]["venue"] for key in (*HL_SYMBOLS, "NVDA", "BTC", "ETH") if key in rows]
    clocks.append(np.fromiter((p.venue for p in prints), dtype=np.int64))
    return np.unique(np.concatenate(clocks))


class BlockReplay(LatencyReplay):
    """Wait for an observed exchange event after transport on both order legs.

    Match against the state after all updates at that timestamp. Decisions and
    limits use receipt time. This execution clock never supplies a signal.
    The fixed acknowledgment lag equals one transport delay, as in V1.
    """

    transport_ms = (500, 750)
    skip_blocks = 0

    def __init__(self, day, books, signals, stop, flat_by, execution, states, prints, *,
                 blocks, fixed_exit=False, max_wait_ms=500):
        if (execution.hold_ms != HOLD_MS or not isinstance(execution.delay_ms, (int, np.integer))
                or execution.delay_ms not in self.transport_ms):
            raise ValueError(f"use V1's 30 s hold and a transport delay from {self.transport_ms} ms")
        if not isinstance(max_wait_ms, (int, np.integer)) or max_wait_ms < 0:
            raise ValueError("use a nonnegative integer block wait limit")
        clock = np.asarray(blocks)
        if (clock.ndim != 1 or not clock.size or clock.dtype.kind not in "iu"
                or np.any(clock <= 0) or np.any(clock[1:] <= clock[:-1])):
            raise ValueError("need a strictly increasing positive block clock in microseconds")
        self.blocks = clock.astype(np.int64, copy=False)
        self.max_wait = int(max_wait_ms) * US_PER_MS
        self.delay = execution.delay_ms * US_PER_MS
        self.fixed_exit = fixed_exit
        self.leader = books[BN_SYMBOL]
        self.checks = np.arange(CHECK_MS, HOLD_MS + 1, CHECK_MS) * US_PER_MS

        # Use the same worst-case headroom for both exit variants. Never use
        # the realized wait to admit a decision near funding or a deadline.
        horizon = (HOLD_MS + EXIT_RETRY_MS) * US_PER_MS + 2 * (self.delay + self.max_wait)
        latest = signals.times + horizon
        mask = (latest <= states[-1].venue) & (signals.times // US_PER_HOUR == latest // US_PER_HOUR)
        if flat_by is not None:
            mask &= latest < flat_by
        self.selection = mask
        decisions = signals.times[mask]
        grid = self._grid(decisions, books[SYMBOL], stop + horizon)
        self.entries = np.searchsorted(grid, decisions)
        observed, valid = books[SYMBOL].asof(grid, MAX_AGE)
        midpoint = np.where(valid, (observed["bid"] + observed["ask"]) / 2, np.nan)
        empty = np.empty((len(grid), 0))
        tape = Session(day, SYMBOL, grid, stop, Features(empty, empty, midpoint, observed),
                       Book.executed(books[SYMBOL].rows))
        DepthReplay.__init__(self, tape, execution, states, prints)
        self.valid &= self.block_known

    def transport_us(self, sends):
        return self.delay

    def _arrival(self, sends):
        nominal = sends + self.transport_us(sends)
        positions = np.searchsorted(self.blocks, nominal) + self.skip_blocks
        block = self.blocks[np.minimum(positions, len(self.blocks) - 1)]
        known = ((nominal >= self.blocks[0]) & (positions < len(self.blocks))
                 & (block <= nominal + self.max_wait))
        # Keep a bounded timer for constructing the sparse grid. Missing
        # matches are invalid in the simulator, including a gap on an exit.
        return np.where(known, block, nominal + self.max_wait), known

    def arrival_times(self, grid):
        times, self.block_known = self._arrival(grid)
        self.wait_ms = np.where(self.block_known, (times - grid - self.transport_us(grid)) / US_PER_MS, np.nan)
        return times

    def _grid(self, decisions, target, sentinel):
        # Precompute each possible exit clock, including retries, without
        # selecting an exit based on future observations. A suppressed order
        # waits a round trip, while a sent order waits for its actual ack.
        fills, _ = self._arrival(decisions)
        cursor = np.unique((fills[:, None] + self.checks).ravel())
        deadline = cursor + EXIT_RETRY_MS * US_PER_MS
        rows = [decisions, np.array([sentinel], dtype=np.int64)]
        while cursor.size:
            rows.append(cursor)
            _, sent = target.asof(cursor, MAX_AGE)
            match, _ = self._arrival(cursor)
            cursor = np.where(sent, match + self.delay, cursor + 2 * self.delay)
            keep = cursor <= deadline
            cursor, deadline = cursor[keep], deadline[keep]
        return np.unique(np.concatenate(rows))

    def exit_send_index(self, index, side):
        if self.fixed_exit:
            return self.scheduled(self.arrival[index] + CHECK_MS * US_PER_MS)
        return super().exit_send_index(index, side)


class SweepReplay(BlockReplay):
    """Rerun the same rule with one symmetric delay on orders and acknowledgments.

    Only transport changes. The additional wait for an observed block, including
    on a retry, remains a property of the archived Hyperliquid clock.
    """

    transport_ms = (50, 100, 250, 500, 750)
