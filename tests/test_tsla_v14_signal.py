"""Price gaps must survive two genuine updates using only delivered quotes."""

import unittest

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE
from lane_z.tsla_cryptohft import BN_SYMBOL
from lane_z.tsla_execution import SYMBOL
from lane_z.tsla_v8_feeds import FeedClock, Recording
from lane_z.tsla_v14_signal import normal, observed, setups


T = 1_800_000_000_000_000
U = 1_000_000
RATIO = 1.02


def quotes(length):
    q = np.ones(length, dtype=QUOTE_DTYPE)
    q["venue"] = q["receive"] = T + np.arange(length) * U
    q["bid"], q["ask"] = 99.99, 100.01
    return q


def tapes(*gaps):
    """Signed executable differences in bp, starting at second 304."""
    hl = quotes(304 + len(gaps))
    ref = hl.copy()
    for i, gap in enumerate(gaps, 304):
        if gap > 0:
            ref["bid"][i] = hl["ask"][i] * (1 + gap / 10_000)
            ref["ask"][i] = ref["bid"][i] + .02
        elif gap < 0:
            ref["ask"][i] = hl["bid"][i] * (1 + gap / 10_000)
            ref["bid"][i] = ref["ask"][i] - .02
    ref["bid"] *= RATIO
    ref["ask"] *= RATIO
    return hl, ref


def run(hl, ref, length=306):
    return setups(Book.observed(hl), Book.observed(ref), T, T + length * U)


class RatioTests(unittest.TestCase):
    def test_exact_history_and_minimum_pairs(self):
        ratios = np.arange(1., 309.)
        valid = np.ones(len(ratios), dtype=bool)
        valid[1:61] = False
        valid[300] = False
        median, count = normal(ratios, valid)
        self.assertTrue(np.all(np.isnan(median[:304])))
        self.assertEqual(list(count[304:307]), [240, 239, 240])
        self.assertEqual(median[304], np.median(ratios[:300][valid[:300]]))
        self.assertTrue(np.isnan(median[305]))
        self.assertEqual(median[306], np.median(ratios[2:302][valid[2:302]]))
        self.assertEqual(median[307], np.median(ratios[3:303][valid[3:303]]))

    def test_duplicate_ratios_leave_the_window_one_at_a_time(self):
        x = np.repeat([1., 2.], 300)
        levels, _ = normal(x, np.ones(len(x), dtype=bool))
        self.assertEqual(list(levels[453:456]), [1., 1.5, 2.])


class GapTests(unittest.TestCase):
    def test_entry_uses_adjusted_executable_prices_in_both_directions(self):
        for side in (-1, 1):
            (event,), counts = run(*tapes(9 * side, 8 * side))
            self.assertEqual((event.decision, event.side, event.pairs), (T + 305 * U, side, 300))
            self.assertAlmostEqual(event.ratio, RATIO)
            self.assertAlmostEqual(event.gap_bps, 8)
            self.assertAlmostEqual(event.previous_bps, 9)
            self.assertEqual(counts, dict(checks=306, paired=306, usable=2, wide=2, confirmed=1, signals=1))
            for gaps in ((7.999, 8), (9, 7.999), (8, -8)):
                self.assertFalse(run(*tapes(*(side * g for g in gaps)))[0])

    def test_same_quote_or_timestamp_cannot_confirm_on_either_venue(self):
        for index in (0, 1):
            for duplicate in (True, False):
                pair = list(tapes(8, 8))
                if duplicate:
                    pair[index]["venue"][-1] = pair[index]["venue"][-2]
                else:
                    pair[index] = pair[index][:-1]
                events, counts = run(*pair)
                self.assertEqual(counts["wide"], 2)
                self.assertEqual(counts["confirmed"], 0)
                self.assertFalse(events)

    def test_inclusive_ages_and_quote_quality(self):
        pair = tapes(12, 12)
        for q, age in zip(pair, (1_500_000, U), strict=True):
            q["venue"] -= age
        (signal,), _ = run(*pair)
        self.assertEqual((signal.hl_age_us, signal.ref_age_us), (1_500_000, U))
        for index in (0, 1):
            for field, delta in (("venue", -1), ("ask", .04), ("bid_size", -1), ("ask_size", -1)):
                changed = [q.copy() for q in pair]
                changed[index][field][-1] += delta
                self.assertFalse(run(*changed)[0])

    def test_prefix_and_original_receipt_cutoff(self):
        short = run(*tapes(8, 8))
        hl, ref = tapes(8, 8, *([-500] * 400))
        self.assertEqual(run(hl, ref), short)
        extended, _ = run(hl, ref, len(hl))
        self.assertEqual([s for s in extended if s.decision < T + 306 * U], short[0])
        for q in (hl, ref):
            q["receive"][305] += 1
            self.assertFalse(run(hl, ref)[0])
            q["receive"][305] -= 1

    def test_must_reset_below_threshold_and_wait_thirty_seconds(self):
        for gap, expected in ((2.8, [305]), (-2.8, [305]), (2.79, [305, 335])):
            pair = tapes(8, 8, gap, *([-9] * 40))
            events, _ = run(*pair, len(pair[0]))
            self.assertEqual([(s.decision - T) // U for s in events], expected)
        hl, ref = tapes(8, 8, 0, *([-9] * 40))
        ref["bid_size"][306] = 0
        self.assertEqual(len(run(hl, ref, len(hl))[0]), 1)


class DeliveryTests(unittest.TestCase):
    def test_bybit_proxy_starts_at_publication_and_keeps_engine_time(self):
        times = np.array([0, U, 2*U])
        clocks = {
            SYMBOL: FeedClock(times, times + 419_000, 419_000),
            BN_SYMBOL: FeedClock(times, times + [100_000, 200_000, 300_000], 156_000),
        }
        recording = Recording(2 * U, clocks, {})
        rows = {SYMBOL: quotes(2), BN_SYMBOL: quotes(2)}
        rows[SYMBOL]["receive"][1] += 600_000
        rows[BN_SYMBOL]["receive"] += [200_000, 50_000]
        original = {k: v.copy() for k, v in rows.items()}
        for bybit, expected in ((False, [200_000, 156_000]), (True, [356_000, 206_000])):
            hl, ref = observed(rows, recording, T, None, bybit=bybit, extra_us=500_000)
            np.testing.assert_array_equal(hl.clock - hl.rows["venue"], [419_000, 600_000])
            np.testing.assert_array_equal(ref.rows["venue"], original[BN_SYMBOL]["venue"])
            np.testing.assert_array_equal(ref.clock - ref.rows["venue"], np.array(expected) + 500_000)
        # Interpolate the trace at publications 0.20 s and 1.05 s into the clock cycle.
        _, trace = observed(rows, recording, T, 0, bybit=True)
        np.testing.assert_array_equal(trace.clock - trace.rows["venue"], [320_000, 255_000])
        for key in rows:
            np.testing.assert_array_equal(rows[key], original[key])
