"""Predeclare, execute and aggregate four fresh N=500 positive HTTP replications."""

import argparse
import csv
import hashlib
import json
import statistics
import subprocess
import sys
from pathlib import Path

from eval.analyze_phase3 import digest, localize, verify_hashes
from eval.run_benchmark import (
    ROOT, DETECTORS, benign_seeds, confusion, frozen_controls, source_hashes, write_csv,
)


ORIGINAL = ROOT / "eval/results/phase3-v1"
OUTPUT = ROOT / "eval/results/phase3-multiseed"
SEED_NAMESPACE = "semdrift-phase3-positive-replication-v1"
GROUPS = ("overall", "clear", "subtle", "observability_bound")


def positive_seeds():
    extra = [
        int.from_bytes(hashlib.sha256(f"{SEED_NAMESPACE}|{i}".encode()).digest()[:8], "big") % 2**63
        for i in range(4)
    ]
    seeds = [20261206, *extra]
    if len(set(seeds)) != 5 or set(seeds) & set(benign_seeds()):
        raise ValueError("Positive seeds must be distinct and disjoint from controls")
    return seeds


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def read_decisions(directory):
    with (directory / "decisions.csv").open(newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if int(r["n"]) == 500]
    for row in rows:
        row["n"] = int(row["n"])
        row["seed"] = int(row["seed"])
        row["changed_responses"] = int(row["changed_responses"])
        if row["alert"] not in ("True", "False"):
            raise ValueError("Invalid decision flag")
        row["alert"] = row["alert"] == "True"
    return rows


def aggregate_seeds(rows):
    result = []
    for detector in DETECTORS:
        for group in GROUPS:
            selected = [r for r in rows if r["detector"] == detector and r["group"] == group]
            if len(selected) != 5 or len({r["seed"] for r in selected}) != 5:
                raise ValueError("Exactly five distinct seeds are required in every stratum")
            row = {"scope": "aggregate", "seed": None, "n": 500, "detector": detector, "group": group,
                   "positive_seeds": 5, "negative_trials": 20}
            for metric in ("recall", "f1", "L_boundary", "L_exact", "all_path_coverage"):
                values = [r[metric] for r in selected if r.get(metric) is not None]
                row[metric + "_defined_seeds"] = len(values)
                row[metric] = statistics.mean(values) if values else None
                row[metric + "_std"] = statistics.stdev(values) if len(values) > 1 else None
                row[metric + "_min"] = min(values) if values else None
                row[metric + "_max"] = max(values) if values else None
            result.append(row)
    return result


