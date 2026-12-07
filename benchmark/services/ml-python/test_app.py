import unittest

from fastapi.testclient import TestClient

from app import app


ORDER = {
    "subtotal": 2500,
    "tax": 200,
    "total": 2700,
    "currency": "USD",
    "created_at": "2026-01-15T12:00:00Z",
    "updated_at": "2026-01-15T12:01:00Z",
    "latency_ms": 173.125,
    "risk_score": 0.3,
    "status": "APPROVED",
    "coupon_code": None,
}


class PredictionTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_consumes_order_with_deterministic_prediction_and_interval(self):
        expected = {"risk_score": 0.3, "prediction": 108.0, "lower_bound": 86.4, "upper_bound": 129.6}
        for _ in range(2):
            response = self.client.post("/predict", json=ORDER)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), expected)
        changed = self.client.post("/predict", json={**ORDER, "total": 5400, "risk_score": 0.7})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json(), {
            "risk_score": 0.7, "prediction": 216.0, "lower_bound": 172.8, "upper_bound": 259.2,
        })

    def test_rejects_malformed_wire_inputs(self):
        for body in ({}, {**ORDER, "total": "2700"}, {**ORDER, "risk_score": True}, {**ORDER, "extra": 1}):
            with self.subTest(body=body):
                response = self.client.post("/predict", json=body)
                self.assertEqual(response.status_code, 422)

    def test_consumer_does_not_preempt_semantic_faults(self):
        body = {**ORDER, "created_at": "1768478400000", "status": "DECLINED", "coupon_code": "UNKNOWN"}
        response = self.client.post("/predict", json=body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["risk_score"], 0.3)

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


if __name__ == "__main__":
    unittest.main()
