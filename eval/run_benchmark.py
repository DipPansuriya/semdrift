"""Reproduce the live 50-scenario evaluation and independent-seed benign sweep.

Run from the repository root with: python -m eval.run_benchmark
"""

import argparse
import csv
import hashlib
import importlib.metadata
import json
import math
import platform
import subprocess
import time
from collections import Counter
from pathlib import Path

import semdrift
from semdrift import fit_profile, score
from semdrift.io import write_model
from semdrift.models import Config

from benchmark.fault_spec import load_faults
from benchmark.verify_live import ROOT, SERVICES, LiveStack, distribution, dump, validators


SIZES = (50, 100, 500)
DETECTORS = ("permissive", "strict", "semdrift")


def benign_seeds(count=20):
    return [
        int.from_bytes(hashlib.sha256(f"semdrift-phase3-benign-v1|{index}".encode()).digest()[:8], "big") % 2**63
        for index in range(count)
    ]


def wilson(successes, trials):
    if trials <= 0 or not 0 <= successes <= trials:
        raise ValueError("Invalid binomial counts")
    z = 1.959963984540054
    rate = successes / trials
    denominator = 1 + z * z / trials
    center = (rate + z * z / (2 * trials)) / denominator
    radius = z * math.sqrt(rate * (1 - rate) / trials + z * z / (4 * trials * trials)) / denominator
    return max(0.0, center - radius), min(1.0, center + radius)


def confusion(positives, negatives):
    """Exposure-conditioned positives; abstentions are nonalerts, not clean passes."""
    exposed = [row for row in positives if row["changed_responses"] > 0]
    tp = sum(row["alert"] for row in exposed)
    fp = sum(row["alert"] for row in negatives)
    fn = len(exposed) - tp
    abstained = sum(row["status"] == "inconclusive" for row in negatives)
    return {
        "attempted_positives": len(positives), "exposed_positives": len(exposed),
        "unexposed": len(positives) - len(exposed), "negative_trials": len(negatives),
        "tp": tp, "fp": fp, "fn": fn, "tn": len(negatives) - fp - abstained,
        "positive_inconclusive": sum(row["status"] == "inconclusive" for row in exposed),
        "negative_inconclusive": abstained,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / len(exposed) if exposed else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
        "planned_run_detection_rate": tp / len(positives) if positives else None,
    }


def summarize(rows, sizes=SIZES):
    metrics, fpr = [], []
    categories = sorted({row["category"] for row in rows if row["kind"] == "fault"})
    groups = [
        ("overall", lambda row: True),
        ("observable_only", lambda row: row["stratum"] != "observability_bound"),
        *[(category, lambda row, c=category: row["category"] == c) for category in categories],
        *[(s, lambda row, s=s: row["stratum"] == s) for s in ("clear", "subtle", "observability_bound")],
    ]
    for size in sizes:
        for detector in DETECTORS:
            selected = [row for row in rows if row["n"] == size and row["detector"] == detector]
            positives = [row for row in selected if row["kind"] == "fault"]
            negatives = [row for row in selected if row["kind"] == "benign"]
            for name, predicate in groups:
                metrics.append({
                    "n": size, "detector": detector, "group": name,
                    **confusion([row for row in positives if predicate(row)], negatives),
                })
            if negatives:
                false_alarms = sum(row["alert"] for row in negatives)
                low, high = wilson(false_alarms, len(negatives))
                fpr.append({
                    "n": size, "detector": detector, "false_alarms": false_alarms,
                    "trials": len(negatives), "fpr": false_alarms / len(negatives),
                    "wilson_95_low": low, "wilson_95_high": high,
                    "inconclusive": sum(row["status"] == "inconclusive" for row in negatives),
                })
    return metrics, fpr


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"No data for {path}")
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def source_hashes():
    paths = []
    for directory in ("benchmark", "detector/proxy-ts", "detector/engine-py", "eval", "tests"):
        for path in (ROOT / directory).rglob("*"):
            if any(part in {".venv", "node_modules", "dist", "build", ".gradle", "__pycache__", "results"} for part in path.parts):
                continue
            if path.is_file() and (path.suffix in {".py", ".ts", ".kt", ".kts", ".json", ".yaml", ".yml", ".toml", ".txt"} or path.name == "Dockerfile"):
                paths.append(path)
    return {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(paths)}


def fit_baselines(capture, sizes=SIZES):
    profiles, timings = {}, {}
    for size in sizes:
        profiles[size] = {}
        start = time.perf_counter()
        for service in SERVICES:
            profiles[size][service] = fit_profile(capture["traces"][service][:size])
        timings[size] = (time.perf_counter() - start) * 1000
        for service, profile in profiles[size].items():
            write_model(capture["directory"] / "profiles" / str(size) / f"{service}.json", profile)
    return profiles, timings


