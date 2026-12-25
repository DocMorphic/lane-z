"""Paper-only TSLA exit checks and receipt-driven recovery after a local quote outage."""

import numpy as np

from .data import US_PER_HOUR, US_PER_MS
from .tsla_blocks import BlockReplay
from .tsla_events import MAX_AGE, visible_mid
from .tsla_execution import EXIT_RETRY_MS
from .tsla_robustness import HOLD_MS
from .tsla_v4 import EXEC
from .tsla_v5 import WAIT_MS
from .tsla_v7 import TracedSweep
from .tsla_v8 import PathTiming


RECOVERY_MS = 30_000
HEADROOM_MS = HOLD_MS + RECOVERY_MS + 2 * (EXEC.delay_ms + WAIT_MS)


class V9Replay(TracedSweep):
    """Use a 500 ms acknowledgment after matching at the modeled outbound delay.

    V1 and fade can use the same extended recovery budget and headroom.
    Disable recovery for the original ten-second exit retry schedule.
    """

    def __init__(self, day, books, signals, stop, flat_by, execution, states, prints, *,
                 blocks, outbound_ms=None, skip_blocks=0, exit_rule="fade", recovery=True, timing=None):
        if execution != EXEC:
            raise ValueError("use V1 execution costs, 30 s hold and 500 ms acknowledgment")
        if timing is None:
            if not isinstance(outbound_ms, (int, np.integer)) or outbound_ms not in (250, 500):
                raise ValueError("expected 250 or 500 ms outbound transport")
        elif (outbound_ms is not None or not isinstance(timing, PathTiming) or exit_rule != "v1"
              or not np.all((timing.timings["half"] > 0) & (timing.timings["half"] <= EXEC.delay_ms * US_PER_MS))):
            raise ValueError("the V8 route comparison requires V1 and the archived half round trip")
        self.timing = timing
        if not isinstance(skip_blocks, (int, np.integer)) or skip_blocks not in (0, 1):
            raise ValueError("expected zero or one extra block")
        if exit_rule not in ("v1", "fade") or not isinstance(recovery, bool):
            raise ValueError("use v1 or fade and an explicit boolean recovery choice")
        self.outbound_ms = int(outbound_ms) if timing is None else None
        self.skip_blocks = int(skip_blocks)
        self.exit_rule = exit_rule
        self.recovery = recovery
        super().__init__(day, books, signals, stop, flat_by, execution, states, prints,
                         blocks=blocks, max_wait_ms=WAIT_MS)
        if recovery:
            self.exit_retry_ms = RECOVERY_MS
            # Filter the original selection before any policy can submit. Use
            # worst-case delays even when a particular order could arrive sooner.
            latest = signals.times + HEADROOM_MS * US_PER_MS
            allowed = (latest <= states[-1].venue) & (signals.times // US_PER_HOUR == latest // US_PER_HOUR)
            if flat_by is not None:
                allowed &= latest < flat_by
            self.entries = self.entries[allowed[self.selection]]
            self.selection &= allowed

    def transport_us(self, sends):
        if self.timing is not None:
            return self.timing.delay(sends, "half")
        return self.outbound_ms * US_PER_MS

    def _next(self, sends, matches, sent):
        # A suppressed close has no order outstanding. Wait for the next
        # fresh receipt. A submitted order, even a miss, must await its ACK.
        next_receipt = self.fresh_receipts[np.searchsorted(self.fresh_receipts, sends, side="right")]
        return np.where(sent, matches + self.delay, next_receipt)

    def _grid(self, decisions, target, sentinel):
        if self.exit_rule == "v1":
            self.checks = self.checks[[0, -1]]
        if not self.recovery:
            return BlockReplay._grid(self, decisions, target, sentinel)

        # Coalesce simultaneous deliveries before deciding if a quote is
        # usable. Only the time of a fresh update can wake a waiting close.
        updates = np.unique(target.clock)
        _, fresh = target.asof(updates, MAX_AGE)
        self.fresh_receipts = np.r_[updates[fresh], np.iinfo(np.int64).max]
        sentinel += (RECOVERY_MS - EXIT_RETRY_MS) * US_PER_MS
        fills, _ = self._arrival(decisions)
        cursor = np.unique((fills[:, None] + self.checks).ravel())
        deadline = cursor + RECOVERY_MS * US_PER_MS
        rows = [decisions, np.array([sentinel], dtype=np.int64)]
        while cursor.size:
            rows.append(cursor)
            _, sent = target.asof(cursor, MAX_AGE)
            match, _ = self._arrival(cursor)
            nxt = self._next(cursor, match, sent)
            keep = nxt <= deadline
            # Retry sequences converge at common blocks and fresh receipts.
            # Build the union of possible timers. Each order still enforces
            # its own deadline at replay time.
            cursor, indices = np.unique(nxt[keep], return_inverse=True)
            longest = np.zeros_like(cursor)
            np.maximum.at(longest, indices, deadline[keep])
            deadline = longest
        return np.unique(np.concatenate(rows))

    def exit_send_index(self, index, side):
        if self.exit_rule == "v1":
            return super().exit_send_index(index, side)
        fill = self.arrival[index]
        previous = visible_mid(self.leader, np.array([fill]))[0]
        for offset in self.checks[:-1]:
            current = visible_mid(self.leader, np.array([fill + offset]))[0]
            # Holding another five seconds requires a strictly favorable move
            # since the preceding checkpoint and two fresh Binance endpoints.
            if not (side * (current - previous) > 0):
                return self.scheduled(fill + offset)
            previous = current
        return self.scheduled(fill + self.checks[-1])

    def exit_attempts(self, first_exit):
        if not self.recovery:
            yield from super().exit_attempts(first_exit)
            return
        grid = self.session.grid
        deadline = grid[first_exit] + self.exit_retry_ms * US_PER_MS
        cursor = first_exit
        while True:
            yield cursor
            sent = np.isfinite(self.session.features.mid[cursor])
            nxt = self._next(grid[cursor], self.arrival[cursor], sent)
            if nxt > deadline:
                return
            cursor = self.scheduled(nxt)
