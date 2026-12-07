"""Verify the initial catalog over inline HTTP proxies, not offline replay.

Creates an isolated Compose project, captures one baseline, a benign split and
one live fault per run, exports sanitized traces, and removes only its project.
"""

import argparse
import copy
import csv
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import socket
import subprocess
import time
import uuid
from pathlib import Path
from urllib.request import urlopen

import numpy as np
from jsonschema import Draft202012Validator, FormatChecker

from semdrift import fit_profile, score
from semdrift.io import read_json, read_traces, write_model

from .fault_spec import initial_faults
from .replay import apply_mutations
from .runtime_plan import compile_plan


ROOT = Path(__file__).resolve().parents[1]
SERVICES = ("order-kotlin", "ml-python", "gateway-ts")
PROXIES = ("order-proxy", "ml-proxy", "gateway-proxy")


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def distribution(values):
    return {
        "n": len(values), "mean": float(np.mean(values)),
        "p50": float(np.percentile(values, 50)), "p95": float(np.percentile(values, 95)),
        "max": float(max(values)), "sum": float(sum(values)),
    }


def expected_quote(direct, fault):
    """Independent application oracle; never used to generate captured traffic."""
    expected = copy.deepcopy(direct)
    if fault is None:
        return expected
    service = fault["target"]["service"]
    if service == "gateway-ts":
        return apply_mutations(expected, fault["mutations"])
    field = "order" if service == "order-kotlin" else "prediction"
    expected[field] = apply_mutations(expected[field], fault["mutations"])
    if service == "order-kotlin":
        order = expected["order"]
        amount = order["total"] * 0.04
        expected["prediction"] = {
            "risk_score": order["risk_score"], "prediction": round(amount, 6),
            "lower_bound": round(amount * 0.8, 6), "upper_bound": round(amount * 1.2, 6),
        }
        expected["latency_ms"] = order["latency_ms"]
    return expected


def fetch(port, order_id):
    start = time.perf_counter()
    with urlopen(f"http://127.0.0.1:{port}/orders/{order_id}/quote", timeout=10) as response:
        if response.status != 200:
            raise ValueError(f"Unexpected HTTP status: {response.status}")
        payload = read_json(response.read().decode("utf-8"))
    return payload, (time.perf_counter() - start) * 1000


def validators(filename):
    definitions = read_json((ROOT / "benchmark/contracts" / filename).read_text())["$defs"]
    return {
        service: Draft202012Validator(
            {"$ref": f"#/$defs/{service}", "$defs": definitions}, format_checker=FormatChecker(),
        ) for service in SERVICES
    }


def verify_capture(traces_dir, count, fault, expected_changes=None):
    traces, timing, strict_rejected = {}, {}, {}
    permissive = validators("responses.schema.json")
    strict = validators("strict-responses.schema.json")
    hashes = set()
    for service in SERVICES:
        directory = traces_dir / service
        records = read_traces(directory / "responses.jsonl")
        rows = [read_json(line) for line in (directory / "timings.jsonl").read_text().splitlines()]
        if len(records) != count or len(rows) != count:
            raise ValueError(f"{service}: missing or extra capture records")
        active = fault is not None and fault["target"]["service"] == service
        expected = (count if expected_changes is None else expected_changes) if active else 0
        if sum(row["mutated"] for row in rows) != expected:
            raise ValueError(f"{service}: live mutations did not match the execution plan")
        for record in records:
            permissive[service].validate(record.body)
        strict_rejected[service] = sum(not strict[service].is_valid(record.body) for record in records)
        hashes.update(row["plan_sha256"] for row in rows)
        timing[service] = {
            metric: distribution([row[metric] for row in rows])
            for metric in ("upstream_ms", "request_buffer_ms", "transform_ms", "capture_ms", "proxy_exclusive_ms")
        }
        traces[service] = records
    if len(hashes) != 1:
        raise ValueError("Proxies ran different execution plans")
    requests = [
        read_json(line) for line in (traces_dir / "ml-python/requests.jsonl").read_text().splitlines()
    ]
    if len(requests) != count:
        raise ValueError("Missing downstream request captures")
    for order, request, prediction, gateway in zip(
        traces["order-kotlin"], requests, traces["ml-python"], traces["gateway-ts"], strict=True,
    ):
        if order.body != request["body"]:
            raise ValueError("The ML consumer did not receive the captured order")
        if gateway.body["order"] != order.body or gateway.body["prediction"] != prediction.body:
            raise ValueError("Captured downstream responses did not propagate through the gateway")
    return traces, timing, strict_rejected, next(iter(hashes))


