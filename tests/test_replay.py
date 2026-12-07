import unittest
from pathlib import Path

from benchmark.fault_spec import load_faults
from benchmark.replay import apply_mutations


class ReplayTests(unittest.TestCase):
    def test_all_reference_fixtures_match_declarative_execution(self):
        faults = load_faults(Path(__file__).resolve().parents[1] / "benchmark/faults")
        for fault in faults.values():
            for fixture in fault["fixtures"]:
                with self.subTest(fault=fault["id"], fixture=fixture["name"]):
                    self.assertEqual(apply_mutations(fixture["baseline"], fault["mutations"]), fixture["candidate"])

    def test_swaps_use_original_snapshot_without_mutating_input(self):
        body = {"a": 1, "b": 2}
        operations = [{"op": "copy", "path": "/a", "from": "/b"}, {"op": "copy", "path": "/b", "from": "/a"}]
        self.assertEqual(apply_mutations(body, operations), {"a": 2, "b": 1})
        self.assertEqual(body, {"a": 1, "b": 2})

    def test_invalid_operands_and_conflicts_are_errors(self):
        cases = [
            ({}, [{"op": "set", "path": "/x", "value": 1}]),
            ({"x": True}, [{"op": "scale", "path": "/x", "factor": 2}]),
            ({"x": 1}, [{"op": "set", "path": "/x", "value": 2}] * 2),
            ({"x": "2026-02-30T12:00:00Z"}, [{"op": "truncate_timestamp", "path": "/x", "precision": "day"}]),
            ({"x": "a"}, [{"op": "map_values", "path": "/x", "on_unmapped": "keep", "mappings": [
                {"from": "a", "to": "b"}, {"from": "a", "to": "c"},
            ]}]),
        ]
        for body, mutations in cases:
            with self.subTest(body=body, mutations=mutations), self.assertRaises(ValueError):
                apply_mutations(body, mutations)


if __name__ == "__main__":
    unittest.main()