def evaluate(capture, profiles, profile_times, fault=None, sizes=SIZES):
    rows, latency = [], []
    schema_validators = {
        "permissive": validators("responses.schema.json"),
        "strict": validators("strict-responses.schema.json"),
    }
    for size in sizes:
        metadata = {
            "run": capture["directory"].name, "seed": capture["seed"], "n": size,
            "kind": "fault" if fault else "benign",
            "fault_id": fault["id"] if fault else "",
            "category": fault["category"] if fault else "",
            "stratum": fault["evaluation"]["stratum"] if fault else "",
            "family": fault["evaluation"]["family"] if fault else "",
            "changed_responses": sum(capture["exposure_by_request"][:size]),
        }
        duration = {}
        for detector in DETECTORS:
            start = time.perf_counter()
            reports = {}
            rejected = 0
            if detector == "semdrift":
                for service in SERVICES:
                    reports[service] = score(profiles[size][service], capture["traces"][service][:size])
                status = (
                    "drift" if any(r.status == "drift" for r in reports.values()) else
                    "inconclusive" if any(r.status == "inconclusive" for r in reports.values()) else "no_drift"
                )
            else:
                rejected = sum(
                    not schema_validators[detector][service].is_valid(record.body)
                    for service in SERVICES for record in capture["traces"][service][:size]
                )
                status = "drift" if rejected else "no_drift"
            duration[detector] = (time.perf_counter() - start) * 1000
            localized = None
            if detector == "semdrift" and fault:
                localized = any(
                    set(finding.paths) & set(fault["oracle"]["affected_paths"])
                    for finding in reports[fault["target"]["service"]].findings
                )
            rows.append({
                **metadata, "detector": detector, "status": status, "alert": status == "drift",
                "target_localized": localized, "rejected_boundary_responses": rejected,
                "evaluation_ms": duration[detector],
            })
            for service, report in reports.items():
                write_model(capture["directory"] / "reports" / str(size) / f"{service}.json", report)
        client = capture["client_rows"][:size]
        deltas = distribution([row["paired_delta_ms"] for row in client])
        latency.append({
            **metadata,
            "direct_p50_ms": distribution([row["direct_ms"] for row in client])["p50"],
            "captured_p50_ms": distribution([row["captured_ms"] for row in client])["p50"],
            "paired_delta_mean_ms": deltas["mean"], "paired_delta_p50_ms": deltas["p50"],
            "paired_delta_p95_ms": deltas["p95"],
            "paired_delta_total_ms": deltas["sum"],
            "engine_fit_ms": profile_times[size], "engine_score_ms": duration["semdrift"],
            "permissive_validation_ms": duration["permissive"], "strict_validation_ms": duration["strict"],
            "full_500_capture_wall_ms": capture["capture_wall_ms"],
            "activation_ms": capture["activation_ms"],
        })
    return rows, latency


def save_results(output, rows, timings, complete, sizes=SIZES):
    metrics, fpr = summarize(rows, sizes)
    write_csv(output / "decisions.csv", rows)
    write_csv(output / "metrics.csv", metrics)
    write_csv(output / "latency.csv", timings)
    if fpr:
        write_csv(output / "fpr.csv", fpr)
    # Each row here summarizes run-level measurements, not pooled request quantiles.
    latency_summary = []
    for size in sizes:
        for kind in ("fault", "benign"):
            selected = [row for row in timings if row["n"] == size and row["kind"] == kind]
            if selected:
                latency_summary.append({
                    "n": size, "kind": kind, "runs": len(selected),
                    **{
                        "median_run_" + field: distribution([row[field] for row in selected])["p50"]
                        for field in ("paired_delta_p50_ms", "paired_delta_p95_ms", "engine_fit_ms", "engine_score_ms")
                    },
                })
    write_csv(output / "latency-summary.csv", latency_summary)
    dump(output / "summary.json", {
        "complete": complete, "metrics": metrics, "fpr": fpr, "latency": latency_summary,
        "methodology": {
            "decision_unit": "One deployment run; alert if any of three boundaries alerts. Localization is separate.",
            "positives": "Only exposed runs enter primary confusion metrics; planned-run detection includes unexposed attempts.",
            "negatives": "20 independently seeded baseline/candidate pairs per N, not individual responses.",
            "category_precision": "Each category uses the same benign controls; category negative counts must not be summed.",
            "undefined_precision": "null/blank when no alerts, not an invented zero or one.",
            "prefixes": "N=50,100,500 are nested prefixes of 500 live requests; not independent sample-size experiments.",
            "inconclusive": "Conservative nonalerts for positive recall; reported separately and never called clean negatives.",
            "confidence_interval": "Two-sided 95% Wilson score interval for run-level benign alert probability.",
            "observability": "Bound cases share the independent-uniform hash population assumption; chance alerts do not refute it.",
            "privacy": "pseudonymization, not universal anonymity",
            "latency": "Sequential alternating direct/proxy pairs, no warmup removal. Prefix quantiles are measured client overhead; full capture wall time is for 500, not an N-request CI run.",
            "generalization": "Synthetic development benchmark; one positive seed, related mechanism families, no held-out calibration or real-world provenance.",
        },
    })


