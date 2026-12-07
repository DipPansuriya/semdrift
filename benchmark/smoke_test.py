import json
import os
import unittest
from datetime import datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen


BASE_URL = os.environ.get("SEMDRIFT_BASE_URL", "http://127.0.0.1:8080").rstrip("/")


def get_json(path):
    with urlopen(f"{BASE_URL}{path}", timeout=5) as response:
        if response.status != 200:
            raise AssertionError(f"Unexpected HTTP {response.status}")
        return json.load(response)


class StackSmokeTests(unittest.TestCase):
    def test_health_includes_both_dependencies(self):
        self.assertEqual(get_json("/health"), {
            "status": "ok", "services": {"order-kotlin": "ok", "ml-python": "ok"},
        })

    def test_deterministic_end_to_end_quotes_and_risk_correlation(self):
        quotes = []
        for order_id, status in ((1, "APPROVED"), (2, "DECLINED")):
            with self.subTest(order_id=order_id):
                quote = get_json(f"/orders/{order_id}/quote")
                self.assertEqual(quote, get_json(f"/orders/{order_id}/quote"))
                order, prediction = quote["order"], quote["prediction"]
                self.assertEqual(order["status"], status)
                self.assertEqual(order["status"] == "APPROVED", order["risk_score"] < 0.5)
                self.assertEqual(order["total"], order["subtotal"] + order["tax"])
                self.assertEqual(quote["latency_ms"], order["latency_ms"])
                self.assertGreater(quote["latency_ms"], 0)
                self.assertGreater(datetime.fromisoformat(order["updated_at"]), datetime.fromisoformat(order["created_at"]))
                self.assertEqual(prediction["risk_score"], order["risk_score"])
                self.assertAlmostEqual(prediction["prediction"], order["total"] * 0.04, places=6)
                self.assertLess(prediction["lower_bound"], prediction["prediction"])
                self.assertLess(prediction["prediction"], prediction["upper_bound"])
                quotes.append(quote)
        self.assertNotEqual(quotes[0]["latency_ms"], quotes[1]["latency_ms"])

    def test_invalid_requests_are_not_success_responses(self):
        for path, code in (("/orders/0/quote", 400), ("/orders/1001/quote", 404), ("/missing", 404)):
            with self.subTest(path=path):
                with self.assertRaises(HTTPError) as error:
                    get_json(path)
                self.assertEqual(error.exception.code, code)
                error.exception.close()
        request = Request(f"{BASE_URL}/orders/1/quote", method="POST")
        with self.assertRaises(HTTPError) as error:
            urlopen(request, timeout=5)
        self.assertEqual(error.exception.code, 405)
        error.exception.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
