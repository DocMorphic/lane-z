"""Synthetic quote histories, clocks and pre-session schedule checks."""

import json
import unittest

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE, timestamp
from lane_z.tsla_v15_schedule import COST_BPS, EARLY, SECOND, SLOT_US, SLOTS, assessment, profile, schedule


START = timestamp("2026-09-01", 9, 35)
STOP = timestamp("2026-09-01", 15, 55)


def quotes(*observations):
    rows = [(START + t, START + receipt, 100 - width/2, 100 + width/2, 1, 1)
            for t, receipt, width in observations]
    return np.array(rows, dtype=QUOTE_DTYPE)


class ProfileTests(unittest.TestCase):
    def test_age_receipt_boundary_and_exact_cost(self):
        rows = quotes((0, 0, .016), (SECOND, SECOND + 1, .02),
                      (SLOT_US, SLOT_US, .04), (STOP - START, STOP - START, .04))
        p = profile(Book.observed(rows), START, STOP)
        self.assertAlmostEqual(COST_BPS, 1.6)
        self.assertEqual(p["checks"], 22800)
        # Second 1 still sees the initial quote. Second 3 sees an exactly 2s old quote.
        self.assertEqual(p["slots"][0], {"valid": 4, "wide": 2})
        self.assertEqual(p["slots"][1], {"valid": 3, "wide": 3})
        self.assertEqual(p["valid"], 7)
        self.assertEqual(p["wide"], 5)
        self.assertAlmostEqual(p["median_spread_bps"], 2)
        self.assertEqual(len(p["slots"]), 76)
        json.dumps(p, allow_nan=False)

    def test_no_usable_prices(self):
        rows = quotes((0, 0, .03), (SECOND, SECOND, -.04))
        rows["ask_size"][0] = 0
        p = profile(Book.observed(rows), START, STOP)
        self.assertEqual((p["valid"], p["wide"]), (0, 0))
        self.assertIsNone(p["median_spread_bps"])

    def test_reject_venue_clock_and_short_session(self):
        rows = quotes((0, 1000, .03))
        with self.assertRaises(ValueError):
            profile(Book.executed(rows), START, STOP)
        with self.assertRaises(ValueError):
            profile(Book.observed(rows), START, STOP - SECOND)


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.days = {d: {"slots": [{"valid": 300, "wide": 0} for _ in range(SLOTS)]} for d in EARLY}

    def test_pooled_counts_and_earliest_tie_break(self):
        self.assertEqual(schedule(self.days), list(range(19)))
        for d in EARLY:
            for i in range(18):
                self.days[d]["slots"][i]["wide"] = 20
            self.days[d]["slots"][18] = {"valid": 1, "wide": 1}
        self.days[EARLY[-1]]["slots"][-1]["wide"] = 5
        self.assertEqual(schedule(self.days), [*range(18), 75])

    def test_no_missing_or_later_training_dates(self):
        with self.assertRaises(ValueError):
            schedule({d: self.days[d] for d in EARLY[:-1]})
        with self.assertRaises(ValueError):
            schedule({**self.days, "2026-09-01": self.days[EARLY[0]]})

    def test_coverage_is_part_of_denominator(self):
        day = self.days[EARLY[0]]
        day["slots"][0] = {"wide": 57, "valid": 57}
        day["slots"][-1] = {"wide": 171, "valid": 171}
        result = assessment(day, list(range(19)))
        self.assertEqual(result["inside"], {"checks": 5700, "valid": 5457, "wide": 57, "rate": .01})
        self.assertEqual(result["outside"], {"checks": 17100, "valid": 16971, "wide": 171, "rate": .01})
        for invalid in (list(range(18)), [*range(18), 18, 18], [*range(18), 76]):
            with self.assertRaises(ValueError):
                assessment(day, invalid)
