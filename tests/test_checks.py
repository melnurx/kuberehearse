import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import unittest

from kuberehearse.checks import run_check
from kuberehearse.scenario import CheckSpec


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/info":
            body = json.dumps({"version": "0.2.0"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        elif self.path == "/metrics":
            body = b"example_total 1\n"
            self.send_response(200)
            self.send_header(
                "Content-Type", "text/plain; version=0.0.4; charset=utf-8"
            )
        elif self.path == "/prometheus":
            body = json.dumps(
                {
                    "status": "success",
                    "data": {"result": [{"value": [1234, "1"]}]},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        else:
            body = b"example_total 1\n"
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


class CheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_json_version_placeholder(self) -> None:
        spec = CheckSpec("info", "/info", 200, {"version": "$version"}, (), "any")
        result = run_check(self.base_url, "upgrade", spec, "0.2.0")
        self.assertTrue(result.passed, result.details)

    def test_prometheus_content_type(self) -> None:
        spec = CheckSpec(
            "metrics", "/metrics", 200, None, ("example_total",), "prometheus"
        )
        result = run_check(self.base_url, "upgrade", spec, "0.2.0")
        self.assertTrue(result.passed, result.details)

    def test_absent_content_type(self) -> None:
        spec = CheckSpec("legacy", "/legacy", 200, None, (), "absent")
        result = run_check(self.base_url, "baseline", spec, "0.1.0")
        self.assertTrue(result.passed, result.details)

    def test_nested_json_path(self) -> None:
        spec = CheckSpec(
            "target",
            "/prometheus",
            200,
            {"data.result.0.value.1": "1"},
            (),
            "any",
        )
        result = run_check(self.base_url, "upgrade", spec, "0.2.0")
        self.assertTrue(result.passed, result.details)


if __name__ == "__main__":
    unittest.main()
