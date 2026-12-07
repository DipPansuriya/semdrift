"""Recording-friendly replay of published HTTP captures; not a new live run."""

import argparse
import csv
import json
import shlex
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from benchmark.verify_live import validators
from semdrift.io import read_traces


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "eval/results/phase3-v1"
INPUTS = {
    "baseline-clean": "benign-00-baseline",
    "candidate-clean": "benign-00-candidate",
    "baseline-fault": "positive-baseline",
    "candidate-fault": "SD-UNIT-001",
}


def scene(title, interactive):
    if interactive:
        input("\nPress Enter for the next scene (Ctrl+C to stop)... ")
        print("\033[2J\033[H", end="")
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}", flush=True)


def run_cli(arguments, directory, expected_code):
    print("$ " + shlex.join(["python", "-m", "semdrift", *arguments]), flush=True)
    result = subprocess.run(
        [sys.executable, "-m", "semdrift", *arguments],
        cwd=directory, capture_output=True, text=True,
    )
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    print(f"Actual CLI exit code: {result.returncode}", flush=True)
    if result.returncode != expected_code:
        raise RuntimeError(
            f"Expected exit {expected_code}, got {result.returncode}; "
            "stop recording and inspect the error."
        )


def comparison(name, directory, expected_code, expected_status):
    profile, report = f"{name}-profile.json", f"{name}-report.json"
    run_cli(["fit", f"baseline-{name}.jsonl", "--output", profile], directory, 0)
    run_cli([
        "score", f"candidate-{name}.jsonl", "--profile", profile,
        "--output", report, "--fail-on", "high",
    ], directory, expected_code)
    result = json.loads((directory / report).read_text(encoding="utf-8"))
    if result["status"] != expected_status:
        raise RuntimeError(f"Expected {expected_status}, got {result['status']}")
    print(f"\nResult: {result['status'].upper()}")
    print(f"CI gate: {'PASS' if expected_code == 0 else 'FAIL'} (--fail-on high)")
    print(f"Samples: {result['baseline_samples']} baseline / "
          f"{result['candidate_samples']} candidate")
    for finding in result["findings"]:
        print(f"  {finding['severity'].upper():6} {finding['rule']}: "
              f"{', '.join(finding['paths'])}")
    print(f"Full evidence: {report}")
    return result


def table_row(filename, **criteria):
    with (EVIDENCE / filename).open(encoding="utf-8", newline="") as stream:
        matches = [
            row for row in csv.DictReader(stream)
            if all(row[key] == value for key, value in criteria.items())
        ]
    if len(matches) != 1:
        raise ValueError(f"{filename}: expected one row matching {criteria}")
    return matches[0]


def benchmark_summary():
    print("RECORDED Phase 3 results, N=500; not a benchmark run in this demo.\n")
    print(f"{'Detector':14} {'Precision':>10} {'Recall':>8} {'F1':>8}")
    for detector in ("permissive", "strict", "semdrift"):
        row = table_row("metrics.csv", n="500", detector=detector, group="overall")
        precision = f"{float(row['precision']):.3f}" if row["precision"] else "--"
        print(f"{detector:14} {precision:>10} "
              f"{float(row['recall']):8.3f} {float(row['f1']):8.3f}")
    print("\nSemDrift detections:")
    for group in ("clear", "subtle", "observability_bound"):
        row = table_row("metrics.csv", n="500", detector="semdrift", group=group)
        print(f"  {group}: {row['tp']}/{row['exposed_positives']}")
    row = table_row("fpr.csv", n="500", detector="semdrift")
    print(f"\nBenign alerts: {row['false_alarms']}/{row['trials']}; "
          f"95% Wilson CI: {100 * float(row['wilson_95_low']):.2f}"
          f"--{100 * float(row['wilson_95_high']):.2f}%")
    latency = table_row("latency-summary.csv", n="500", kind="benign")
    print("Recorded whole-chain paired overhead, medians across benign runs:")
    print(f"  delta p50: {float(latency['median_run_paired_delta_p50_ms']):.2f} ms; "
          f"delta p95: {float(latency['median_run_paired_delta_p95_ms']):.2f} ms")
    print("\nLimits: shared local host; nested sample-size prefixes;")
    print("no population-FPR=0 claim. Benchmark counts any drift, not high-only.")
    print("Capture is pseudonymization, not universal anonymity.")


