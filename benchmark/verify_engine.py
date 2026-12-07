"""Collect live baseline payloads, then check offline fault replay and a benign split."""

import argparse
import hashlib
import importlib.metadata
import json
import platform
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

from jsonschema import Draft202012Validator, FormatChecker

from semdrift import Trace, fit_profile, score
from semdrift.io import write_model

from .fault_spec import initial_faults
from .replay import apply_mutations


ROOT = Path(__file__).resolve().parents[1]
BOUNDARIES = {
    "order-kotlin": "getOrder",
    "ml-python": "predict",
    "gateway-ts": "getQuote",
}


def trace_file(path, records):
    path.write_text("".join(record.model_dump_json() + "\n" for record in records))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, help="Record the configured Compose seed; does not change a running service")
    args = parser.parse_args()
    output = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    contracts = json.loads((ROOT / "benchmark/contracts/responses.schema.json").read_text())
    strict = json.loads((ROOT / "benchmark/contracts/strict-responses.schema.json").read_text())

    def validator(definitions, service):
        return Draft202012Validator(
            {"$ref": f"#/$defs/{service}", "$defs": definitions["$defs"]}, format_checker=FormatChecker(),
        )

    gateway_validator = validator(strict, "gateway-ts")

    def fetch(order_id):
        with urlopen(f"{args.base_url.rstrip('/')}/orders/{order_id}/quote", timeout=10) as response:
            if response.status != 200:
                raise ValueError(f"Order {order_id}: unexpected HTTP {response.status}")
            body = json.load(response)
        gateway_validator.validate(body)
        return body

    with ThreadPoolExecutor(max_workers=8) as executor:
        quotes = list(executor.map(fetch, range(1, 1001)))
    records = {
        service: [
            Trace(service=service, operation=operation, body=(
                quote["order"] if service == "order-kotlin" else
                quote["prediction"] if service == "ml-python" else quote
            ))
            for quote in quotes
        ]
        for service, operation in BOUNDARIES.items()
    }
    profiles = {}
    benign = {}
    for service, traces in records.items():
        baseline, candidate = traces[:500], traces[500:]
        trace_file(output / f"{service}.baseline.jsonl", baseline)
        trace_file(output / f"{service}.benign.jsonl", candidate)
        profiles[service] = fit_profile(baseline)
        write_model(output / f"{service}.profile.json", profiles[service])
        report = score(profiles[service], candidate)
        write_model(output / f"{service}.benign.report.json", report)
        benign[service] = {"status": report.status, "findings": len(report.findings), "hypotheses": report.hypotheses_tested}
    outcomes = {}
    for fault_id, fault in initial_faults(ROOT / "benchmark/faults").items():
        service = fault["target"]["service"]
        wire = validator(contracts, service)
        strict_wire = validator(strict, service)
        mutated = []
        changed_count = 0
        strict_rejected = 0
        # The engine receives only the boundary and mutated body, never the fault/oracle.
        for original in records[service][500:]:
            body = apply_mutations(original.body, fault["mutations"])
            wire.validate(body)
            strict_rejected += not strict_wire.is_valid(body)
            changed_count += body != original.body
            mutated.append(Trace(service=service, operation=original.operation, body=body))
        if not changed_count:
            raise ValueError(f"{fault_id}: no responses were changed")
        trace_file(output / f"{fault_id}.candidate.jsonl", mutated)
        report = score(profiles[service], mutated)
        write_model(output / f"{fault_id}.report.json", report)
        localized = any(set(finding.paths) & set(fault["oracle"]["affected_paths"]) for finding in report.findings)
        conditional = any(finding.rule == "conditional_numeric" for finding in report.findings)
        outcomes[fault_id] = {
            "status": report.status, "localized": localized, "changed_responses": changed_count,
            "strict_rejected_responses": strict_rejected,
            "rules": sorted({finding.rule for finding in report.findings}),
            "passed": report.status == "drift" and localized and (fault_id != "SD-ENUM-001" or conditional),
        }
    source_files = [
        *sorted((ROOT / "detector/engine-py/src").rglob("*.py")),
        *sorted((ROOT / "benchmark/services/order-kotlin/src/main").rglob("*.kt")),
        *sorted((ROOT / "benchmark/faults").glob("*.yaml")),
        *sorted((ROOT / "benchmark/contracts").glob("*.json")),
        ROOT / "benchmark/schema/fault-catalog.schema.json",
        ROOT / "benchmark/fault_spec.py", ROOT / "benchmark/replay.py", Path(__file__),
        ROOT / "detector/engine-py/pyproject.toml", ROOT / "benchmark/docker-compose.yml",
    ]
    summary = {
        "mode": "live baseline collection; offline target-boundary mutation replay (not live injection)",
        "baseline_ids": [1, 500], "candidate_ids": [501, 1000],
        "declared_generator_seed": args.seed,
        "config": next(iter(profiles.values())).config.model_dump(),
        "benign": benign,
        "observed_false_positive_surface_count": sum(value["status"] == "drift" for value in benign.values()),
        "negative_workload_splits": 1,
        "caveat": "Three correlated boundaries from one deterministic split do not establish population FPR=0.",
        "faults": outcomes,
        "detected_faults": sum(value["passed"] for value in outcomes.values()),
        "baseline_numeric_summaries": {
            field.path: field.numeric_summary for field in profiles["order-kotlin"].fields if field.numbers
        },
        "versions": {package: importlib.metadata.version(package) for package in ("semdrift-contracts", "numpy", "scipy", "pydantic")},
        "python": platform.python_version(),
        "platform": platform.platform(),
        "source_sha256": {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in source_files},
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"benign": benign, "detected_faults": summary["detected_faults"], "total_faults": len(outcomes)}, indent=2))
    return 0 if all(value["passed"] for value in outcomes.values()) and all(value["status"] == "no_drift" for value in benign.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
