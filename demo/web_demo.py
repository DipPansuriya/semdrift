"""Loopback-only Browser Demo Studio backed by real CLI runs and saved captures."""

import argparse
import json
import re
import shutil
import subprocess
import sys
import threading
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path
from statistics import fmean

import numpy as np

from benchmark.verify_live import validators
from semdrift.io import read_traces

from .run_demo import EVIDENCE, ROOT, table_row


ASSETS = Path(__file__).parent / "web"
SCENARIOS = {
    "benign": ("benign-00-baseline", "benign-00-candidate"),
    "unit": ("positive-baseline", "SD-UNIT-001"),
    "conditional": ("positive-baseline", "SD-ENUM-001"),
}
LIVE_URL = "http://127.0.0.1:8080/orders/1/quote"


def trace_path(run, service="order-kotlin"):
    return EVIDENCE / run / "traces" / service / "responses.jsonl"


def schemas(records):
    return {
        name: {
            "accepted": sum(v.is_valid(record.body) for record in records),
            "total": len(records),
        }
        for name, filename in (
            ("permissive", "responses.schema.json"),
            ("strict", "strict-responses.schema.json"),
        )
        for v in [validators(filename)["order-kotlin"]]
    }


def benchmark():
    return {
        "source": "eval/results/phase3-v1/",
        "n": 500,
        "overall": [
            table_row("metrics.csv", n="500", detector=name, group="overall")
            for name in ("semdrift", "strict", "permissive")
        ],
        "strata": [
            table_row("metrics.csv", n="500", detector="semdrift", group=name)
            for name in ("clear", "subtle", "observability_bound")
        ],
        "fpr": table_row("fpr.csv", n="500", detector="semdrift"),
        "latency": table_row("latency-summary.csv", n="500", kind="benign"),
        "complementarity": [
            {
                "fault": fault,
                "strict": table_row("decisions.csv", fault_id=fault, n="500", detector="strict"),
                "semdrift": table_row("decisions.csv", fault_id=fault, n="500", detector="semdrift"),
            }
            for fault in ("SD-UNIT-001", "SD-DIST-009")
        ],
    }