def run(directory, interactive):
    directory.mkdir(parents=True, exist_ok=False)
    for name, run_name in INPUTS.items():
        source = EVIDENCE / run_name / "traces/order-kotlin/responses.jsonl"
        shutil.copyfile(source, directory / f"{name}.jsonl")

    scene("1 / 6  SemDrift: same JSON types, different meaning", interactive)
    print(f"Installed engine: semdrift-contracts {version('semdrift-contracts')}")
    print("Kotlin orders -> Python/PyTorch prediction -> TypeScript gateway")
    print("proxy-ts: inline fault injection + pseudonymizing HTTP capture")
    print("engine-py: baseline profile + statistical/conditional comparisons")
    print("action.yml: severity-ranked report + CI gate")
    print("\nThis is a live CLI replay of SAVED HTTP captures from phase3-v1.")
    print("No services, new fault injection, or hosted Action run occur here.")
    print(f"Output directory: {directory}")

    scene("2 / 6  The recorded fault still passes both schemas", interactive)
    records = read_traces(directory / "candidate-fault.jsonl")
    body = records[0].body
    print("SD-UNIT-001: monetary values multiplied by 0.01 (cents -> dollars)")
    print("Baseline subtotals are in the thousands of cents.")
    print("First recorded candidate (not paired to the first baseline ID):")
    print(json.dumps({key: body[key] for key in ("subtotal", "tax", "total")}))
    schema_results = {}
    for label, filename in (
        ("Permissive", "responses.schema.json"),
        ("Strict", "strict-responses.schema.json"),
    ):
        validator = validators(filename)["order-kotlin"]
        accepted = sum(validator.is_valid(record.body) for record in records)
        print(f"{label} schema: {accepted}/{len(records)} order responses accepted")
        if accepted != len(records):
            raise RuntimeError(f"{label} schema rejected this recorded example")
        schema_results[label] = accepted
    print("These frozen schemas do not encode the consumer's monetary unit.")

    scene("3 / 6  A benign split passes the detector", interactive)
    print("Independent-ID benign pair, with its own matching seed/baseline.\n")
    clean = comparison("clean", directory, 0, "no_drift")
    print("No alert here is not proof of semantic equivalence or zero FPR.")

    scene("4 / 6  The monetary shift blocks the high-severity gate", interactive)
    print("Use the fault experiment's own baseline, not the benign seed's.\n")
    fault = comparison("fault", directory, 1, "drift")
    print("Exit 1 is the real detector decision, not a simulated failure.")
    print("The demo runner continues because this failure was expected.")

    scene("5 / 6  Use the same gate in CI", interactive)
    print("Actual repository Action: action.yml (composite)")
    print("Inputs: baseline, candidate, fail-on: high")
    print("Output: JSON evidence, Markdown report, GitHub job summary")
    print("High severity -> exit 1; invalid/inconclusive input -> exit 2")
    print("Medium-only findings remain visible but pass this gate.")
    print("\nThis recording demonstrates local CLI behavior, not a hosted run.")
    print("In your workflow, pin DipPansuriya/semdrift to a reviewed commit.")
    print("Use integration-test captures; no automatic PR comment is posted.")

    scene("6 / 6  Evidence, limitations, and getting started", interactive)
    benchmark_summary()
    print("\nTry it: pip install semdrift-contracts==0.1.0")
    print("Source: https://github.com/DipPansuriya/semdrift")
    print("Software DOI: https://doi.org/10.5281/zenodo.24918729")
    result = {
        "mode": "recorded-http-capture-replay",
        "engine_version": version("semdrift-contracts"),
        "inputs": INPUTS,
        "schema_accepted": schema_results,
        "clean_status": clean["status"],
        "fault_status": fault["status"],
        "clean_cli_exit_code": 0,
        "fault_cli_exit_code": 1,
        "benchmark_source": str(EVIDENCE.relative_to(ROOT)),
    }
    (directory / "demo-result.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8",
    )
    print("\nReplay finished; reports and demo-result.json saved.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path,
                        help="A NEW directory; existing directories are never overwritten")
    parser.add_argument("--no-pause", action="store_true",
                        help="Run all scenes without pauses or clearing the terminal")
    args = parser.parse_args(argv)
    if not args.no_pause and not sys.stdin.isatty():
        parser.error("Use --no-pause when standard input is not an interactive terminal")
    try:
        run(args.output_dir.resolve(), not args.no_pause)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"demo: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