def summarize(output):
    manifest = json.loads((output / "manifest.json").read_text())
    if manifest["seeds"] != positive_seeds():
        raise ValueError("Replication seeds differ from the predeclared protocol")
    frozen, controls, _ = frozen_controls(ORIGINAL, (500,))
    per_seed, per_fault = [], []
    for index, seed in enumerate(manifest["seeds"]):
        directory = ORIGINAL if index == 0 else output / f"seed-{seed}"
        run = json.loads((directory / "manifest.json").read_text())
        if run["status"] != "complete" or run["positive_seed"] != seed or run["config"] != frozen["config"]:
            raise ValueError(f"Incomplete or inconsistent seed: {seed}")
        if run["catalog"] != frozen["catalog"]:
            raise ValueError(f"Different catalog at seed {seed}")
        if index:
            verify_hashes(directory, json.loads((directory / "artifact-sha256.json").read_text()),
                          optional=("compose.log",))
        decisions = read_decisions(directory)
        for detector in DETECTORS:
            negatives = [r for r in controls if r["detector"] == detector]
            saved_controls = [r for r in decisions if r["kind"] == "benign" and r["detector"] == detector]
            key = lambda r: (r["seed"], r["status"], r["alert"], r["changed_responses"])
            if sorted(map(key, saved_controls)) != sorted(map(key, negatives)):
                raise ValueError(f"Shared controls differ at seed {seed}")
            positives = [r for r in decisions if r["kind"] == "fault" and r["detector"] == detector]
            if len(positives) != 50 or {r["fault_id"] for r in positives} != set(frozen["catalog"]):
                raise ValueError(f"Incomplete fault matrix: {seed}/{detector}")
            localized = {}
            for decision in positives:
                fault_id = decision["fault_id"]
                label = frozen["catalog"][fault_id]
                if decision["seed"] != seed or decision["stratum"] != label["stratum"]:
                    raise ValueError("Seed or stratum mismatch")
                item = {
                    "seed": seed, "fault_id": fault_id, "detector": detector,
                    "stratum": label["stratum"], "exposed": decision["changed_responses"] > 0,
                    "changed_responses": decision["changed_responses"], "detected": decision["alert"],
                    "status": decision["status"],
                }
                if detector == "semdrift":
                    target = label["target"]["service"]
                    report = json.loads((directory / fault_id / "reports/500" / f"{target}.json").read_text())
                    plan = json.loads((directory / fault_id / "execution-plan.json").read_text())
                    capture = json.loads((directory / fault_id / "capture.json").read_text())
                    if sum(capture["exposure_by_request"][:500]) != decision["changed_responses"]:
                        raise ValueError("Saved exposure differs from decisions")
                    if report["service"] != target or report["operation"] != label["target"]["operation_id"]:
                        raise ValueError("Wrong target boundary in localization")
                    item.update(localize(plan["mutations"], report))
                    localized[fault_id] = item
                per_fault.append(item)
            for group in GROUPS:
                selected = [r for r in positives if group == "overall" or r["stratum"] == group]
                row = {"scope": "seed", "seed": seed, "n": 500, "detector": detector, "group": group,
                       **confusion(selected, negatives)}
                if detector == "semdrift":
                    exposed = [localized[r["fault_id"]] for r in selected if r["changed_responses"] > 0]
                    for flag, metric in (("boundary_hit", "L_boundary"), ("joint_exact", "L_exact"),
                                         ("all_path_coverage", "all_path_coverage")):
                        count = sum(r[flag] for r in exposed)
                        row[metric + "_count"] = count
                        row[metric] = count / len(exposed) if exposed else None
                per_seed.append(row)
    aggregates = aggregate_seeds(per_seed)
    stability = []
    for detector in DETECTORS:
        for fault_id, label in sorted(frozen["catalog"].items()):
            cases = [r for r in per_fault if r["detector"] == detector and r["fault_id"] == fault_id]
            exposed = [r for r in cases if r["exposed"]]
            row = {
                "fault_id": fault_id, "detector": detector, "stratum": label["stratum"],
                "attempted_seeds": len(cases), "exposed_seeds": len(exposed),
                "detected_seeds": sum(r["detected"] for r in exposed),
                "detection_rate": sum(r["detected"] for r in exposed) / len(exposed) if exposed else None,
            }
            if detector == "semdrift":
                for flag in ("boundary_hit", "joint_exact", "all_path_coverage"):
                    row[flag + "_seeds"] = sum(r[flag] for r in exposed)
            stability.append(row)
    for name, rows in (
        ("multiseed-summary.csv", per_seed + aggregates),
        ("per-fault-stability.csv", stability), ("per-seed-faults.csv", per_fault),
    ):
        keys = list(dict.fromkeys(key for row in rows for key in row))
        write_csv(output / name, [
            {key: json.dumps(row[key], sort_keys=True) if isinstance(row.get(key), (dict, list))
             else row.get(key) for key in keys} for row in rows
        ])
    result = {
        "seeds": manifest["seeds"], "n": 500,
        "methodology": {
            "negative_controls": "Same original twenty benign trials reused for every seed and stratum; not 100 new negatives.",
            "dispersion": "Mean, sample standard deviation (ddof=1), and observed min/max over five seeds; not confidence intervals.",
            "positive_scope": "One reused development seed plus four predeclared fresh positive workload seeds; same fifty fault definitions.",
            "denominator": "Exposed faults per seed/stratum; unexposed attempts are reported, not counted as misses.",
            "localization": "Target-boundary alert and exact write-set equality; additional context allowed only in all_path_coverage.",
            "limits": "Related fault families, a shared synthetic generator, and shared negatives limit independence and generalization.",
        },
        "per_seed": per_seed, "aggregate": aggregates, "per_fault_stability": stability,
    }
    dump(output / "multiseed-summary.json", result)
    return result


