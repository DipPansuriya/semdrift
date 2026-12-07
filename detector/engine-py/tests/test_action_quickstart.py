import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from semdrift import fit_profile, score
from semdrift.io import read_traces
from semdrift.reporting import markdown


ROOT = Path(__file__).resolve().parents[3]


class ActionQuickstartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="semdrift-quickstart-")
        cls.addClassCleanup(temporary.cleanup)
        cls.directory = Path(temporary.name)
        cls.traces = cls.directory / "traces with spaces"
        subprocess.run(
            [sys.executable, "-I", str(ROOT / "examples/make_traces.py"), "--output-dir", str(cls.traces)],
            check=True, capture_output=True, text=True,
        )
        cls.action = yaml.safe_load((ROOT / "action.yml").read_text())
        cls.step = next(step for step in cls.action["runs"]["steps"] if step.get("id") == "compare")
        cls.environment = {
            **os.environ,
            "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
        }

    def execute_action(self, candidate, severity=None, baseline=None):
        with tempfile.TemporaryDirectory(dir=self.directory) as temporary:
            state = Path(temporary)
            references = {
                "${{ github.action_path }}": str(ROOT),
                "${{ inputs.baseline }}": str(baseline or self.traces / "baseline.jsonl"),
                "${{ inputs.candidate }}": str(candidate),
                "${{ inputs.fail-on }}": severity or self.action["inputs"]["fail-on"]["default"],
            }
            environment = {
                **self.environment,
                **{name: references[value] for name, value in self.step["env"].items()},
                "RUNNER_TEMP": str(state), "GITHUB_OUTPUT": str(state / "outputs"),
                "GITHUB_STEP_SUMMARY": str(state / "step-summary"),
            }
            result = subprocess.run(
                ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", self.step["run"]],
                env=environment, cwd=state, capture_output=True, text=True,
            )
            self.assertTrue((state / "outputs").exists(), result.stderr)
            outputs = dict(line.split("=", 1) for line in (state / "outputs").read_text().splitlines())
            text = Path(outputs["summary"]).read_text()
            self.assertEqual(text, (state / "step-summary").read_text())
            self.assertEqual(text, result.stdout)
            report = json.loads(Path(outputs["report"]).read_text()) if outputs["report"] else None
            self.assertEqual(result.returncode, int(outputs["exit-code"]))
            self.assertFalse((state / "SHOULD_NOT_EXIST").exists())
            return result, outputs, text, report

    def test_action_yaml_executes_clean_high_medium_and_inconclusive_cases(self):
        for candidate, severity, code, status in (
            ("candidate-clean", None, 0, "no_drift"),
            ("candidate-high", None, 1, "drift"),
            ("candidate-medium", None, 0, "drift"),
            ("candidate-medium", "medium", 1, "drift"),
            ("candidate-small", None, 2, "inconclusive"),
        ):
            with self.subTest(candidate=candidate, severity=severity):
                result, outputs, text, report = self.execute_action(self.traces / f"{candidate}.jsonl", severity)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(outputs["status"], status)
                self.assertEqual(report["status"], status)
                self.assertIn(f"**Result: {status.upper()}**", text)
                self.assertIn(f"**CI gate: {'PASS' if code == 0 else 'FAIL'}**", text)

    def test_action_invalid_inputs_fail_with_a_summary_not_a_success_fallback(self):
        for baseline, candidate, severity in (
            (self.traces / "candidate-small.jsonl", self.traces / "candidate-clean.jsonl", "high"),
            (self.traces / "baseline.jsonl", self.traces / "missing.jsonl", "high"),
            (self.traces / "baseline.jsonl", self.traces / "candidate-clean.jsonl", "invalid"),
        ):
            with self.subTest(baseline=baseline, candidate=candidate, severity=severity):
                result, outputs, text, report = self.execute_action(candidate, severity, baseline)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(outputs["status"], "error")
                self.assertIn("ERROR: CI gate FAIL", text)
                self.assertIsNone(report)

    def test_action_paths_are_data_not_shell_expressions(self):
        candidate = self.directory / "candidate$(touch SHOULD_NOT_EXIST).jsonl"
        shutil.copyfile(self.traces / "candidate-clean.jsonl", candidate)
        result, _, _, _ = self.execute_action(candidate)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_installed_console_cli_preserves_legacy_gate_and_rejects_output_aliases(self):
        executable = Path(sys.executable).parent / ("semdrift.exe" if os.name == "nt" else "semdrift")
        with tempfile.TemporaryDirectory(dir=self.directory) as temporary:
            directory = Path(temporary)
            profile, report = directory / "profile.json", directory / "report.json"
            baseline = self.traces / "baseline.jsonl"
            fit = subprocess.run(
                [str(executable), "fit", str(baseline), "--output", str(profile)],
                capture_output=True, text=True,
            )
            self.assertEqual(fit.returncode, 0, fit.stderr)
            command = [
                str(executable), "score", str(self.traces / "candidate-medium.jsonl"),
                "--profile", str(profile), "--output", str(report),
            ]
            self.assertEqual(subprocess.run(command, capture_output=True).returncode, 1)
            self.assertEqual(subprocess.run(command + ["--fail-on", "high"], capture_output=True).returncode, 0)
            previous = report.read_bytes()
            invalid = subprocess.run(command + ["--summary", str(report)], capture_output=True)
            self.assertEqual(invalid.returncode, 2)
            self.assertEqual(report.read_bytes(), previous)
            for source in (self.traces / "candidate-medium.jsonl", profile):
                original = source.read_bytes()
                invalid = subprocess.run(command + ["--summary", str(source)], capture_output=True)
                self.assertEqual(invalid.returncode, 2)
                self.assertEqual(source.read_bytes(), original)
            original = baseline.read_bytes()
            invalid = subprocess.run(
                [str(executable), "fit", str(baseline), "--output", str(baseline)],
                capture_output=True,
            )
            self.assertEqual(invalid.returncode, 2)
            self.assertEqual(baseline.read_bytes(), original)

    def test_markdown_is_bounded_and_escapes_payload_derived_labels(self):
        report = score(
            fit_profile(read_traces(self.traces / "baseline.jsonl")),
            read_traces(self.traces / "candidate-high.jsonl"),
        )
        malicious = "<script>bad</script>|`field`[link](https://example.invalid)@someone\n::error::injected"
        finding = report.findings[0].model_copy(update={"paths": [malicious]})
        report = report.model_copy(update={"service": malicious, "findings": [finding] * 25})
        text = markdown(report, "high")
        self.assertNotIn("<script>", text)
        self.assertNotIn("\n::error::", text)
        self.assertNotIn("[link](", text)
        self.assertNotIn("@someone", text)
        self.assertIn("&#124;", text)
        self.assertIn("Showing 20 of 25", text)