class Studio:
    def __init__(self, directory, anonymous=False):
        self.engine_version = version("semdrift-contracts")
        if self.engine_version != "0.1.0":
            raise RuntimeError("This recording requires semdrift-contracts==0.1.0.")
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=False)
        self.anonymous = anonymous
        self.lock = threading.Lock()

    def public(self, value):
        """Redact at the response boundary, not just in visible browser labels."""
        if isinstance(value, dict):
            return {key: self.public(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.public(item) for item in value]
        if not isinstance(value, str) or not self.anonymous:
            return value
        for token in (
            "https://github.com/DipPansuriya/semdrift", "DipPansuriya/semdrift",
            "https://doi.org/10.5281/zenodo.24918729", "10.5281/zenodo.24918729",
        ):
            value = value.replace(token, "<anonymous-artifact-repo>")
        value = value.replace(str(self.directory), "<output-directory>")
        value = value.replace(str(ROOT), ".")
        value = re.sub(r"/(?:Users|home)/[^\s\"<>]+", "<host-path>", value)
        return re.sub(r"Dip Pansuriya|DipPansuriya|dpansuri", "<anonymous>", value, flags=re.I)

    def state(self):
        baseline = read_traces(trace_path("positive-baseline"))
        candidate = read_traces(trace_path("SD-UNIT-001"))
        predictions = {}
        for label, run, records in (
            ("baseline", "positive-baseline", baseline), ("candidate", "SD-UNIT-001", candidate),
        ):
            prediction = read_traces(trace_path(run, "ml-python"))[0].body
            gateway = read_traces(trace_path(run, "gateway-ts"))[0].body
            if prediction != gateway["prediction"] or records[0].body != gateway["order"]:
                raise ValueError(f"Saved {label} order/prediction/gateway propagation does not match.")
            predictions[label] = prediction["prediction"]
        money = lambda record: {key: record.body[key] for key in ("subtotal", "tax", "total")}
        return {
            "anonymous": self.anonymous, "engine_version": self.engine_version,
            "mode": "Saved Phase 3 Trace Replay",
            "architecture": {
                "baseline": money(baseline[0]), "candidate": money(candidate[0]),
                "baseline_status": baseline[0].status, "candidate_status": candidate[0].status,
                "baseline_prediction": predictions["baseline"],
                "prediction": predictions["candidate"], "schemas": schemas(candidate),
            },
            "benchmark": benchmark(),
            "reproducibility": {
                "repository": "DipPansuriya/semdrift",
                "github": "https://github.com/DipPansuriya/semdrift",
                "doi": "https://doi.org/10.5281/zenodo.24918729",
                "install": "pip install semdrift-contracts==0.1.0",
                "workflow": (
                    "- uses: DipPansuriya/semdrift@<reviewed-commit>\n"
                    "  with:\n    baseline: traces/baseline.jsonl\n"
                    "    candidate: traces/candidate.jsonl\n    fail-on: high"
                ),
            },
        }

    def execute(self, args, directory, stage):
        result = subprocess.run(
            [sys.executable, "-m", "semdrift", *args], cwd=directory,
            capture_output=True, text=True, timeout=30,
        )
        (directory / f"{stage}-stdout.txt").write_text(result.stdout, encoding="utf-8")
        (directory / f"{stage}-stderr.txt").write_text(result.stderr, encoding="utf-8")
        return result.returncode

    def score(self, scenario):
        if scenario not in SCENARIOS:
            raise ValueError("Unknown scenario.")
        run_id = uuid.uuid4().hex
        directory = self.directory / run_id
        directory.mkdir()
        baseline_name, candidate_name = SCENARIOS[scenario]
        for name, source in (("baseline", baseline_name), ("candidate", candidate_name)):
            shutil.copyfile(trace_path(source), directory / f"{name}.jsonl")
        baseline = read_traces(directory / "baseline.jsonl")
        candidate = read_traces(directory / "candidate.jsonl")
        schema_result = schemas(candidate)
        fit_command = ["fit", "baseline.jsonl", "--output", "profile.json"]
        score_command = [
            "score", "candidate.jsonl", "--profile", "profile.json",
            "--output", "report.json", "--summary", "summary.md", "--fail-on", "high",
        ]
        fit_code = self.execute(fit_command, directory, "fit")
        if fit_code != 0:
            raise RuntimeError(f"Engine fit failed (exit {fit_code}); inspect local run {run_id}.")
        score_code = self.execute(score_command, directory, "score")
        if score_code not in (0, 1, 2) or not (directory / "report.json").is_file():
            raise RuntimeError(f"Engine score failed (exit {score_code}); inspect local run {run_id}.")
        report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
        values = [[record.body["subtotal"] for record in population] for population in (baseline, candidate)]
        edges = np.histogram_bin_edges(values[0] + values[1], bins=12)
        groups = []
        for status in sorted({record.body["status"] for record in baseline + candidate}):
            populations = [
                [record.body["risk_score"] for record in population if record.body["status"] == status]
                for population in (baseline, candidate)
            ]
            groups.append({
                "status": status, "baseline_count": len(populations[0]),
                "candidate_count": len(populations[1]),
                "baseline_mean": fmean(populations[0]) if populations[0] else None,
                "candidate_mean": fmean(populations[1]) if populations[1] else None,
            })
        result = {
            "scenario": scenario, "run_id": run_id, "engine_version": self.engine_version,
            "fit_exit_code": fit_code, "exit_code": score_code, "report": report,
            "markdown": (directory / "summary.md").read_text(encoding="utf-8"),
            "commands": ["python -m semdrift " + " ".join(args) for args in (fit_command, score_command)],
            "schemas": schema_result, "groups": groups,
            "marginals": [
                dict(Counter(record.body["status"] for record in population))
                for population in (baseline, candidate)
            ],
            "histogram": {
                "edges": edges.tolist(),
                "baseline": np.histogram(values[0], bins=edges)[0].tolist(),
                "candidate": np.histogram(values[1], bins=edges)[0].tolist(),
            },
        }
        (directory / "demo-result.json").write_text(
            json.dumps(self.public(result), indent=2, allow_nan=False) + "\n", encoding="utf-8",
        )
        return result

    def ping(self):
        try:
            result = subprocess.run(
                ["curl", "-sS", "--fail", "--noproxy", "*", "--connect-timeout", "1",
                 "--max-time", "3", LIVE_URL],
                capture_output=True, text=True, timeout=4,
            )
        except (OSError, subprocess.TimeoutExpired):
            return {"available": False, "message": "Live ping unavailable. Saved Phase 3 Trace Replay remains active."}
        if result.returncode != 0:
            return {"available": False, "message": "Gateway unavailable. Saved Phase 3 Trace Replay remains active."}
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            return {"available": False, "message": "Gateway returned invalid JSON. Continuing with saved traces."}
        if not validators("responses.schema.json")["gateway-ts"].is_valid(payload):
            return {"available": False, "message": "Gateway payload does not match the testbed schema. Using saved traces."}
        return {"available": True, "message": "Live gateway responded; scoring still uses saved traces.", "payload": payload}


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, studio, port=8765):
        self.studio = studio
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def respond(self, status, value, content_type="application/json"):
        if content_type == "application/json":
            value = json.dumps(self.server.studio.public(value), allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(value)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(value)

    def local_request(self):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in hosts or (origin and origin not in {f"http://{h}" for h in hosts}):
            self.respond(403, {"error": "Only same-origin loopback requests are accepted."})
            return False
        return True

    def do_GET(self):
        if not self.local_request():
            return
        assets = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8")}
        try:
            if self.path in assets:
                filename, mime = assets[self.path]
                self.respond(200, (ASSETS / filename).read_bytes(), mime)
            elif self.path == "/api/state":
                self.respond(200, self.server.studio.state())
            else:
                self.respond(404, {"error": "Not found."})
        except (OSError, ValueError, RuntimeError):
            self.respond(500, {"error": "Cannot load local demo evidence; check the checkout and engine installation."})

    def do_POST(self):
        if not self.local_request():
            return
        if self.path not in ("/api/score", "/api/live"):
            self.respond(404, {"error": "Not found."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096 or self.headers.get_content_type() != "application/json":
                raise ValueError("Expected a small application/json request.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
            if self.path == "/api/live":
                self.respond(200, self.server.studio.ping())
                return
            scenario = body.get("scenario")
            if not isinstance(scenario, str) or scenario not in SCENARIOS:
                raise ValueError("Unknown scenario.")
            if not self.server.studio.lock.acquire(blocking=False):
                self.respond(409, {"error": "A scoring run is already in progress."})
                return
            try:
                self.respond(200, self.server.studio.score(scenario))
            finally:
                self.server.studio.lock.release()
        except ValueError:
            self.respond(400, {"error": "Invalid request; choose benign, unit, or conditional."})
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            self.respond(500, {"error": "Engine execution failed. No successful decision is asserted; inspect local run files."})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--anonymous", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--output-dir", type=Path,
                        default=ROOT / "artifacts" / f"browser-demo-{uuid.uuid4().hex[:12]}")
    args = parser.parse_args(argv)
    try:
        studio = Studio(args.output_dir, args.anonymous)
        with StudioServer(studio, args.port) as server:
            print(f"SemDrift Demo Studio: http://127.0.0.1:{server.server_port}", flush=True)
            print(f"Mode: {'anonymous' if args.anonymous else 'public'} | saved HTTP traces + real CLI", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print(f"web-demo: startup failed ({type(error).__name__}); check the port, output directory, and engine.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