def resume_manifest(output, frozen, protected):
    manifest = json.loads((output / "manifest.json").read_text())
    if (manifest["status"] != "failed" or manifest["seeds"] != positive_seeds()
            or manifest["config"] != frozen["config"]
            or manifest["protected_source_sha256"] != protected
            or manifest["original_manifest_sha256"] != digest(ORIGINAL / "manifest.json")
            or manifest["original_decisions_sha256"] != digest(ORIGINAL / "decisions.csv")):
        raise ValueError("Resume requires a failed run with the identical frozen protocol")
    completed = manifest["completed_seeds"]
    if not completed or completed != manifest["seeds"][:len(completed)]:
        raise ValueError("Completed seeds must be an unselected prefix of the declared seeds")
    for seed in manifest["seeds"][1:]:
        directory = output / f"seed-{seed}"
        if seed not in completed:
            if directory.exists():
                raise ValueError(f"Refusing to overwrite partial seed evidence: {seed}")
            continue
        run = json.loads((directory / "manifest.json").read_text())
        if run["status"] != "complete" or run["positive_seed"] != seed or run["config"] != frozen["config"]:
            raise ValueError(f"Completed seed is inconsistent: {seed}")
        verify_hashes(directory, json.loads((directory / "artifact-sha256.json").read_text()),
                      optional=("compose.log",))
    if "attempts" not in manifest:
        manifest["attempts"] = [{
            "status": "failed", "source_sha256": manifest["source_sha256"],
            "completed_seeds": list(completed),
            "error": manifest.get("error", "").replace(str(ROOT), "<repo>"),
        }]
    manifest.pop("error", None)
    manifest["status"] = "running"
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--summarize-only", action="store_true")
    parser.add_argument("--resume", action="store_true",
                        help="Verify and retain completed seeds after an infrastructure failure; never overwrite partial captures.")
    parser.add_argument("--port-base", type=int, default=19080)
    parser.add_argument("--context")
    args = parser.parse_args()
    if args.resume and args.summarize_only:
        parser.error("--resume and --summarize-only are mutually exclusive")
    if not 1024 <= args.port_base <= 65503:
        parser.error("--port-base must leave room for four disjoint three-port ranges")
    if args.summarize_only:
        result = summarize(args.output_dir)
    else:
        frozen, _, protected = frozen_controls(ORIGINAL, (500,))
        if args.resume:
            manifest = resume_manifest(args.output_dir, frozen, protected)
        else:
            args.output_dir.mkdir(parents=True, exist_ok=False)
            manifest = {
                "protocol": "phase3-positive-replication-v1", "status": "running", "n": 500,
                "seeds": positive_seeds(),
                "seed_derivation": f"Original seed plus SHA256('{SEED_NAMESPACE}|i') first 64 bits modulo 2^63; i=0..3.",
                "original_manifest_sha256": digest(ORIGINAL / "manifest.json"),
                "original_decisions_sha256": digest(ORIGINAL / "decisions.csv"),
                "config": frozen["config"], "protected_source_sha256": protected,
                "source_sha256": source_hashes(), "completed_seeds": [20261206],
                "control_policy": "Reuse the same twenty original benign trials, without recapturing or rescoring them.",
            }
        attempt = {
            "status": "running", "source_sha256": source_hashes(),
            "completed_seeds_at_start": list(manifest["completed_seeds"]),
            "port_assignment": {str(seed): args.port_base + index * 10
                                for index, seed in enumerate(manifest["seeds"][1:])},
            "recovery_policy": "Verify and retain completed seeds; use disjoint ports for new seeds to avoid teardown-range reuse.",
        }
        manifest.setdefault("attempts", []).append(attempt)
        dump(args.output_dir / "manifest.json", manifest)
        try:
            for seed in manifest["seeds"][1:]:
                if seed in manifest["completed_seeds"]:
                    print(f"Retaining verified completed seed {seed}", flush=True)
                    continue
                directory = args.output_dir / f"seed-{seed}"
                command = [
                    sys.executable, "-m", "eval.run_benchmark", "--output-dir", str(directory),
                    "--positive-seed", str(seed), "--sizes", "500",
                    "--reuse-benign-controls", str(ORIGINAL),
                    "--port-base", str(attempt["port_assignment"][str(seed)]),
                ]
                if args.context:
                    command.extend(["--context", args.context])
                print(f"Starting predeclared positive seed {seed}", flush=True)
                subprocess.run(command, cwd=ROOT, check=True)
                dump(directory / "artifact-sha256.json", {
                    path.relative_to(directory).as_posix(): digest(path)
                    for path in sorted(directory.rglob("*")) if path.is_file()
                })
                manifest["completed_seeds"].append(seed)
                dump(args.output_dir / "manifest.json", manifest)
            if source_hashes() != attempt["source_sha256"]:
                raise ValueError("Source changed during replication")
            result = summarize(args.output_dir)
            manifest["status"] = "complete"
            attempt["status"] = "complete"
        except BaseException as error:
            manifest["status"] = "failed"
            manifest["error"] = f"{type(error).__name__}: {error}".replace(str(ROOT), "<repo>")
            attempt["status"] = "failed"
            attempt["error"] = manifest["error"]
            raise
        finally:
            dump(args.output_dir / "manifest.json", manifest)
        dump(args.output_dir / "artifact-sha256.json", {
            path.relative_to(args.output_dir).as_posix(): digest(path)
            for path in sorted(args.output_dir.rglob("*")) if path.is_file()
        })
    print(json.dumps([r for r in result["aggregate"] if r["detector"] == "semdrift"], indent=2))


if __name__ == "__main__":
    main()
