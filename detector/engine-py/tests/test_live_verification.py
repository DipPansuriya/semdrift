import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmark.verify_live import expected_quote, main


class LiveVerificationTests(unittest.TestCase):
    def setUp(self):
        self.quote = {
            "order": {"total": 2700, "risk_score": 0.3, "latency_ms": 173},
            "prediction": {"risk_score": 0.3, "prediction": 108, "lower_bound": 86.4, "upper_bound": 129.6},
            "latency_ms": 173,
        }

    def test_application_oracle_recomputes_downstream_inference_without_changing_input(self):
        original = copy.deepcopy(self.quote)
        fault = {
            "target": {"service": "order-kotlin"},
            "mutations": [{"op": "scale", "path": "/total", "factor": 0.01}],
        }
        result = expected_quote(self.quote, fault)
        self.assertEqual(result["order"]["total"], 27)
        self.assertEqual(result["prediction"]["prediction"], 1.08)
        self.assertEqual(result["prediction"]["lower_bound"], 0.864)
        self.assertEqual(self.quote, original)

    def test_prediction_boundary_does_not_mutate_the_order(self):
        fault = {
            "target": {"service": "ml-python"},
            "mutations": [{"op": "offset", "path": "/risk_score", "value": 0.35}],
        }
        result = expected_quote(self.quote, fault)
        self.assertEqual(result["prediction"]["risk_score"], 0.65)
        self.assertEqual(result["order"], self.quote["order"])

    def test_existing_project_resources_are_never_reused_or_removed(self):
        for resources in [("container",), ("", "volume"), ("", "", "network")]:
            with self.subTest(resources=resources), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "new-output"
                with (
                    patch("sys.argv", ["verify-live", "--project", "existing", "--output-dir", str(output)]),
                    patch("benchmark.verify_live.socket.socket"),
                    patch("benchmark.verify_live.subprocess.check_output", side_effect=resources),
                    patch("benchmark.verify_live.subprocess.run") as mutate,
                ):
                    with self.assertRaisesRegex(ValueError, "Refusing to reuse"):
                        main()
                    mutate.assert_not_called()
                    self.assertFalse(output.exists())

    def test_failed_build_cleans_only_the_new_project_and_preserves_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "new-output"
            with (
                patch("sys.argv", ["verify-live", "--project", "new-project", "--output-dir", str(output)]),
                patch("benchmark.verify_live.socket.socket"),
                patch("benchmark.verify_live.subprocess.check_output", return_value=""),
                patch("benchmark.verify_live.subprocess.run") as run,
            ):
                run.return_value.returncode = 1
                with self.assertRaises(RuntimeError):
                    main()
                commands = [call.args[0] for call in run.call_args_list]
                self.assertEqual(len(commands), 2)
                self.assertEqual(commands[0][-1:], ["build"])
                self.assertEqual(commands[1][-3:], ["down", "--volumes", "--remove-orphans"])
                self.assertTrue(all(command[command.index("-p") + 1] == "new-project" for command in commands))
                self.assertTrue((output / "compose.log").exists())


if __name__ == "__main__":
    unittest.main()
