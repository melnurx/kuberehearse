import asyncio
import unittest
from unittest.mock import patch

from app.main import landing_page, prometheus_status


class AppTests(unittest.TestCase):
    def test_landing_page_links_demo_endpoints(self) -> None:
        body = asyncio.run(landing_page())

        for path in (
            "/healthz",
            "/readyz",
            "/api/info",
            "/metrics",
            "/legacy-metrics",
            "/api/prometheus/status",
            "/docs",
        ):
            self.assertIn(f'href="{path}"', body)

    @patch("app.main._prometheus_json")
    def test_prometheus_status_summarizes_target(self, request_json) -> None:
        request_json.side_effect = [
            {"status": "success", "data": {"version": "3.14.0"}},
            {
                "status": "success",
                "data": {"result": [{"value": [1234, "0"]}]},
            },
        ]

        status = prometheus_status()

        self.assertTrue(status["available"])
        self.assertEqual(status["version"], "3.14.0")
        self.assertFalse(status["targetUp"])


if __name__ == "__main__":
    unittest.main()
