import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo.run_demo import run_cli


ROOT = Path(__file__).resolve().parents[3]


class RecordingDemoTests(unittest.TestCase):
    def test_recorded_captures_produce_real_schema_and_cli_decisions(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "recording with spaces"
            command = [
                sys.executable, "-m", "demo.run_demo", "--no-pause",
                "--output-dir", str(output),
            ]
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            summary = json.loads((output / "demo-result.json").read_text())
            self.assertEqual(summary["schema_accepted"], {"Permissive": 500, "Strict": 500})
            self.assertEqual(summary["clean_status"], "no_drift")
            self.assertEqual(summary["fault_status"], "drift")
            self.assertEqual(summary["clean_cli_exit_code"], 0)
            self.assertEqual(summary["fault_cli_exit_code"], 1)
            self.assertIn("Actual CLI exit code: 1", result.stdout)
            fault = json.loads((output / "fault-report.json").read_text())
            self.assertTrue(any(finding["severity"] == "high" for finding in fault["findings"]))
            for name, source in summary["inputs"].items():
                recorded = ROOT / "eval/results/phase3-v1" / source / "traces/order-kotlin/responses.jsonl"
                self.assertEqual((output / f"{name}.jsonl").read_bytes(), recorded.read_bytes())

            previous = (output / "demo-result.json").read_bytes()
            repeated = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(repeated.returncode, 2)
            self.assertIn("File exists", repeated.stderr)
            self.assertEqual((output / "demo-result.json").read_bytes(), previous)

    def test_unexpected_cli_error_is_not_presented_as_successful_fault_detection(self):
        failure = subprocess.CompletedProcess([], 2, "", "semdrift: invalid trace\n")
        with patch("demo.run_demo.subprocess.run", return_value=failure):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "Expected exit 1, got 2"):
                    run_cli(["score"], ROOT, 1)
