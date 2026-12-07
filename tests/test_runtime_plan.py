import json
import unittest

from benchmark.runtime_plan import compile_plan


class RuntimePlanTests(unittest.TestCase):
    def test_baseline_and_single_fault_plans_have_no_evaluator_metadata(self):
        baseline = compile_plan()
        self.assertIsNone(baseline["target"])
        self.assertEqual(baseline["mutations"], [])
        plan = compile_plan("SD-UNIT-001")
        self.assertEqual(set(plan), {"version", "target", "mutations"})
        self.assertEqual(plan["target"]["service"], "order-kotlin")
        self.assertEqual(len(plan["mutations"]), 3)
        serialized = json.dumps(plan)
        for label in ("oracle", "expected_severity", "fixtures", "category", "SD-UNIT-001"):
            self.assertNotIn(label, serialized)

    def test_unknown_fault_is_an_error_not_an_implicit_baseline(self):
        with self.assertRaises(ValueError):
            compile_plan("SD-NOT-REAL")


if __name__ == "__main__":
    unittest.main()