class LiveStack:
    """Owns only a newly created Compose project; never adopts existing resources."""

    def __init__(self, output, context=None, project=None, port_base=18080, seed=20261206):
        self.output = Path(output).resolve()
        self.project = project or f"semdrift-live-{uuid.uuid4().hex[:12]}"
        self.port_base = port_base
        self.seed = seed
        self.active_seed = None
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", self.project):
            raise ValueError("Invalid Compose project name")
        if not 1024 <= port_base <= 65533 or not -(2**63) <= seed < 2**63:
            raise ValueError("Invalid port range or seed")
        for port in range(port_base, port_base + 3):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", port))
        self.docker = ["docker"] + (["--context", context] if context else [])
        for resource in (["ps", "-aq"], ["volume", "ls", "-q"], ["network", "ls", "-q"]):
            existing = subprocess.check_output(
                self.docker + resource + ["--filter", f"label=com.docker.compose.project={self.project}"], text=True,
            )
            if existing.strip():
                raise ValueError(f"Refusing to reuse existing Compose project: {self.project}")
        self.output.mkdir(parents=True, exist_ok=False)
        self.environment = {
            **os.environ,
            "SEMDRIFT_SEED": str(seed), "SEMDRIFT_PORT": str(port_base),
            "SEMDRIFT_CAPTURE_PORT": str(port_base + 1), "SEMDRIFT_DIRECT_PORT": str(port_base + 2),
            "CAPTURE_RUN_ID": uuid.uuid4().hex, "RUNTIME_PLAN": json.dumps(compile_plan(), separators=(",", ":")),
        }
        self.compose = self.docker + [
            "compose", "-p", self.project, "-f", str(ROOT / "benchmark/docker-compose.yml"),
            "-f", str(ROOT / "benchmark/compose.capture.yml"),
        ]

    def command(self, arguments):
        with (self.output / "compose.log").open("a") as log:
            result = subprocess.run(self.compose + arguments, env=self.environment, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError(f"Compose {' '.join(arguments)} failed; see {self.output / 'compose.log'}")

    def close(self):
        self.command(["down", "--volumes", "--remove-orphans"])

    def capture(self, name, first, count, fault=None, seed=None):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
            raise ValueError("Invalid capture directory name")
        if not 1 <= first <= first + count - 1 <= 1000:
            raise ValueError("Unsupported workload ID range")
        seed = self.seed if seed is None else seed
        if not -(2**63) <= seed < 2**63:
            raise ValueError("Invalid seed")
        run_start = time.perf_counter()
        directory = self.output / name
        directory.mkdir()
        plan = compile_plan(fault["id"] if fault else None)
        self.environment.update(
            RUNTIME_PLAN=json.dumps(plan, separators=(",", ":")),
            CAPTURE_RUN_ID=uuid.uuid4().hex, SEMDRIFT_SEED=str(seed),
        )
        dump(directory / "execution-plan.json", plan)
        activation_start = time.perf_counter()
        if self.active_seed != seed:
            self.command(["up", "-d", "--wait", "--wait-timeout", "180"])
        else:
            self.command(["up", "-d", "--no-deps", "--force-recreate", "--wait", "--wait-timeout", "60", *PROXIES])
        self.active_seed = seed
        activation_ms = (time.perf_counter() - activation_start) * 1000
        client_rows, changes = [], []
        traffic_start = time.perf_counter()
        for index, order_id in enumerate(range(first, first + count)):
            if index % 2:
                actual, captured_ms = fetch(self.port_base + 1, order_id)
                direct, direct_ms = fetch(self.port_base + 2, order_id)
            else:
                direct, direct_ms = fetch(self.port_base + 2, order_id)
                actual, captured_ms = fetch(self.port_base + 1, order_id)
            expected = expected_quote(direct, fault)
            if actual != expected:
                raise ValueError(f"{name}, request {index}: live response or downstream inference mismatch")
            service = fault["target"]["service"] if fault else "gateway-ts"
            field = {"order-kotlin": "order", "ml-python": "prediction"}.get(service)
            changes.append((expected[field] != direct[field]) if field else expected != direct)
            client_rows.append({
                "request_index": index, "direct_ms": direct_ms, "captured_ms": captured_ms,
                "paired_delta_ms": captured_ms - direct_ms,
            })
        traffic_ms = (time.perf_counter() - traffic_start) * 1000
        with (directory / "client-latency.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(client_rows[0]))
            writer.writeheader()
            writer.writerows(client_rows)
        self.command(["cp", f"gateway-proxy:/data/{self.environment['CAPTURE_RUN_ID']}", str(directory / "traces")])
        decode_start = time.perf_counter()
        traces, timings, strict_rejected, plan_hash = verify_capture(
            directory / "traces", count, fault, sum(changes),
        )
        decode_ms = (time.perf_counter() - decode_start) * 1000
        if fault:
            expected_rejected = sum(changes) if fault["evaluation"]["strict"] == "rejects_changed_payloads" else 0
            if strict_rejected[fault["target"]["service"]] != expected_rejected:
                raise ValueError(f"{name}: strict-validation tag disagrees with live payloads")
        result = {
            "seed": seed, "samples": count, "changed_responses": sum(changes),
            "exposure_by_request": changes, "plan_sha256": plan_hash,
            "activation_ms": activation_ms, "traffic_ms": traffic_ms,
            "capture_decode_and_validation_ms": decode_ms,
            "capture_wall_ms": (time.perf_counter() - run_start) * 1000,
            "proxy_timing_ms": timings, "strict_rejected_responses": strict_rejected,
            "client_timing_ms": {
                key: distribution([row[key] for row in client_rows])
                for key in ("direct_ms", "captured_ms", "paired_delta_ms")
            },
            "wire_equivalence_verified": True, "downstream_request_capture_verified": True,
        }
        dump(directory / "capture.json", result)
        return {**result, "traces": traces, "directory": directory, "client_rows": client_rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True, help="Must not already exist")
    parser.add_argument("--context", help="Explicit Docker context; never changes the active context")
    parser.add_argument("--project", default=f"semdrift-live-{uuid.uuid4().hex[:12]}")
    parser.add_argument("--port-base", type=int, default=18080)
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--samples", type=int, default=500, help="Even N in 100..500; conditional checks require >=50/cohort")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", args.project):
        parser.error("Invalid Compose project name")
    if not 1024 <= args.port_base <= 65533 or not -(2**63) <= args.seed < 2**63:
        parser.error("Invalid port range or signed 64-bit seed")
    if not 100 <= args.samples <= 500 or args.samples % 2:
        parser.error("--samples must be even and in 100..500")
    stack = LiveStack(args.output_dir, args.context, args.project, args.port_base, args.seed)
    output = stack.output
    command = stack.command

    faults = initial_faults(ROOT / "benchmark/faults")
    profiles = {}
    outcomes = {}
    start_all = time.perf_counter()
    summary = {
        "mode": "live HTTP injection and sanitized inline capture; replay is an assertion oracle only",
        "project": args.project, "seed": args.seed, "samples_per_run": args.samples,
        "baseline_ids": [1, args.samples], "candidate_ids": [501, 500 + args.samples],
        "negative_workload_splits": 1,
        "caveat": "One deterministic benign split and three correlated boundaries do not establish population FPR=0.",
        "latency_method": (
            "Sequential paired direct/proxied requests, alternating which goes first. "
            "Client latency includes network/body decode; no load or warmup correction. "
            "Exclusive proxy instrumentation excludes upstream wait, timing-log write and final socket send. "
            "Paired deltas include the complete three-proxy chain and may be negative due to noise. "
            "Faulted versus direct deltas also include changed application work, not just instrumentation."
        ),
        "versions": {
            package: importlib.metadata.version(package)
            for package in ("semdrift-contracts", "numpy", "scipy", "pydantic", "jsonschema", "rfc3339-validator")
        },
        "python": platform.python_version(), "platform": platform.platform(),
        "runs": outcomes,
    }
    try:
        build_start = time.perf_counter()
        command(["build"])
        summary["build_ms"] = (time.perf_counter() - build_start) * 1000
        for name, fault in [("baseline", None), ("benign", None), *faults.items()]:
            run_start = time.perf_counter()
            first = 1 if name == "baseline" else 501
            captured = stack.capture(name, first, args.samples, fault)
            run_dir, traces = captured["directory"], captured["traces"]
            proxy_timing = captured["proxy_timing_ms"]
            strict_rejected, plan_hash = captured["strict_rejected_responses"], captured["plan_sha256"]
            reports = {}
            engine_ms = {}
            for service in SERVICES:
                engine_start = time.perf_counter()
                if name == "baseline":
                    profile = fit_profile(traces[service])
                    engine_ms[service] = (time.perf_counter() - engine_start) * 1000
                    profiles[service] = profile
                    write_model(run_dir / f"{service}.profile.json", profile)
                else:
                    report = score(profiles[service], traces[service])
                    engine_ms[service] = (time.perf_counter() - engine_start) * 1000
                    write_model(run_dir / f"{service}.report.json", report)
                    reports[service] = report
            if fault is None:
                passed = all(report.status == "no_drift" for report in reports.values())
                localized = None
            else:
                target_report = reports[fault["target"]["service"]]
                localized = any(
                    set(finding.paths) & set(fault["oracle"]["affected_paths"])
                    for finding in target_report.findings
                )
                conditional = any(finding.rule == "conditional_numeric" for finding in target_report.findings)
                passed = target_report.status == "drift" and localized and (
                    fault["oracle"]["required_evidence"] != "conditional" or conditional
                )
            outcomes[name] = {
                "passed": passed, "localized": localized,
                "wire_equivalence_verified": True, "downstream_request_capture_verified": True,
                "plan_sha256": plan_hash,
                "strict_rejected_responses": strict_rejected,
                "reports": {
                    service: {"status": report.status, "rules": sorted({f.rule for f in report.findings})}
                    for service, report in reports.items()
                },
                "proxy_timing_ms": proxy_timing,
                "client_timing_ms": {
                    key: distribution([row[key] for row in captured["client_rows"]])
                    for key in ("direct_ms", "captured_ms", "paired_delta_ms")
                },
                "engine_operation": "fit" if name == "baseline" else "score",
                "engine_ms": engine_ms, "capture_decode_and_validation_ms": captured["capture_decode_and_validation_ms"],
                "activation_ms": captured["activation_ms"], "traffic_ms": captured["traffic_ms"],
                "run_wall_ms": (time.perf_counter() - run_start) * 1000,
            }
            dump(run_dir / "result.json", outcomes[name])
            print(f"{name}: {'PASS' if passed else 'FAIL'}; engine={sum(engine_ms.values()):.1f} ms", flush=True)
            dump(output / "summary.json", summary)
        source_files = [
            *sorted((ROOT / "detector/proxy-ts/src").glob("*.ts")),
            *sorted((ROOT / "detector/engine-py/src/semdrift").glob("*.py")),
            *sorted((ROOT / "benchmark/faults").glob("*.yaml")),
            *sorted((ROOT / "benchmark/contracts").glob("*.json")),
            *sorted((ROOT / "benchmark/services/order-kotlin/src/main").rglob("*.kt")),
            ROOT / "benchmark/services/ml-python/app.py",
            ROOT / "benchmark/services/gateway-ts/src/server.ts",
            ROOT / "benchmark/compose.capture.yml", ROOT / "benchmark/docker-compose.yml",
            ROOT / "detector/proxy-ts/package-lock.json", ROOT / "detector/proxy-ts/Dockerfile",
            ROOT / "benchmark/schema/fault-catalog.schema.json",
            ROOT / "benchmark/runtime_plan.py", ROOT / "benchmark/replay.py",
            ROOT / "benchmark/fault_spec.py", Path(__file__),
        ]
        summary["source_sha256"] = {
            str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in source_files
        }
        summary["detected_faults"] = sum(outcomes[name]["passed"] for name in faults)
        summary["total_faults"] = len(faults)
        summary["observed_false_positive_surface_count"] = sum(
            report["status"] == "drift" for report in outcomes["benign"]["reports"].values()
        )
        summary["config"] = profiles["order-kotlin"].config.model_dump()
        summary["total_wall_ms_before_cleanup"] = (time.perf_counter() - start_all) * 1000
        dump(output / "summary.json", summary)
        return 0 if all(value["passed"] for value in outcomes.values()) else 1
    finally:
        # This project was required to have no pre-existing containers/volumes/networks.
        command(["down", "--volumes", "--remove-orphans"])


if __name__ == "__main__":
    raise SystemExit(main())
