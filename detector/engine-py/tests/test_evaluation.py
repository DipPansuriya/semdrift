import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator

from eval.analyze_phase3 import (
    RESULTS, TABLES, aggregate_localization, analyze, constraint_rows, digest,
    localize, schema_failures, verify_hashes,
)
from eval.run_benchmark import benign_seeds, confusion, fit_baselines, frozen_controls, summarize, wilson
from eval.run_multiseed import DETECTORS, GROUPS, aggregate_seeds, positive_seeds, resume_manifest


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

    def test_exact_localization_distinguishes_coverage_and_context_paths(self):
        mutations = [{"op": "copy", "path": "/updated_at", "from": "/created_at"}]
        for paths, boundary, exact, coverage in (
            ([], False, False, False),
            (["/updated_at"], True, True, True),
            (["/updated_at", "/created_at"], True, False, True),
            (["/created_at"], True, False, False),
            (["/updated_at/child"], True, False, False),
        ):
            with self.subTest(paths=paths):
                result = localize(mutations, {"findings": [{"paths": paths}] if paths else []})
                self.assertEqual(result["mutated_paths"], ["/updated_at"])
                self.assertEqual(result["boundary_hit"], boundary)
                self.assertEqual(result["field_exact"], exact)
                self.assertEqual(result["joint_exact"], exact)
                self.assertEqual(result["all_path_coverage"], coverage)

    def test_multifield_localization_requires_the_whole_write_set(self):
        mutations = [{"path": "/total"}, {"path": "/tax"}, {"path": "/total"}]
        partial = localize(mutations, {"findings": [{"paths": ["/total"]}]})
        self.assertTrue(partial["any_path_overlap"])
        self.assertFalse(partial["all_path_coverage"])
        self.assertFalse(partial["field_exact"])
        self.assertEqual(partial["missing_paths"], ["/tax"])
        self.assertEqual(partial["field_recall"], 0.5)
        complete = localize(mutations, {"findings": [{"paths": ["/total"]}, {"paths": ["/tax", "/total"]}]})
        self.assertTrue(complete["field_exact"])
        self.assertEqual(complete["field_precision"], 1)

    def test_localization_denominator_excludes_unexposed_not_undetected_faults(self):
        hit = localize([{"path": "/risk"}], {"findings": [{"paths": ["/risk"]}]})
        miss = localize([{"path": "/risk"}], {"findings": []})
        rows = [
            {"n": 50, "stratum": "clear", "exposed": True, "detected": True, **hit},
            {"n": 50, "stratum": "clear", "exposed": True, "detected": False, **miss},
            {"n": 50, "stratum": "subtle", "exposed": False, "detected": True, **hit},
        ]
        summary = {r["group"]: r for r in aggregate_localization(rows, [50])}
        self.assertEqual(summary["overall"]["attempted_faults"], 3)
        self.assertEqual(summary["overall"]["exposed_faults"], 2)
        self.assertEqual(summary["overall"]["detected_faults"], 1)
        self.assertEqual(summary["overall"]["L_exact"], 0.5)
        self.assertIsNone(summary["subtle"]["L_exact"])
        self.assertIsNone(summary["observability_bound"]["L_boundary"])
        self.assertIsNone(miss["field_precision"])

    def test_schema_diagnostics_count_constraints_within_each_prefix(self):
        validator = Draft202012Validator({
            "type": "object", "properties": {
                "risk/a~b": {"type": "number", "maximum": 1},
                "status": {"enum": ["APPROVED", "DECLINED"]},
            },
        })
        records = [
            {"body": {"risk/a~b": 0.5, "status": "APPROVED"}},
            {"body": {"risk/a~b": 1.5, "status": "UNKNOWN"}},
            {"body": {"risk/a~b": 2, "status": "DECLINED"}},
        ]
        failures = {"order-kotlin": schema_failures(records, validator)}
        self.assertEqual(constraint_rows("test", 1, failures), [])
        two = constraint_rows("test", 2, failures)
        self.assertEqual(len(two), 2)
        self.assertTrue(all(r["violations"] == 1 for r in two))
        maximum = next(r for r in constraint_rows("test", 3, failures) if r["keyword"] == "maximum")
        self.assertEqual(maximum["instance_path"], "/risk~1a~0b")
        self.assertEqual(maximum["constraint"], 1)
        self.assertEqual(maximum["violations"], 2)

    def test_frozen_hash_validation_rejects_changes_and_missing_nonprivate_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / "report.json"
            path.write_text(json.dumps({"findings": []}))
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            expected = {"report.json": checksum, "compose.log": "private"}
            self.assertEqual(verify_hashes(directory, expected, optional=("compose.log",)), ["compose.log"])
            path.write_text(json.dumps({"findings": [{"paths": ["/risk"]}]}))
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                verify_hashes(directory, expected)
            path.unlink()
            with self.assertRaisesRegex(ValueError, "Missing frozen input"):
                verify_hashes(directory, expected, optional=("compose.log",))
            with self.assertRaisesRegex(ValueError, "escapes evidence directory"):
                verify_hashes(directory, {"../report.json": checksum})

    def test_saved_phase3_reports_and_schema_errors_reconcile_without_rescoring(self):
        before = {name: digest(RESULTS / name) for name in TABLES}
        # CI uses a shallow checkout; Git provenance is audited by the standalone command.
        with patch("eval.analyze_phase3.provenance", return_value={}), \
                patch("eval.run_benchmark.score", side_effect=AssertionError("Must not rescore")), \
                patch("eval.run_benchmark.fit_profile", side_effect=AssertionError("Must not refit")):
            summary, tables = analyze()
        overall = [r for r in summary["localization"] if r["group"] == "overall"]
        self.assertEqual([(r["n"], r["L_boundary_count"], r["L_exact_count"]) for r in overall],
                         [(50, 27, 19), (100, 31, 20), (500, 33, 19)])
        self.assertTrue(all(r["exposed_faults"] == 50 for r in overall))
        details = {r["fault_id"]: r for r in tables["localization-details.csv"] if r["n"] == 500}
        swap = details["SD-ENUM-001"]
        self.assertEqual(swap["mutated_paths"], ["/status"])
        self.assertEqual(swap["extra_paths"], ["/risk_score"])
        self.assertTrue(swap["all_path_coverage"])
        self.assertFalse(swap["field_exact"])
        self.assertTrue(details["SD-UNIT-001"]["field_exact"])
        sparse = next(r for r in tables["strict-faults.csv"] if r["fault_id"] == "SD-DIST-009" and r["n"] == 500)
        self.assertEqual(sparse["changed_responses"], 5)
        self.assertEqual(sparse["rejected_boundary_responses"], 15)
        self.assertEqual(sparse["constraints"], ["maximum=1"])
        self.assertFalse(sparse["semdrift_detected"])
        self.assertEqual(summary["strict_fault_count"], 7)
        self.assertEqual(summary["subtle_fault_count"], 14)
        self.assertEqual(before, {name: digest(RESULTS / name) for name in TABLES})

    def test_replication_seeds_are_predeclared_disjoint_and_repeatable(self):
        seeds = positive_seeds()
        self.assertEqual(seeds, positive_seeds())
        self.assertEqual(len(set(seeds)), 5)
        self.assertEqual(seeds[0], 20261206)
        self.assertFalse(set(seeds) & set(benign_seeds()))
        self.assertTrue(all(0 <= seed < 2**63 for seed in seeds))

    def test_replication_dispersion_uses_sample_std_and_twenty_shared_controls(self):
        rows = [
            {"seed": seed, "detector": detector, "group": group,
             "recall": index / 4, "f1": index / 4, "negative_trials": 20}
            for index, seed in enumerate(positive_seeds())
            for detector in DETECTORS for group in GROUPS
        ]
        aggregate = aggregate_seeds(rows)[0]
        self.assertEqual(aggregate["negative_trials"], 20)
        self.assertEqual(aggregate["recall"], 0.5)
        self.assertAlmostEqual(aggregate["recall_std"], (0.625 / 4) ** 0.5)
        self.assertEqual((aggregate["recall_min"], aggregate["recall_max"]), (0, 1))
        self.assertIsNone(aggregate["L_boundary"])
        with self.assertRaisesRegex(ValueError, "five distinct seeds"):
            aggregate_seeds(rows[:-1])

    def test_only_requested_sample_size_is_profiled(self):
        traces = {service: list(range(500)) for service in ("order-kotlin", "ml-python", "gateway-ts")}
        with patch("eval.run_benchmark.fit_profile") as fit, patch("eval.run_benchmark.write_model"):
            profiles, times = fit_baselines({"traces": traces, "directory": Path("unused")}, (500,))
        self.assertEqual(set(profiles), {500})
        self.assertEqual(set(times), {500})
        self.assertEqual(fit.call_count, 3)
        self.assertTrue(all(len(call.args[0]) == 500 for call in fit.call_args_list))

    def test_frozen_controls_are_reused_once_and_reject_retuned_thresholds(self):
        manifest, controls, protected = frozen_controls(RESULTS, (500,))
        self.assertEqual(len(controls), 60)
        self.assertEqual({r["seed"] for r in controls}, set(manifest["benign_seeds"]))
        self.assertEqual({r["n"] for r in controls}, {500})
        self.assertFalse(any(r["alert"] for r in controls))
        self.assertTrue(any("faults/" in path for path in protected))
        with patch("eval.run_benchmark.Config") as config:
            config.return_value.model_dump.return_value = {"alpha": 0.5}
            with self.assertRaisesRegex(ValueError, "thresholds changed"):
                frozen_controls(RESULTS, (500,))

    def test_resume_keeps_declared_seeds_and_refuses_overwriting_partial_evidence(self):
        manifest = {
            "status": "failed", "seeds": positive_seeds(), "config": {},
            "protected_source_sha256": {}, "completed_seeds": [20261206],
            "source_sha256": {"runner.py": "original-source-hash"},
            "error": "Port unavailable before capture",
            "original_manifest_sha256": digest(RESULTS / "manifest.json"),
            "original_decisions_sha256": digest(RESULTS / "decisions.csv"),
        }
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            path = output / "manifest.json"
            path.write_text(json.dumps(manifest))
            before = path.read_bytes()
            resumed = resume_manifest(output, {"config": {}}, {})
            self.assertEqual(resumed["completed_seeds"], [20261206])
            self.assertEqual(resumed["attempts"][0]["error"], manifest["error"])
            self.assertEqual(resumed["source_sha256"], manifest["source_sha256"])
            self.assertEqual(path.read_bytes(), before)
            partial = output / f"seed-{positive_seeds()[1]}"
            partial.mkdir()
            evidence = partial / "capture.json"
            evidence.write_text("partial")
            with self.assertRaisesRegex(ValueError, "overwrite partial seed evidence"):
                resume_manifest(output, {"config": {}}, {})
            self.assertEqual(evidence.read_text(), "partial")


if __name__ == "__main__":
    unittest.main()
