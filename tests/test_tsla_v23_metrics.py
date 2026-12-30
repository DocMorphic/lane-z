"""Synthetic full, short and constant calibration checks on unfiltered proposals."""

import json
import unittest

from lane_z.tsla_v23_metrics import metrics


BASE = [.5, .5, 1.]


def row(opened, net, forecast, keep=False, short_keep=False):
    return [1000, 1, 200., opened, net / 1000, net, forecast, (1., 1., 0.), keep, short_keep]


class ProposalMetricsTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row(0, 0., [0., 1., 100.], short_keep=True),
                     row(1, 0., [.5, .5, 0.]),
                     row(1, -2., [1., .5, -1.], short_keep=True),
                     row(1, 4., [1., 1., 3.], keep=True)]

    def test_compare_all_five_errors_with_training_and_short(self):
        report = metrics(self.rows, BASE)
        json.dumps(report, allow_nan=False)
        self.assertTrue(report["forecast_pass"])
        for key, model, short, constant in (
                ("open_brier", 1/16, .25, .25),
                ("conditional_win_brier", 1/6, 2/3, .25),
                ("joint_brier", .3125/4, .75, .1875),
                ("conditional_net_mse", 2/3, 20/3, 19/3),
                ("expected_net_mse", .5, 5., 4.75)):
            self.assertEqual(report["errors"][key], dict(model=model, short=short, constant=constant,
                                                        beats_short=True, beats_constant=True, improved=True))

    def test_vetoes_kept_in_calibration_and_cash(self):
        report = metrics(self.rows, BASE)
        overall = report["all"]
        self.assertEqual((overall["proposals"], overall["openings"], overall["wins"]), (4, 3, 1))
        self.assertEqual(overall["net_usd"], .002)
        self.assertEqual(overall["observed_conditional_win"], 1/3)
        self.assertEqual(overall["observed_joint"], .25)
        self.assertEqual(overall["predicted_joint"], 1.75/4)
        self.assertEqual(overall["predicted_conditional_net_bps"], 2/3)
        self.assertEqual(overall["predicted_expected_net_bps"], .5)
        self.assertEqual(report["acceptance"], .25)
        self.assertEqual(report["short_acceptance"], .5)
        self.assertEqual(report["by_primary"]["veto"]["net_usd"], -.002)
        self.assertEqual(report["by_short"]["veto"]["net_usd"], .004)
        self.assertEqual(report["by_primary"]["accept"], report["top_decile"])

    def test_joint_or_net_tie_is_not_an_improvement(self):
        for index in (1, 2):
            for r in self.rows:
                r[7] = list(r[6])
                r[7][index] = 0.
            result = metrics(self.rows, BASE)
            self.assertFalse(result["forecast_pass"])
            key = "joint_brier" if index == 2 else "expected_net_mse"
            self.assertFalse(result["errors"][key]["beats_short"])

    def test_no_openings_and_empty(self):
        for rows in ([], self.rows[:1]):
            result = metrics(rows, BASE)
            json.dumps(result, allow_nan=False)
            self.assertIsNone(result["errors"]["conditional_win_brier"]["model"])
            self.assertFalse(result["errors"]["conditional_net_mse"]["improved"])
            self.assertIsNone(result["all"]["observed_conditional_win"])
            self.assertEqual(result["all"]["wins"], 0)
        empty = metrics([], BASE)
        self.assertFalse(empty["forecast_pass"])
        self.assertIsNone(empty["acceptance"])
        self.assertIsNone(empty["errors"]["joint_brier"]["constant"])
        self.assertEqual(metrics(self.rows[:1], BASE)["all"]["observed_joint"], 0.)

    def test_reject_inconsistent_proposals(self):
        for i, bad in ((3, 2), (4, float("nan")), (5, 1.), (6, [0., 2., 1.]),
                       (7, [0., .1, float("inf")]), (8, -1)):
            entry = self.rows[0].copy()
            entry[i] = bad
            with self.assertRaises(ValueError):
                metrics([entry], BASE)
        with self.assertRaises(ValueError):
            metrics([row(0, 1., BASE)], BASE)


if __name__ == "__main__":
    unittest.main()
