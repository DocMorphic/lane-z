"""V21 calibration includes an unchanged outcome for every rejected opening."""

import json
import unittest

from lane_z.tsla_v21_metrics import metrics


BASE = [.5, 2., 1.]


def opening(forecast, lots, cost, passive):
    return dict(forecast=forecast, forced_lots=lots, cost_bps=cost, passive_bps=passive,
                forced_cost_usd=cost / 100, passive_net_usd=passive / 100)


class MetricsTests(unittest.TestCase):
    def test_signed_and_mixed_exits_preserve_rejections(self):
        rows = [opening((.25, 4., 1.), 0, 0., 2.),     # tie veto
                opening([.75, -2., 0.], 2, -3., 1.),  # profitable forced portion
                opening((.5, 4., 1.), 1, 5., 0.)]
        result = metrics(rows, BASE)
        json.dumps(result, allow_nan=False)
        group = result["all"]
        self.assertEqual((group["openings"], group["forced_openings"]), (3, 2))
        self.assertEqual(group["predicted_probability"], .5)
        self.assertEqual(group["observed_probability"], 2 / 3)
        self.assertEqual(group["predicted_conditional_cost_bps"], 1.)
        self.assertEqual(group["observed_conditional_cost_bps"], 1.)
        self.assertEqual(group["predicted_expected_cost_bps"], .5)
        self.assertEqual(group["observed_cost_bps"], 2 / 3)
        self.assertEqual(group["predicted_passive_bps"], 2 / 3)
        self.assertEqual(group["observed_passive_bps"], 1.)
        self.assertAlmostEqual(group["net_usd"], .01)
        self.assertEqual(result["by_probability"]["low"]["openings"], 1)
        self.assertEqual(result["by_probability"]["high"]["openings"], 2)
        self.assertEqual(result["by_primary"]["accept"]["net_usd"], .04)
        self.assertEqual(result["by_primary"]["veto"]["openings"], 2)
        errors = result["errors"]
        self.assertEqual(errors["brier"], dict(model=.125, constant=.25, improved=True))
        self.assertEqual(errors["conditional_cost_mse"], dict(model=1., constant=17., improved=True))
        self.assertEqual(errors["expected_cost_mse"], dict(model=12.25 / 3, constant=11., improved=True))
        self.assertTrue(result["all_improved"])

    def test_empty_and_no_affected_orders(self):
        for rows in ([], [opening((.1, 1., 0.), 0, 0., 1.)]):
            result = metrics(rows, BASE)
            json.dumps(result, allow_nan=False)
            self.assertIsNone(result["all"]["predicted_conditional_cost_bps"])
            self.assertEqual(result["errors"]["conditional_cost_mse"],
                             dict(model=None, constant=None, improved=False))
            self.assertIsNone(result["by_probability"]["high"]["predicted_probability"])
            self.assertFalse(result["all_improved"])
        self.assertIsNone(metrics([], BASE)["errors"]["brier"]["model"])

    def test_no_credit_for_ties_or_higher_error(self):
        result = metrics([opening((.5, 6., 1.), 1, 2., 0.)], BASE)
        self.assertFalse(result["errors"]["brier"]["improved"])
        self.assertFalse(result["errors"]["conditional_cost_mse"]["improved"])
        self.assertFalse(result["all_improved"])

    def test_reject_bad_scores(self):
        for row in (opening(BASE, 0, 1., 0.), opening(BASE, -1, 0., 0.),
                    opening([1.1, 1., 1.], 1, 0., 0.), opening(BASE, 1, float("nan"), 0.)):
            with self.assertRaises(ValueError):
                metrics([row], BASE)


if __name__ == "__main__":
    unittest.main()
