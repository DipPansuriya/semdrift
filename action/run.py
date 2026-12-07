"""GitHub composite-action entrypoint; invokes the installed CLI, not workspace code."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from semdrift.io import write_text


def run_cli(arguments):
    result = subprocess.run(
        [sys.executable, "-I", "-m", "semdrift", *arguments],
        capture_output=True, text=True,
    )
    for line in result.stderr.splitlines():
        # Prefix every line so malformed payloads cannot emit workflow commands.
        print(f"semdrift action: {line}", file=sys.stderr)
    return result.returncode


def main():
    directory = Path(tempfile.mkdtemp(prefix="semdrift-", dir=os.environ["RUNNER_TEMP"]))
    profile, report, summary = (directory / name for name in ("profile.json", "report.json", "summary.md"))
    baseline = os.environ.get("SEMDRIFT_BASELINE", "")
    candidate = os.environ.get("SEMDRIFT_CANDIDATE", "")
    fail_on = os.environ.get("SEMDRIFT_FAIL_ON", "high")
    result = 2
    if not baseline or not candidate or fail_on not in {"medium", "high"}:
        write_text(summary, "## SemDrift\n\n**ERROR: CI gate FAIL.** Baseline/candidate paths and a valid severity are required.\n")
    elif run_cli(["fit", baseline, "--output", str(profile)]) != 0:
        write_text(summary, "## SemDrift\n\n**ERROR: CI gate FAIL.** Baseline profiling failed; see logs.\n")
    else:
        result = run_cli([
            "score", candidate, "--profile", str(profile), "--output", str(report),
            "--summary", str(summary), "--fail-on", fail_on,
        ])
        if result not in {0, 1, 2} or not summary.exists() or not report.exists():
            result = 2
            write_text(summary, "## SemDrift\n\n**ERROR: CI gate FAIL.** Candidate comparison failed; see logs.\n")
    text = summary.read_text(encoding="utf-8")
    print(text, end="")
    status = json.loads(report.read_text(encoding="utf-8"))["status"] if report.exists() else "error"
    if result == 2 and status not in {"inconclusive", "error"}:
        status = "error"
    outputs = {
        "report": str(report) if report.exists() else "", "summary": str(summary),
        "status": status, "exit-code": str(result),
    }
    if any("\n" in value or "\r" in value for value in outputs.values()):
        raise ValueError("Action output values must be single-line")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
        stream.writelines(f"{key}={value}\n" for key, value in outputs.items())
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as stream:
        stream.write(text)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
