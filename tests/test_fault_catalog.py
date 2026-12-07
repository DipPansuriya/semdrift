import copy
import json
import unittest
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from benchmark.fault_spec import decode_pointer, load_catalog, load_faults


ROOT = Path(__file__).resolve().parents[1]
CATEGORIES = {
    "unit_scale": "UNIT",
    "temporal_format": "TIME",
    "distribution_range": "DIST",
    "enum_nullability": "ENUM",
    "cross_field_invariant": "INV",
}


def response_validator(contracts, service):
    schema = {"$ref": f"#/$defs/{service}", "$defs": contracts["$defs"]}
    return Draft202012Validator(schema, format_checker=FormatChecker())


class FaultCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = json.loads((ROOT / "benchmark/schema/fault-catalog.schema.json").read_text())
        cls.contracts = json.loads((ROOT / "benchmark/contracts/responses.schema.json").read_text())
        cls.strict_contracts = json.loads((ROOT / "benchmark/contracts/strict-responses.schema.json").read_text())
        Draft202012Validator.check_schema(schema)
        Draft202012Validator.check_schema(cls.contracts)
        Draft202012Validator.check_schema(cls.strict_contracts)
        cls.validator = Draft202012Validator(schema)
        catalogs = [load_catalog(path.read_text()) for path in sorted((ROOT / "benchmark/faults").glob("*.yaml"))]
        for catalog in catalogs:
            cls.validator.validate(catalog)
        cls.catalog = {"schema_version": "0.1", "faults": list(load_faults(ROOT / "benchmark/faults").values())}
        cls.faults = {fault["id"]: fault for fault in cls.catalog["faults"]}

    def test_catalog_matches_schema_and_includes_hardened_temporal_faults(self):
        self.validator.validate(self.catalog)
        self.assertEqual(len(self.catalog["faults"]), len(self.faults))
        self.assertEqual(
            Counter(fault["category"] for fault in self.catalog["faults"]),
            Counter({category: 10 for category in CATEGORIES}),
        )
        for fault in self.faults.values():
            with self.subTest(fault=fault["id"]):
                self.assertEqual(fault["id"].split("-")[1], CATEGORIES[fault["category"]])

    def test_fixture_schema_validity_and_precise_affected_fields(self):
        for fault in self.faults.values():
            service = fault["target"]["service"]
            validator = response_validator(self.contracts, service)
            paths = [mutation["path"] for mutation in fault["mutations"]]
            self.assertEqual(len(paths), len(set(paths)), fault["id"])
            self.assertEqual(set(paths), set(fault["oracle"]["affected_paths"]), fault["id"])
            fixture_names = [fixture["name"] for fixture in fault["fixtures"]]
            self.assertEqual(len(fixture_names), len(set(fixture_names)), fault["id"])
            observed_changes = set()
            for fixture in fault["fixtures"]:
                with self.subTest(fault=fault["id"], fixture=fixture["name"]):
                    baseline, candidate = fixture["baseline"], fixture["candidate"]
                    validator.validate(baseline)
                    validator.validate(candidate)
                    self.assertEqual(baseline.keys(), candidate.keys())
                    changed = {
                        "/" + key.replace("~", "~0").replace("/", "~1")
                        for key in baseline
                        if baseline[key] != candidate[key]
                    }
                    self.assertLessEqual(changed, set(paths))
                    observed_changes.update(changed)
                    for mutation in fault["mutations"]:
                        self.assertIn(decode_pointer(mutation["path"]), baseline)
                        if mutation["op"] == "copy":
                            self.assertIn(decode_pointer(mutation["from"]), baseline)
                        if mutation["op"] == "map_values":
                            sources = [
                                (type(item["from"]), item["from"])
                                for item in mutation["mappings"]
                            ]
                            self.assertEqual(len(sources), len(set(sources)))
            self.assertEqual(observed_changes, set(paths), fault["id"])

    def test_numeric_fixtures_match_declared_arithmetic(self):
        for fault in self.faults.values():
            for mutation in fault["mutations"]:
                if mutation["op"] not in {"scale", "offset", "set"}:
                    continue
                key = decode_pointer(mutation["path"])
                for fixture in fault["fixtures"]:
                    if not isinstance(fixture["baseline"][key], (int, float)):
                        continue
                    with self.subTest(fault=fault["id"], field=key, fixture=fixture["name"]):
                        before = Decimal(str(fixture["baseline"][key]))
                        after = Decimal(str(fixture["candidate"][key]))
                        if mutation["op"] == "scale":
                            expected = before * Decimal(str(mutation["factor"]))
                        elif mutation["op"] == "offset":
                            expected = before + Decimal(str(mutation["value"]))
                        else:
                            expected = Decimal(str(mutation["value"]))
                        self.assertEqual(after, expected)

    def test_time_fixture_representations(self):
        local = self.faults["SD-TIME-001"]["fixtures"][0]
        original = datetime.fromisoformat(local["baseline"]["created_at"])
        offset = self.faults["SD-TIME-001"]["mutations"][0]["offset_minutes"]
        self.assertEqual(
            local["candidate"]["created_at"],
            (original + timedelta(minutes=offset)).strftime("%Y-%m-%dT%H:%M:%S"),
        )
        epoch = self.faults["SD-TIME-002"]["fixtures"][0]
        original = datetime.fromisoformat(epoch["baseline"]["created_at"])
        self.assertEqual(epoch["candidate"]["created_at"], str(int(original.timestamp()) * 1000))

    def test_balanced_enum_swap_is_invisible_to_marginal_counts(self):
        fixtures = self.faults["SD-ENUM-001"]["fixtures"]
        self.assertEqual(
            Counter(fixture["baseline"]["status"] for fixture in fixtures),
            Counter(fixture["candidate"]["status"] for fixture in fixtures),
        )
        self.assertTrue(all(fixture["baseline"]["status"] != fixture["candidate"]["status"] for fixture in fixtures))
        self.assertEqual(
            Counter(fixture["baseline"]["risk_score"] for fixture in fixtures),
            Counter(fixture["candidate"]["risk_score"] for fixture in fixtures),
        )
        self.assertEqual(self.faults["SD-ENUM-001"]["oracle"]["required_evidence"], "conditional")

    def test_enum_swap_changes_status_conditioned_on_unchanged_risk(self):
        fixtures = self.faults["SD-ENUM-001"]["fixtures"]
        for risk in (0.3, 0.7):
            before = Counter(f["baseline"]["status"] for f in fixtures if f["baseline"]["risk_score"] == risk)
            after = Counter(f["candidate"]["status"] for f in fixtures if f["candidate"]["risk_score"] == risk)
            self.assertTrue(before)
            self.assertTrue(after)
            self.assertNotEqual(before, after)

    def test_mapping_fixtures_preserve_unmatched_values(self):
        for fault_id in ("SD-ENUM-001", "SD-ENUM-002"):
            fault = self.faults[fault_id]
            mutation = fault["mutations"][0]
            key = decode_pointer(mutation["path"])
            for fixture in fault["fixtures"]:
                original = fixture["baseline"][key]
                expected = original
                for mapping in mutation["mappings"]:
                    if type(original) is type(mapping["from"]) and original == mapping["from"]:
                        expected = mapping["to"]
                        break
                self.assertEqual(fixture["candidate"][key], expected)
        unchanged = self.faults["SD-ENUM-002"]["fixtures"][1]
        self.assertEqual(unchanged["baseline"], unchanged["candidate"])

    def test_variance_collapse_preserves_example_mean(self):
        fixtures = self.faults["SD-DIST-002"]["fixtures"]
        before = [Decimal(str(fixture["baseline"]["risk_score"])) for fixture in fixtures]
        after = [Decimal(str(fixture["candidate"]["risk_score"])) for fixture in fixtures]
        self.assertEqual(sum(before), sum(after))
        self.assertGreater(len(set(before)), 1)
        self.assertEqual(len(set(after)), 1)

    def test_accounting_fault_breaks_invariant_but_unit_fault_preserves_it(self):
        unit = self.faults["SD-UNIT-001"]["fixtures"][0]
        invariant = self.faults["SD-INV-001"]["fixtures"][0]
        for body in (unit["baseline"], unit["candidate"], invariant["baseline"]):
            self.assertEqual(body["total"], body["subtotal"] + body["tax"])
        candidate = invariant["candidate"]
        self.assertNotEqual(candidate["total"], candidate["subtotal"] + candidate["tax"])
        self.assertEqual(candidate["total"], invariant["baseline"]["subtotal"])

    def test_interval_swap_reads_original_snapshot(self):
        fault = self.faults["SD-INV-002"]
        fixture = fault["fixtures"][0]
        before, after = fixture["baseline"], fixture["candidate"]
        self.assertLessEqual(before["lower_bound"], before["prediction"])
        self.assertLessEqual(before["prediction"], before["upper_bound"])
        for mutation in fault["mutations"]:
            self.assertEqual(after[decode_pointer(mutation["path"])], before[decode_pointer(mutation["from"])])
        self.assertGreater(after["lower_bound"], after["upper_bound"])

    def test_strict_schema_matrix_matches_evaluator_tags(self):
        for fault in self.faults.values():
            validator = response_validator(self.strict_contracts, fault["target"]["service"])
            for fixture in fault["fixtures"]:
                with self.subTest(fault=fault["id"], fixture=fixture["name"]):
                    validator.validate(fixture["baseline"])
                    if fault["evaluation"]["strict"] == "rejects_changed_payloads" and fixture["candidate"] != fixture["baseline"]:
                        with self.assertRaises(ValidationError):
                            validator.validate(fixture["candidate"])
                    else:
                        validator.validate(fixture["candidate"])

    def test_catalog_includes_subtle_cases_and_explicit_observability_assumptions(self):
        bound = [f for f in self.faults.values() if f["evaluation"]["stratum"] == "observability_bound"]
        self.assertEqual(len(bound), 2)
        self.assertGreaterEqual(sum(f["evaluation"]["stratum"] == "subtle" for f in self.faults.values()), 10)
        for fault in bound:
            self.assertEqual(fault["oracle"]["required_evidence"], "consumer_context")
            self.assertTrue(fault["evaluation"]["assumption"])

    def test_strict_valid_temporal_fixtures_break_time_semantics(self):
        truncated = self.faults["SD-TIME-003"]["fixtures"][0]
        before = datetime.fromisoformat(truncated["baseline"]["created_at"])
        after = datetime.fromisoformat(truncated["candidate"]["created_at"])
        self.assertNotEqual(before, after)
        self.assertEqual(after, before.replace(hour=0, minute=0, second=0))
        skew = self.faults["SD-TIME-004"]["fixtures"][0]
        created = datetime.fromisoformat(skew["baseline"]["created_at"])
        updated = datetime.fromisoformat(skew["baseline"]["updated_at"])
        candidate = datetime.fromisoformat(skew["candidate"]["updated_at"])
        self.assertGreater(updated, created)
        self.assertEqual(candidate, updated + timedelta(seconds=-120))
        self.assertLess(candidate, created)

    def test_strict_constraints_are_enabled_and_permissive_keeps_wire_types(self):
        baseline = self.faults["SD-ENUM-001"]["fixtures"][0]["baseline"]
        for key, value in (
            ("created_at", "2026-02-30T12:00:00Z"),
            ("risk_score", 1.1),
            ("subtotal", -1),
            ("status", "UNKNOWN"),
        ):
            body = {**baseline, key: value}
            with self.subTest(key=key):
                response_validator(self.contracts, "order-kotlin").validate(body)
                with self.assertRaises(ValidationError):
                    response_validator(self.strict_contracts, "order-kotlin").validate(body)
        for contracts in (self.contracts, self.strict_contracts):
            with self.assertRaises(ValidationError):
                response_validator(contracts, "order-kotlin").validate({**baseline, "risk_score": "0.3"})

    def test_schema_strata_differ_only_in_scalar_constraints(self):
        def strip_constraints(value):
            if isinstance(value, dict):
                return {
                    key: strip_constraints(item) for key, item in value.items()
                    if key not in {"format", "minimum", "maximum", "enum"}
                }
            if isinstance(value, list):
                return [strip_constraints(item) for item in value]
            return value

        self.assertEqual(strip_constraints(self.strict_contracts["$defs"]), self.contracts["$defs"])

    def test_openapi_response_references_select_the_matching_schema_stratum(self):
        for stratum, filename in (
            ("permissive", "responses.schema.json"),
            ("strict", "strict-responses.schema.json"),
        ):
            path = ROOT / f"eval/baselines/{stratum}.openapi.yaml"
            document = load_catalog(path.read_text())
            operations = {
                operation["operationId"]: operation
                for methods in document["paths"].values()
                for method, operation in methods.items()
                if method in {"get", "post"}
            }
            self.assertEqual(set(operations), {"getOrder", "predict", "getQuote"})
            for operation_id, service in (
                ("getOrder", "order-kotlin"), ("predict", "ml-python"), ("getQuote", "gateway-ts")
            ):
                reference = operations[operation_id]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
                file_part, fragment = reference.split("#")
                self.assertEqual((path.parent / file_part).resolve(), ROOT / "benchmark/contracts" / filename)
                self.assertEqual(fragment, f"/$defs/{service}")

    def test_rejects_malformed_or_executable_mutations(self):
        invalid_mutations = [
            {"op": "python", "path": "/total", "code": "arbitrary expression"},
            {"op": "scale", "path": "/total"},
            {"op": "scale", "path": "/total", "factor": 0.01, "silent": True},
            {"op": "scale", "path": "/total", "factor": True},
            {"op": "scale", "path": "/total", "factor": 1},
            {"op": "offset", "path": "/total", "value": 0},
            {"op": "copy", "path": "/total", "from": "/nested/key"},
            {"op": "set", "path": "/total", "value": {"expression": "subtotal"}},
            {"op": "set", "path": "/", "value": 1},
            {"op": "set", "path": "/total\n", "value": 1},
            {"op": "set", "path": "/bad~2escape", "value": 1},
            {"op": "map_values", "path": "/status", "mappings": [{"from": "a", "to": "b"}]},
            {"op": "reformat_timestamp", "path": "/created_at", "format": "local_naive"},
            {"op": "reformat_timestamp", "path": "/created_at", "format": "unix_ms_string", "offset_minutes": 120},
            {"op": "truncate_timestamp", "path": "/created_at", "precision": "week"},
            {"op": "shift_timestamp", "path": "/updated_at", "seconds": 0.5},
        ]
        for mutation in invalid_mutations:
            catalog = copy.deepcopy(self.catalog)
            catalog["faults"][0]["mutations"] = [mutation]
            with self.subTest(mutation=mutation), self.assertRaises(ValidationError):
                self.validator.validate(catalog)

    def test_rejects_unknown_targets_and_metadata(self):
        for key, value in (
            ("target", {"service": "production", "operation_id": "getOrder", "response_status": 200}),
            ("category", "unregistered"),
            ("application", "random"),
            ("id", "SD-UNIT-1"),
            ("id", "SD-UNIT-001\n"),
            ("unexpected_field", True),
        ):
            catalog = copy.deepcopy(self.catalog)
            catalog["faults"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValidationError):
                self.validator.validate(catalog)

    def test_yaml_rejects_ambiguous_or_non_json_inputs(self):
        for text in (
            "a: 1\na: 2\n",
            "a: &value 1\nb: *value\n",
            "a: !!str value\n",
            "a: .nan\n",
            "a: .inf\n",
            "1: value\n",
            "a: 2026-01-15\n",
        ):
            with self.subTest(text=text), self.assertRaises((ValueError, TypeError)):
                load_catalog(text)


if __name__ == "__main__":
    unittest.main()
