"""Derive localization and schema diagnostics without rescoring or changing Phase 3."""

import argparse
import csv
import hashlib
import importlib.metadata
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from benchmark.fault_spec import load_faults
from benchmark.verify_live import ROOT, SERVICES, validators
from eval.run_benchmark import write_csv


RESULTS = ROOT / "eval/results/phase3-v1"
TABLES = ("metrics.csv", "fpr.csv", "latency-summary.csv", "decisions.csv")
DEFINITIONS = {
    "denominator": "Exposed fault runs at the stated N and stratum, not requests or boundaries.",
    "mutated_paths": "Distinct mutation destination paths in the frozen execution plan; not copy sources, selection keys, or downstream effects.",
    "flagged_paths": "Union of all finding paths at the injected service/operation boundary, at any severity.",
    "L_boundary": "The injected boundary has at least one finding. Alerts elsewhere neither help nor penalize this metric.",
    "L_field": "Strict equality of flagged_paths and mutated_paths at the injected boundary; additional context paths count as extras.",
    "L_exact": "L_boundary AND L_field. Because nonempty mutation paths are boundary-qualified, L_field implies L_boundary and these rates coincide.",
    "all_path_coverage": "Every mutated path is flagged at the injected boundary; extra diagnostic paths are allowed.",
    "any_path_overlap": "At least one mutated path is flagged at the injected boundary.",
    "interpretation": "Post-hoc descriptive diagnostics, not a new detector run, causal root-cause proof, or high-only CI-gate evaluation. Strict equality can reject valid relational explanations.",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_path(directory, relative):
    path = directory / relative
    require(not Path(relative).is_absolute() and path.resolve().is_relative_to(directory.resolve()),
            f"Path escapes evidence directory: {relative}")
    return path


def verify_hashes(directory, expected, optional=()):
    missing = []
    for relative, expected_hash in expected.items():
        path = checked_path(directory, relative)
        if not path.is_file() and relative in optional:
            missing.append(relative)
            continue
        require(path.is_file(), f"Missing frozen input: {relative}")
        require(digest(path) == expected_hash, f"Frozen input checksum mismatch: {relative}")
    return missing


def git(repository, *args):
    return subprocess.check_output(["git", "-C", str(repository), *args], stderr=subprocess.PIPE)


def provenance(results, repository, manifest):
    require(git(repository, "rev-parse", "--is-shallow-repository").strip() == b"false",
            "Full Git history is required to identify the first archived-results commit.")
    relative = results.resolve().relative_to(repository.resolve()).as_posix()
    commits = git(repository, "log", "--diff-filter=A", "--format=%H", "--",
                  f"{relative}/manifest.json").decode().splitlines()
    require(len(commits) == 1, "Cannot identify a unique first archived-results commit.")
    commit = commits[0]
    filenames = (*TABLES, "manifest.json", "artifact-sha256.json")
    hashes = {name: digest(results / name) for name in filenames}
    for name in filenames:
        archived = git(repository, "show", f"{commit}:{relative}/{name}")
        require(hashlib.sha256(archived).hexdigest() == hashes[name],
                f"Archived-results commit does not match frozen file: {name}")
    tracked = set(git(repository, "ls-tree", "-r", "--name-only", commit).decode().splitlines())
    matched, different, absent = [], [], []
    for path, recorded_hash in manifest["source_sha256"].items():
        if path not in tracked:
            absent.append(path)
        elif hashlib.sha256(git(repository, "show", f"{commit}:{path}")).hexdigest() == recorded_hash:
            matched.append(path)
        else:
            different.append(path)
    return {
        "execution_git_commit": None,
        "execution_git_commit_note": "No execution Git SHA was recorded. The archived-results commit is not an exact execution-source snapshot.",
        "archived_results_commit": commit,
        "files_sha256": hashes,
        "recorded_source_files": len(manifest["source_sha256"]),
        "matching_archived_source_files": len(matched),
        "different_archived_source_files": sorted(different),
        "absent_archived_source_files": sorted(absent),
        "analysis_source_sha256": digest(Path(__file__)),
    }


def localize(mutations, target_report):
    mutated = {mutation["path"] for mutation in mutations}
    require(bool(mutated), "Localization requires a nonempty mutation write-set.")
    flagged = {path for finding in target_report["findings"] for path in finding["paths"]}
    boundary = bool(target_report["findings"])
    exact = flagged == mutated
    overlap = flagged & mutated
    return {
        "mutated_paths": sorted(mutated), "flagged_paths": sorted(flagged),
        "missing_paths": sorted(mutated - flagged), "extra_paths": sorted(flagged - mutated),
        "boundary_hit": boundary, "field_exact": exact, "joint_exact": boundary and exact,
        "all_path_coverage": mutated <= flagged, "any_path_overlap": bool(overlap),
        "field_precision": len(overlap) / len(flagged) if flagged else None,
        "field_recall": len(overlap) / len(mutated),
    }


def aggregate_localization(details, sizes):
    rows = []
    for size in sizes:
        for group in ("overall", "clear", "subtle", "observability_bound"):
            attempted = [r for r in details if r["n"] == size and (group == "overall" or r["stratum"] == group)]
            exposed = [r for r in attempted if r["exposed"]]
            row = {
                "n": size, "group": group, "attempted_faults": len(attempted),
                "exposed_faults": len(exposed), "unexposed_faults": len(attempted) - len(exposed),
                "detected_faults": sum(r["detected"] for r in exposed),
            }
            for flag, metric in (
                ("boundary_hit", "L_boundary"), ("field_exact", "L_field"),
                ("joint_exact", "L_exact"), ("all_path_coverage", "all_path_coverage"),
                ("any_path_overlap", "any_path_overlap"),
            ):
                count = sum(r[flag] for r in exposed)
                row[f"{metric}_count"] = count
                row[metric] = count / len(exposed) if exposed else None
            rows.append(row)
    return rows


def pointer(parts):
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def schema_failures(records, validator):
    failures = []
    for index, record in enumerate(records):
        for error in validator.iter_errors(record["body"]):
            failures.append({
                "index": index, "instance_path": pointer(error.absolute_path),
                "keyword": error.validator, "constraint": error.validator_value,
                "validator_schema_path": pointer(error.absolute_schema_path),
            })
    return failures


def constraint_rows(fault_id, size, failures):
    counts = Counter(
        (service, f["instance_path"], f["keyword"],
         json.dumps(f["constraint"], sort_keys=True), f["validator_schema_path"])
        for service, errors in failures.items() for f in errors if f["index"] < size
    )
    return [
        {"fault_id": fault_id, "n": size, "boundary": service, "instance_path": path,
         "keyword": keyword, "constraint": json.loads(constraint),
         "validator_schema_path": schema_path, "violations": count}
        for (service, path, keyword, constraint, schema_path), count in sorted(counts.items())
    ]


def analyze(results=RESULTS):
    repository = ROOT
    frozen_hashes = read_json(results / "artifact-sha256.json")
    missing = verify_hashes(results, frozen_hashes, optional=("compose.log",))
    manifest = read_json(results / "manifest.json")
    require(manifest["status"] == "complete", "Phase 3 must be complete before analysis.")
    required_sources = {
        path: value for path, value in manifest["source_sha256"].items()
        if path.startswith("benchmark/faults/") or path in (
            "benchmark/schema/fault-catalog.schema.json", "benchmark/fault_spec.py",
            "benchmark/contracts/strict-responses.schema.json",
        )
    }
    verify_hashes(repository, required_sources)
    for package in ("jsonschema", "rfc3339-validator"):
        require(importlib.metadata.version(package) == manifest["versions"][package],
                f"Schema revalidation requires the recorded {package} version.")
    origins = provenance(results, repository, manifest)
    origins["unavailable_private_artifacts"] = missing
    faults = load_faults(repository / "benchmark/faults")
    require(set(faults) == set(manifest["catalog"]), "Catalog differs from the frozen manifest.")
    with (results / "decisions.csv").open(newline="", encoding="utf-8") as stream:
        decisions = list(csv.DictReader(stream))
    indexed = {(r["run"], int(r["n"]), r["detector"]): r for r in decisions}
    require(len(indexed) == len(decisions), "Duplicate decision rows.")
    sizes = manifest["sizes"]
    details, subtle, strict_rows, constraints = [], [], [], []
    strict_validators = validators("strict-responses.schema.json")
    for fault_id, fault in sorted(faults.items()):
        frozen = manifest["catalog"][fault_id]
        require(fault["target"] == frozen["target"] and fault["category"] == frozen["category"]
                and all(fault["evaluation"][key] == frozen[key] for key in ("stratum", "family", "strict")),
                f"Catalog metadata differs for {fault_id}")
        plan = read_json(results / fault_id / "execution-plan.json")
        require(plan["target"] == fault["target"] and plan["mutations"] == fault["mutations"],
                f"Execution plan differs from frozen catalog: {fault_id}")
        capture = read_json(results / fault_id / "capture.json")
        mask = capture["exposure_by_request"]
        require(len(mask) >= max(sizes) and all(type(value) is bool for value in mask),
                f"Invalid exposure mask for {fault_id}")
        caught_strict = any(indexed[fault_id, size, "strict"]["alert"] == "True" for size in sizes)
        failures = {}
        if caught_strict:
            for service in SERVICES:
                path = results / fault_id / "traces" / service / "responses.jsonl"
                records = [json.loads(line) for line in path.read_text().splitlines()]
                require(len(records) == capture["samples"], f"Wrong capture length: {fault_id}/{service}")
                failures[service] = schema_failures(records, strict_validators[service])
        for size in sizes:
            reports = {
                service: read_json(results / fault_id / "reports" / str(size) / f"{service}.json")
                for service in SERVICES
            }
            for service, report in reports.items():
                require(report["service"] == service and report["candidate_samples"] == size
                        and report["baseline_samples"] == size,
                        f"Report boundary/sample mismatch: {fault_id}/{size}/{service}")
                require((report["status"] == "drift") == bool(report["findings"]),
                        f"Report decision/finding mismatch: {fault_id}/{size}/{service}")
            target = reports[fault["target"]["service"]]
            require(target["operation"] == fault["target"]["operation_id"],
                    f"Target operation mismatch: {fault_id}")
            decision = indexed[fault_id, size, "semdrift"]
            require(decision["fault_id"] == fault_id and decision["stratum"] == frozen["stratum"]
                    and decision["category"] == frozen["category"], f"Decision labels differ: {fault_id}")
            changed = sum(mask[:size])
            detected = any(r["findings"] for r in reports.values())
            expected_status = ("drift" if detected else "inconclusive"
                               if any(r["status"] == "inconclusive" for r in reports.values()) else "no_drift")
            require(int(decision["changed_responses"]) == changed and decision["status"] == expected_status
                    and decision["alert"] == str(detected), f"Saved decisions disagree with reports: {fault_id}/{size}")
            localization = localize(plan["mutations"], target)
            oracle_overlap = bool(set(localization["flagged_paths"]) & set(fault["oracle"]["affected_paths"]))
            require(decision["target_localized"] == str(oracle_overlap),
                    f"Legacy localization flag disagrees: {fault_id}/{size}")
            row = {
                "fault_id": fault_id, "n": size, "category": frozen["category"],
                "stratum": frozen["stratum"], "target_boundary": fault["target"]["service"],
                "changed_responses": changed, "exposed": changed > 0,
                "detected": detected, "status": expected_status, **localization,
            }
            details.append(row)
            if frozen["stratum"] == "subtle":
                related = [c for c in target["checks"] if set(c["paths"]) & set(localization["mutated_paths"])]
                subtle.append({
                    **row, "mutation_magnitude": plan["mutations"],
                    "related_checks": len(related),
                    "effect_pass_checks": sum(c["effect_pass"] for c in related),
                    "adjusted_significant_checks": sum(c["adjusted_p_value"] <= target["alpha"] for c in related),
                    "triggered_checks": sum(c["triggered"] for c in related),
                    "target_diagnostics": target["diagnostics"],
                })
            if caught_strict:
                strict = indexed[fault_id, size, "strict"]
                rejected = sum(len({f["index"] for f in errors if f["index"] < size}) for errors in failures.values())
                require(rejected == int(strict["rejected_boundary_responses"])
                        and strict["alert"] == str(rejected > 0),
                        f"Strict schema revalidation differs: {fault_id}/{size}")
                explanation = constraint_rows(fault_id, size, failures)
                constraints.extend(explanation)
                strict_rows.append({
                    "fault_id": fault_id, "n": size, "category": frozen["category"],
                    "target_boundary": fault["target"]["service"], "changed_responses": changed,
                    "exposed": changed > 0, "strict_detected": rejected > 0,
                    "rejected_boundary_responses": rejected,
                    "constraints": sorted({f'{c["keyword"]}={json.dumps(c["constraint"])}' for c in explanation}),
                    "semdrift_detected": detected,
                })
    require(len(details) == len(faults) * len(sizes), "Missing fault/N localization rows.")
    verify_hashes(results, frozen_hashes, optional=("compose.log",))
    summary = {
        "analysis": "phase-a-localization-v1", "definitions": DEFINITIONS,
        "provenance": origins, "localization": aggregate_localization(details, sizes),
        "fault_count": len(faults),
        "subtle_fault_count": len({r["fault_id"] for r in subtle}),
        "strict_fault_count": len({r["fault_id"] for r in strict_rows}),
    }
    return summary, {
        "localization.csv": summary["localization"], "localization-details.csv": details,
        "subtle-faults.csv": subtle, "strict-faults.csv": strict_rows,
        "strict-constraints.csv": constraints,
    }


def provenance_markdown(summary):
    p = summary["provenance"]
    lines = [
        "# Phase 3 provenance and derived analysis", "",
        "## Recorded execution versus archived results", "",
        "**The execution Git commit is unknown: no SHA was recorded during Phase 3.**",
        f"The first commit archiving these results is `{p['archived_results_commit']}`.",
        "It is an immutable artifact reference, **not** an exact execution-source revision.",
        f"Only {p['matching_archived_source_files']}/{p['recorded_source_files']} recorded source hashes match that commit.",
        "The original source-hash list, package versions, thresholds, seeds and image IDs",
        "remain in `manifest.json`; hashes do not reconstruct missing source bytes.",
        f"The {len(p['different_archived_source_files'])} differing files and "
        f"{len(p['absent_archived_source_files'])} absent generated metadata files are listed below.",
        "Do not replace an unknown execution revision with the current HEAD or release tag.", "",
        "Differing archived source files:", "",
        *[f"- `{path}`" for path in p["different_archived_source_files"]], "",
        "Absent archived source files:", "",
        *[f"- `{path}`" for path in p["absent_archived_source_files"]], "",
        "## Immutable input checksums (SHA-256)", "",
        "| File | SHA-256 |", "|---|---|",
        *[f"| `{name}` | `{value}` |" for name, value in p["files_sha256"].items()], "",
        "`artifact-sha256.json` verifies the original reports, profiles, execution plans,",
        "captures and tables. Its intentionally private `compose.log` may be absent from",
        "a public checkout; no other missing or changed listed artifact is accepted.",
        "The original checksum manifest is not rewritten to add these derived files.", "",
        "## Reproduce the post-hoc analysis", "",
        "From a full-history checkout, with the documented engine/test dependencies:", "",
        "```sh",
        "detector/engine-py/.venv/bin/python -m eval.analyze_phase3",
        "```", "",
        f"Analysis source SHA-256 (`eval/analyze_phase3.py`): `{p['analysis_source_sha256']}`.",
        "This command validates frozen inputs before deriving outputs. It never fits or",
        "scores the detector, injects faults, starts services, or changes thresholds.", "",
        "## Definitions and output interpretation", "",
        *[f"- **{name}:** {text}" for name, text in DEFINITIONS.items()], "",
        "`localization.csv` and `localization-summary.json` contain all-N/stratum rates;",
        "`localization-details.csv` retains the exact target, flagged, missing and extra",
        "path sets for each fault/N. Fractions use exposed faults, and zero denominators",
        "are blank/null, never fabricated zero rates.", "",
        "`subtle-faults.csv` contains the exact mutation parameters (including probabilities",
        "and affine offsets), changed-target-response counts and saved-check diagnostics.",
        "These diagnostics describe checks, not a counterfactual causal explanation of misses.",
        "`strict-faults.csv` summarizes the seven strict catches at each N;",
        "`strict-constraints.csv` identifies boundary, payload path, validator keyword and",
        "constraint value. Validator schema paths follow jsonschema's error-report convention.",
        "A response can violate multiple constraints; downstream rejected responses are",
        "correlated effects, not additional independent fault trials.", "",
        "All Phase A files are derived analyses added after the original run. They are",
        "not part of the frozen Phase 3 capture or its original software release.", "",
    ]
    return "\n".join(lines)


def export(results, output):
    summary, tables = analyze(results)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        serializable = [
            {key: json.dumps(value, sort_keys=True) if isinstance(value, (list, dict)) else value
             for key, value in row.items()} for row in rows
        ]
        write_csv(output / name, serializable)
    (output / "localization-summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (output / "PROVENANCE.md").write_text(provenance_markdown(summary), encoding="utf-8")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=RESULTS,
                        help="Frozen results in their original full-history repository checkout.")
    parser.add_argument("--output-dir", type=Path, help="Defaults to the results directory; only derived filenames are written.")
    args = parser.parse_args(argv)
    try:
        summary = export(args.results_dir, args.output_dir or args.results_dir)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"phase3-analysis: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary["localization"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
