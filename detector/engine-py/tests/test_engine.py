import copy
import json
import math
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import ValidationError

from semdrift import Profile, Trace, fit_profile, score
from semdrift.cli import main
from semdrift.io import read_traces, write_model
from semdrift.engine import numeric_check


def population(seed=123, count=500):
    rng = random.Random(seed)
    records = []
    for index in range(count):
        subtotal = rng.randrange(1000, 4000)
        tax = rng.randrange(50, 300)
        risk = (0.2 if index % 2 else 0.6) + rng.random() * 0.15
        created = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=rng.randrange(14 * 86400))
        records.append(Trace(service="test", operation="get", body={
            "subtotal": subtotal, "tax": tax, "total": subtotal + tax,
            "risk_score": risk, "status": "APPROVED" if index % 2 else "DECLINED",
            "created_at": created.isoformat().replace("+00:00", "Z"),
            "updated_at": (created + timedelta(seconds=60)).isoformat().replace("+00:00", "Z"),
            "coupon": None,
        }))
    return records


def changed(records, transform):
    result = []
    for record in records:
        body = copy.deepcopy(record.body)
        transform(body)
        result.append(Trace(service=record.service, operation=record.operation, body=body))
    return result


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = population()
        cls.profile = fit_profile(cls.baseline)

    def test_roundtrip_profile_and_unchanged_population(self):
        restored = Profile.model_validate_json(self.profile.model_dump_json())
        report = score(restored, list(reversed(self.baseline)))
        self.assertEqual(report.status, "no_drift")
        self.assertGreater(report.hypotheses_tested, 0)
        self.assertTrue(all(check.adjusted_p_value >= check.p_value for check in report.checks))
        self.assertEqual(report.baseline_sha256, self.profile.trace_sha256)

    def test_independent_same_generator_negative_control(self):
        report = score(self.profile, population(seed=456))
        self.assertEqual(report.status, "no_drift", report.model_dump_json())

    def test_unit_scale_drift_preserves_sum_but_changes_numeric_distributions(self):
        def mutate(body):
            for key in ("subtotal", "tax", "total"):
                body[key] *= 0.01
        report = score(self.profile, changed(self.baseline, mutate))
        self.assertTrue(any(f.rule == "numeric_distribution" and "/total" in f.paths for f in report.findings))
        self.assertFalse(any(f.rule == "invariant_sum" for f in report.findings))

    def test_variance_collapse_is_detected(self):
        report = score(self.profile, changed(self.baseline, lambda body: body.update(risk_score=0.5)))
        check = next(f for f in report.findings if f.rule == "numeric_distribution" and f.paths == ["/risk_score"])
        self.assertEqual(check.statistics["variance_ratio"], 0)

    def test_balanced_enum_swap_needs_conditional_check(self):
        candidate = changed(self.baseline, lambda body: body.update(
            status="DECLINED" if body["status"] == "APPROVED" else "APPROVED"
        ))
        report = score(self.profile, candidate)
        self.assertTrue(any(f.rule == "conditional_numeric" for f in report.findings))
        self.assertFalse(any(f.rule in {"categorical_rate", "numeric_distribution"} for f in report.findings))

    def test_unobservable_independent_balanced_swap(self):
        records = [
            Trace(service="test", operation="get", body={"status": label, "value": index})
            for index in range(250) for label in ("APPROVED", "DECLINED")
        ]
        profile = fit_profile(records)
        swapped = changed(records, lambda body: body.update(
            status="DECLINED" if body["status"] == "APPROVED" else "APPROVED"
        ))
        self.assertEqual(profile.conditionals, [])
        self.assertEqual(score(profile, swapped).status, "no_drift")

    def test_null_and_empty_string_changes(self):
        for value in ("UNKNOWN", ""):
            with self.subTest(value=value):
                report = score(self.profile, changed(self.baseline, lambda body: body.update(coupon=value)))
                self.assertTrue(any("/coupon" in finding.paths for finding in report.findings))
        records = [Trace(service="test", operation="get", body={"name": "SOME"}) for _ in range(100)]
        report = score(fit_profile(records), changed(records, lambda body: body.update(name="")))
        self.assertTrue(any(f.rule == "string_pattern_rate" for f in report.findings))

    def test_inferred_accounting_invariant(self):
        self.assertTrue(any(i.kind == "sum" and i.paths[0] == "/total" for i in self.profile.invariants))
        report = score(self.profile, changed(self.baseline, lambda body: body.update(total=body["subtotal"])))
        self.assertTrue(any(f.rule == "invariant_sum" for f in report.findings))

    def test_strict_valid_midnight_and_reversed_time_are_detected(self):
        midnight = changed(self.baseline, lambda body: body.update(created_at=body["created_at"][:10] + "T00:00:00Z"))
        self.assertTrue(any(f.rule == "time_of_day_distribution" for f in score(self.profile, midnight).findings))
        reversed_time = changed(self.baseline, lambda body: body.update(
            updated_at=(datetime.fromisoformat(body["created_at"]) - timedelta(seconds=60)).isoformat().replace("+00:00", "Z")
        ))
        self.assertTrue(any(f.rule == "invariant_time_ordered" for f in score(self.profile, reversed_time).findings))

    def test_rfc3339_representation_and_precision_changes(self):
        for transform in (
            lambda body: body.update(created_at=body["created_at"][:-1]),
            lambda body: body.update(created_at=body["created_at"].replace("Z", ".000Z")),
            lambda body: body.update(created_at="1768478400000"),
        ):
            report = score(self.profile, changed(self.baseline, transform))
            self.assertTrue(any(f.rule == "string_pattern_rate" for f in report.findings))

    def test_sparse_candidates_are_inconclusive_not_clean(self):
        report = score(self.profile, self.baseline[:10])
        self.assertEqual(report.status, "inconclusive")
        self.assertTrue(report.diagnostics)
        with self.assertRaises(ValueError):
            fit_profile(self.baseline[:10])
        with self.assertRaises(ValueError):
            score(self.profile, [])

    def test_ks_bound_handles_ties_and_nearly_identical_samples_without_fallback(self):
        separate = numeric_check([0.0] * 100, [1.0] * 100, ["/x"], "numeric_distribution", self.profile.config)
        self.assertEqual(separate.statistics["ks"], 1)
        self.assertAlmostEqual(separate.p_value / (4 * math.exp(-50)), 1)
        self.assertEqual(separate.p_value_method, "dkw_union_bound")
        nearly_same = numeric_check(list(range(500)), [value + 0.01 for value in range(500)], ["/x"], "numeric_distribution", self.profile.config)
        self.assertAlmostEqual(nearly_same.statistics["ks"], 1 / 500)
        self.assertEqual(nearly_same.p_value, 1)

    def test_rejects_mixed_boundaries_and_unsupported_payloads(self):
        with self.assertRaises(ValueError):
            fit_profile([*self.baseline, Trace(service="other", operation="get", body={"x": 1})])
        with self.assertRaises(ValueError):
            score(self.profile, [Trace(service="other", operation="get", body={"x": 1})] * 100)
        for value in ([1, 2], {}, float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                fit_profile([Trace(service="test", operation="get", body={"x": value})] * 100)
        with self.assertRaises(ValidationError):
            Trace.model_validate({"service": "test", "operation": "get", "body": {"x": 1}, "oracle": "leak"})

    def test_cli_and_strict_json_io(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            trace = root / "baseline.jsonl"
            profile = root / "profile.json"
            report = root / "report.json"
            trace.write_text("\n".join(record.model_dump_json() for record in self.baseline))
            self.assertEqual(main(["fit", str(trace), "--output", str(profile)]), 0)
            self.assertEqual(main(["score", str(trace), "--profile", str(profile), "--output", str(report)]), 0)
            self.assertEqual(json.loads(report.read_text())["status"], "no_drift")
            trace.write_text("\n".join(record.model_dump_json() for record in changed(
                self.baseline, lambda body: body.update(total=body["subtotal"])
            )))
            self.assertEqual(main(["score", str(trace), "--profile", str(profile), "--output", str(report)]), 1)
            trace.write_text(self.baseline[0].model_dump_json())
            self.assertEqual(main(["score", str(trace), "--profile", str(profile), "--output", str(report)]), 2)
            for text in ('{"body":{},"body":{}}\n', '{"x":NaN}\n', "\n"):
                trace.write_text(text)
                with self.assertRaises(ValueError):
                    read_traces(trace)
            write_model(profile, self.profile)
            self.assertEqual(Profile.model_validate_json(profile.read_text()), self.profile)


if __name__ == "__main__":
    unittest.main()
