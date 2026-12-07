import contextlib
import http.client
import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from demo.web_demo import ASSETS, EVIDENCE, Studio, StudioServer, trace_path
from semdrift.models import Report
from semdrift.reporting import markdown


@contextlib.contextmanager
def running_studio(anonymous=False):
    with tempfile.TemporaryDirectory() as temporary:
        studio = Studio(Path(temporary) / "studio", anonymous)
        server = StudioServer(studio, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def request(server, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=40)
    try:
        connection.request(
            "GET" if body is None else "POST", path,
            body=None if body is None else json.dumps(body),
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        response = connection.getresponse()
        return response.status, response.read().decode()
    finally:
        connection.close()


class BrowserDemoTests(unittest.TestCase):
    def assert_anonymous(self, text):
        for token in ("DipPansuriya", "Dip Pansuriya", "dpansuri", "24918729", "/Users/", "/home/"):
            self.assertNotIn(token.lower(), text.lower())

    def test_public_and_anonymous_api_use_real_artifacts_and_fresh_cli_runs(self):
        for anonymous in (False, True):
            with self.subTest(anonymous=anonymous), running_studio(anonymous) as server:
                status, raw = request(server, "/api/state")
                self.assertEqual(status, 200)
                state = json.loads(raw)
                self.assertEqual(state["architecture"]["baseline_prediction"], 147.04)
                self.assertEqual(state["architecture"]["prediction"], 1.3592)
                baseline = json.loads(trace_path("positive-baseline").read_text().splitlines()[0])
                self.assertEqual(state["architecture"]["baseline"], {
                    key: baseline["body"][key] for key in ("subtotal", "tax", "total")
                })
                recorded = json.loads((EVIDENCE / "SD-UNIT-001/traces/order-kotlin/responses.jsonl").read_text().splitlines()[0])
                self.assertEqual(state["architecture"]["candidate"], {
                    key: recorded["body"][key] for key in ("subtotal", "tax", "total")
                })
                self.assertEqual(state["architecture"]["schemas"]["strict"], {"accepted": 500, "total": 500})
                self.assertAlmostEqual(float(state["benchmark"]["overall"][0]["f1"]), 66 / 83)
                if anonymous:
                    self.assert_anonymous(raw)
                    self.assertEqual(state["reproducibility"]["github"], "<anonymous-artifact-repo>")
                else:
                    self.assertEqual(state["reproducibility"]["repository"], "DipPansuriya/semdrift")
                for url, filename in (("/", "index.html"), ("/app.js", "app.js"), ("/style.css", "style.css")):
                    status, asset = request(server, url)
                    self.assertEqual(status, 200)
                    self.assertEqual(asset, (ASSETS / filename).read_text())
                    if anonymous:
                        self.assert_anonymous(asset)
                ids = set()
                with patch("demo.web_demo.subprocess.run", wraps=subprocess.run) as execution:
                    for scenario, code, result_status in (
                        ("benign", 0, "no_drift"), ("unit", 1, "drift"),
                        ("conditional", 1, "drift"), ("unit", 1, "drift"),
                    ):
                        status, raw = request(server, "/api/score", {"scenario": scenario})
                        self.assertEqual(status, 200, raw)
                        data = json.loads(raw)
                        self.assertEqual(data["exit_code"], code)
                        self.assertEqual(data["report"]["status"], result_status)
                        self.assertNotIn(data["run_id"], ids)
                        ids.add(data["run_id"])
                        self.assertEqual(data["markdown"], markdown(Report.model_validate(data["report"]), "high"))
                        output = server.studio.directory / data["run_id"]
                        self.assertEqual(data["markdown"], (output / "summary.md").read_text())
                        self.assertEqual(data["report"], json.loads((output / "report.json").read_text()))
                        self.assertEqual(sum(data["histogram"]["baseline"]), 500)
                        self.assertEqual(sum(data["histogram"]["candidate"]), 500)
                        if scenario == "conditional":
                            self.assertEqual(data["marginals"], [
                                {"APPROVED": 250, "DECLINED": 250},
                                {"APPROVED": 250, "DECLINED": 250},
                            ])
                            self.assertEqual(
                                [f["rule"] for f in data["report"]["findings"]],
                                ["conditional_numeric", "conditional_numeric"],
                            )
                            self.assertLess(data["groups"][0]["baseline_mean"], data["groups"][0]["candidate_mean"])
                        if anonymous:
                            self.assert_anonymous(raw)
                    self.assertEqual(execution.call_count, 8)
                    self.assertEqual(
                        [call.args[0][3] for call in execution.call_args_list],
                        ["fit", "score"] * 4,
                    )

    def test_baseline_prediction_must_match_saved_gateway_propagation(self):
        prediction = json.loads(trace_path("positive-baseline", "ml-python").read_text().splitlines()[0])
        prediction["body"]["prediction"] = 1.3592
        with running_studio() as server:
            mismatched = server.studio.directory / "mismatched-prediction.jsonl"
            mismatched.write_text(json.dumps(prediction) + "\n")
            def source(run, service="order-kotlin"):
                return mismatched if (run, service) == ("positive-baseline", "ml-python") else trace_path(run, service)
            with patch("demo.web_demo.trace_path", side_effect=source):
                with self.assertRaisesRegex(ValueError, "Saved baseline order/prediction/gateway propagation does not match"):
                    server.studio.state()

    def test_invalid_requests_origins_busy_state_and_engine_failure_are_explicit(self):
        with running_studio(anonymous=True) as server:
            cases = [
                ("/api/score", {"scenario": "/Users/dpansuri/private"}, {}, 400),
                ("/api/score", [], {}, 400),
                ("/api/score", {"scenario": "unit"}, {"Origin": "https://example.invalid"}, 403),
                ("/api/state", None, {"Host": "example.invalid"}, 403),
                ("/../../ai-usage.jsonl", None, {}, 404),
            ]
            for path, body, headers, expected in cases:
                with self.subTest(path=path, expected=expected):
                    status, raw = request(server, path, body, headers)
                    self.assertEqual(status, expected)
                    self.assertIn("error", json.loads(raw))
                    self.assert_anonymous(raw)
            with server.studio.lock:
                status, raw = request(server, "/api/score", {"scenario": "unit"})
                self.assertEqual(status, 409)
                self.assertIn("already in progress", json.loads(raw)["error"])
            failure = subprocess.CompletedProcess([], 2, "", "/Users/dpansuri/private: engine failed")
            with patch("demo.web_demo.subprocess.run", return_value=failure):
                status, raw = request(server, "/api/score", {"scenario": "unit"})
            self.assertEqual(status, 500)
            self.assertIn("Engine execution failed", json.loads(raw)["error"])
            self.assert_anonymous(raw)

    def test_live_ping_validates_payload_and_reports_every_offline_fallback(self):
        payload = json.loads((EVIDENCE / "SD-UNIT-001/traces/gateway-ts/responses.jsonl").read_text().splitlines()[0])["body"]
        payload["order"]["coupon_code"] = "Dip Pansuriya /Users/dpansuri/private"
        cases = [
            (subprocess.CompletedProcess([], 0, json.dumps(payload), ""), True, "Live gateway responded"),
            (subprocess.CompletedProcess([], 7, "", "connection refused"), False, "Gateway unavailable"),
            (subprocess.CompletedProcess([], 0, "not json", ""), False, "invalid JSON"),
            (subprocess.CompletedProcess([], 0, "{}", ""), False, "does not match"),
            (subprocess.TimeoutExpired("curl", 4), False, "Live ping unavailable"),
            (FileNotFoundError("curl"), False, "Live ping unavailable"),
        ]
        with running_studio(anonymous=True) as server:
            for result, available, message in cases:
                with self.subTest(message=message):
                    setting = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
                    with patch("demo.web_demo.subprocess.run", **setting) as curl:
                        status, raw = request(server, "/api/live", {})
                    self.assertEqual(status, 200)
                    response = json.loads(raw)
                    self.assertEqual(response["available"], available)
                    self.assertIn(message, response["message"])
                    self.assert_anonymous(raw)
                    self.assertEqual(curl.call_args.args[0][-1], "http://127.0.0.1:8080/orders/1/quote")
                    self.assertEqual(curl.call_args.kwargs["timeout"], 4)
                    if available:
                        self.assertEqual(response["payload"]["prediction"]["prediction"], 1.3592)

    def test_startup_requires_the_recording_version_without_overwriting_existing_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "studio"
            with patch("demo.web_demo.version", return_value="9.9.9"):
                with self.assertRaisesRegex(RuntimeError, "requires semdrift-contracts==0.1.0"):
                    Studio(destination)
            self.assertFalse(destination.exists())
            destination.mkdir()
            with self.assertRaises(FileExistsError):
                Studio(destination)