def frozen_controls(directory, sizes):
    """Verify unchanged semantic inputs and load explicitly shared negative trials."""
    manifest = json.loads((directory / "manifest.json").read_text())
    inventory = json.loads((directory / "artifact-sha256.json").read_text())
    for relative, expected in inventory.items():
        path = directory / relative
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError(f"Invalid artifact path: {relative}")
        if relative == "compose.log" and not path.exists():
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Original artifact changed: {relative}")
    if manifest["status"] != "complete" or Config().model_dump() != manifest["config"]:
        raise ValueError("Original run is incomplete or detector thresholds changed")
    protected = {
        path: value for path, value in manifest["source_sha256"].items()
        if path.startswith(("benchmark/services/", "benchmark/faults/", "benchmark/schema/",
                            "benchmark/contracts/", "detector/proxy-ts/"))
        or path in ("benchmark/fault_spec.py", "benchmark/replay.py", "benchmark/runtime_plan.py",
                    "benchmark/docker-compose.yml", "benchmark/compose.capture.yml")
        or (path.startswith("detector/engine-py/src/semdrift/")
            and Path(path).name not in ("cli.py", "io.py"))
    }
    for relative, expected in protected.items():
        if hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Frozen detector/catalog/service source changed: {relative}")
        if relative.startswith("detector/engine-py/src/semdrift/"):
            loaded = Path(semdrift.__file__).parent / Path(relative).relative_to("detector/engine-py/src/semdrift")
            if hashlib.sha256(loaded.read_bytes()).hexdigest() != expected:
                raise ValueError(f"Loaded detector differs from frozen source: {relative}")
    for package, version in manifest["versions"].items():
        name = "semdrift-contracts" if package == "semdrift-engine" else package
        if importlib.metadata.version(name) != version:
            raise ValueError(f"Frozen dependency version changed: {package}")
    faults = load_faults(ROOT / "benchmark/faults")
    catalog = {key: {"target": f["target"], "category": f["category"], **f["evaluation"]}
               for key, f in faults.items()}
    if catalog != manifest["catalog"]:
        raise ValueError("Frozen fault catalog changed")
    with (directory / "decisions.csv").open(newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if r["kind"] == "benign" and int(r["n"]) in sizes]
    for row in rows:
        for field in ("seed", "n", "changed_responses", "rejected_boundary_responses"):
            row[field] = int(row[field])
        row["evaluation_ms"] = float(row["evaluation_ms"])
        if row["alert"] not in ("True", "False"):
            raise ValueError("Invalid frozen control decision")
        row["alert"] = row["alert"] == "True"
        row["target_localized"] = None
    expected = {(seed, size, detector) for seed in manifest["benign_seeds"]
                for size in sizes for detector in DETECTORS}
    actual = {(r["seed"], r["n"], r["detector"]) for r in rows}
    if len(manifest["benign_seeds"]) != 20 or actual != expected or len(rows) != len(expected):
        raise ValueError("Incomplete or duplicated frozen benign control matrix")
    return manifest, rows, protected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "eval/results/phase3-v1")
    parser.add_argument("--context")
    parser.add_argument("--project")
    parser.add_argument("--port-base", type=int, default=18080)
    parser.add_argument("--positive-seed", type=int, default=20261206)
    parser.add_argument("--sizes", nargs="+", type=int, choices=SIZES, default=SIZES)
    parser.add_argument("--reuse-benign-controls", type=Path,
                        help="Reuse verified original controls; do not capture new benign traffic.")
    args = parser.parse_args()
    sizes = tuple(sorted(set(args.sizes)))
    faults = load_faults(ROOT / "benchmark/faults")
    if len(faults) != 50 or set(Counter(f["category"] for f in faults.values()).values()) != {10}:
        raise ValueError("The full benchmark requires exactly ten faults in each of five categories")
    seeds = benign_seeds()
    if len(set(seeds)) != 20 or args.positive_seed in seeds:
        raise ValueError("Seed sets must be disjoint")
    controls, control_provenance = [], None
    if args.reuse_benign_controls:
        original, controls, protected = frozen_controls(args.reuse_benign_controls, sizes)
        if original["benign_seeds"] != seeds:
            raise ValueError("Original controls use a different benign seed protocol")
        control_provenance = {
            "directory": str(args.reuse_benign_controls.resolve().relative_to(ROOT)),
            "decisions_sha256": hashlib.sha256((args.reuse_benign_controls / "decisions.csv").read_bytes()).hexdigest(),
            "protected_source_sha256": protected,
            "policy": "Same twenty original negative trials shared across positive seeds; not new independent controls.",
        }
    # The manifest is frozen before observing this run's outcomes.
    manifest = {
        "protocol": "phase3-positive-replication-v1" if controls else "phase3-v1",
        "status": "running", "sizes": sizes, "reused_benign_controls": control_provenance,
        "positive_seed": args.positive_seed, "benign_seeds": seeds,
        "config": Config().model_dump(), "source_sha256": source_hashes(),
        "catalog": {
            key: {"target": f["target"], "category": f["category"], **f["evaluation"]}
            for key, f in faults.items()
        },
        "versions": {
            p: importlib.metadata.version(p)
            for p in ("semdrift-contracts", "numpy", "scipy", "jsonschema", "rfc3339-validator", "pydantic", "PyYAML")
        },
        "python": platform.python_version(), "platform": platform.platform(),
        "baseline_ids": [1, 500], "candidate_ids": [501, 1000],
        "seed_derivation": "first 64 SHA256 bits of semdrift-phase3-benign-v1|i modulo 2^63, i=0..19",
        "checkout_head": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
        "checkout_status": subprocess.check_output(["git", "-C", str(ROOT), "status", "--porcelain"], text=True).splitlines(),
        "revision_note": "Source hashes identify the executed working tree; HEAD alone is not an exact revision when dirty.",
    }
    stack = LiveStack(args.output_dir, args.context, args.project, args.port_base, args.positive_seed)
    output = stack.output
    manifest["project"] = stack.project
    dump(output / "manifest.json", manifest)
    rows, timings = list(controls), []
    if controls:
        write_csv(output / "reused-benign-decisions.csv", controls)
    start = time.perf_counter()
    try:
        build_start = time.perf_counter()
        stack.command(["build"])
        manifest["build_ms"] = (time.perf_counter() - build_start) * 1000
        baseline = stack.capture("positive-baseline", 1, 500)
        image_ids = subprocess.check_output(stack.compose + ["images", "-q"], env=stack.environment, text=True).split()
        images = json.loads(subprocess.check_output(stack.docker + ["image", "inspect", *sorted(set(image_ids))], text=True))
        manifest["images"] = [{"id": image["Id"], "repo_digests": image.get("RepoDigests", [])} for image in images]
        profiles, fit_times = fit_baselines(baseline, sizes)
        dump(output / "manifest.json", manifest)
        for fault_id, fault in sorted(faults.items()):
            captured = stack.capture(fault_id, 501, 500, fault)
            decisions, latency = evaluate(captured, profiles, fit_times, fault, sizes)
            rows.extend(decisions)
            timings.extend(latency)
            save_results(output, rows, timings, False, sizes)
            detected = [r["n"] for r in decisions if r["detector"] == "semdrift" and r["alert"]]
            print(f"{fault_id}: exposed={captured['changed_responses']}/500; SemDrift alerts at N={detected}", flush=True)
        for index, seed in enumerate([] if controls else seeds):
            baseline = stack.capture(f"benign-{index:02}-baseline", 1, 500, seed=seed)
            profiles, fit_times = fit_baselines(baseline, sizes)
            captured = stack.capture(f"benign-{index:02}-candidate", 501, 500, seed=seed)
            decisions, latency = evaluate(captured, profiles, fit_times, sizes=sizes)
            rows.extend(decisions)
            timings.extend(latency)
            save_results(output, rows, timings, False, sizes)
            print(f"benign seed {index + 1}/20: alerts={sum(row['alert'] for row in decisions)}", flush=True)
        if source_hashes() != manifest["source_sha256"]:
            raise RuntimeError("Source changed during evaluation; results cannot be marked complete")
        if args.reuse_benign_controls:
            frozen_controls(args.reuse_benign_controls, sizes)
        if len(rows) != (50 + 20) * len(sizes) * len(DETECTORS) or len({
            (row["run"], row["n"], row["detector"]) for row in rows
        }) != len(rows):
            raise RuntimeError("Incomplete decision matrix")
        save_results(output, rows, timings, True, sizes)
        manifest["status"] = "complete"
    except BaseException as error:
        manifest["status"] = "failed"
        manifest["error"] = type(error).__name__
        raise
    finally:
        try:
            stack.close()
        except BaseException:
            manifest["status"] = "cleanup_failed"
            raise
        finally:
            manifest["total_wall_ms_including_cleanup"] = (time.perf_counter() - start) * 1000
            dump(output / "manifest.json", manifest)
    print(json.dumps({"complete": True, "output": str(output), "decision_rows": len(rows)}, indent=2))


if __name__ == "__main__":
    main()
