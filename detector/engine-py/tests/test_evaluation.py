import unittest

from eval.run_benchmark import benign_seeds, confusion, summarize, wilson


class EvaluationTests(unittest.TestCase):
    def row(self, kind, alert=False, changed=0, **extra):
        return {
            "kind": kind, "alert": alert, "changed_responses": changed,
            "status": "drift" if alert else "no_drift",
            "n": 50, "detector": "semdrift", "category": "unit_scale",
            "stratum": "subtle", **extra,
        }

    def test_confusion_counts_exposure_and_does_not_invent_precision(self):
        positives = [self.row("fault", changed=1), self.row("fault", changed=0)]
        result = confusion(positives, [self.row("benign")])
        self.assertEqual((result["tp"], result["fn"], result["tn"], result["unexposed"]), (0, 1, 1, 1))
        self.assertIsNone(result["precision"])
        self.assertEqual(result["f1"], 0)
        positives[0]["alert"] = True
        result = confusion(positives, [self.row("benign", alert=True), self.row("benign")])
        self.assertEqual(result["precision"], 0.5)
        self.assertEqual(result["recall"], 1)
        self.assertAlmostEqual(result["f1"], 2 / 3)
        self.assertEqual(result["planned_run_detection_rate"], 0.5)

    def test_inconclusive_is_not_a_clean_negative(self):
        result = confusion(
            [self.row("fault", changed=1, status="inconclusive")],
            [self.row("benign", status="inconclusive")],
        )
        self.assertEqual(result["fn"], 1)
        self.assertEqual(result["tn"], 0)
        self.assertEqual(result["negative_inconclusive"], 1)

    def test_zero_observed_false_alarms_have_nonzero_upper_confidence_limit(self):
        low, high = wilson(0, 20)
        self.assertAlmostEqual(low, 0)
        self.assertAlmostEqual(high, 0.161125158, places=8)
        low_all, high_all = wilson(20, 20)
        self.assertAlmostEqual(low_all, 1 - high)
        self.assertAlmostEqual(high_all, 1)
        with self.assertRaises(ValueError):
            wilson(1, 0)

    def test_run_level_fpr_and_observable_subset_use_distinct_denominators(self):
        rows = [
            self.row("fault", alert=True, changed=10),
            self.row("fault", changed=10, stratum="observability_bound"),
            self.row("benign", alert=True), self.row("benign"),
        ]
        metrics, fpr = summarize(rows)
        all_row = next(r for r in metrics if r["n"] == 50 and r["detector"] == "semdrift" and r["group"] == "overall")
        observable = next(r for r in metrics if r["n"] == 50 and r["detector"] == "semdrift" and r["group"] == "observable_only")
        self.assertEqual(all_row["recall"], 0.5)
        self.assertEqual(observable["recall"], 1)
        self.assertEqual(fpr[0]["trials"], 2)
        self.assertEqual(fpr[0]["fpr"], 0.5)

    def test_seed_manifest_is_deterministic_disjoint_and_signed_long_safe(self):
        seeds = benign_seeds()
        self.assertEqual(seeds, benign_seeds())
        self.assertEqual(len(set(seeds)), 20)
        self.assertNotIn(20261206, seeds)
        self.assertTrue(all(0 <= seed < 2**63 for seed in seeds))


if __name__ == "__main__":
    unittest.main()
