import json
from pathlib import Path, PurePosixPath
import threading
import time
from tempfile import TemporaryDirectory
import unittest

from kuberehearse.daytona import DaytonaRehearsalFailed
from kuberehearse.fleet import DemoFleet
from kuberehearse.web import CONTROL_ROOM_HTML, create_app


class FakeDaytonaAdapter:
    lock = threading.Lock()
    barrier = threading.Barrier(3)
    active = 0
    max_active = 0

    def __init__(self, **kwargs) -> None:
        self.scenario = kwargs["scenario"]
        self.output_root = kwargs["output_root"]
        self.sandbox = kwargs["sandbox"]
        self.callback = kwargs["event_callback"]

    def run(self) -> Path:
        with self.lock:
            type(self).active += 1
            type(self).max_active = max(type(self).max_active, type(self).active)
        try:
            self.callback("adapter_started", {"sandbox": self.sandbox})
            self.callback(
                "sandbox_ready",
                {
                    "sandbox": self.sandbox,
                    "sandbox_id": f"id-{self.sandbox}",
                    "created": True,
                },
            )
            self.callback("source_ready", {"architecture": "x86_64"})
            type(self).barrier.wait(timeout=2)
            for stage in (
                "preflight",
                "cluster",
                "baseline-deploy",
                "baseline-checks",
                "upgrade-deploy",
                "upgrade-checks",
            ):
                self.callback("rehearsal_stage", {"stage": stage})
                time.sleep(0.005)

            failed = self.sandbox.endswith("proposed")
            stages = [
                {"name": name, "passed": not (failed and name == "upgrade-checks")}
                for name in (
                    "preflight",
                    "cluster",
                    "baseline-deploy",
                    "baseline-checks",
                    "upgrade-deploy",
                    "upgrade-checks",
                )
            ]
            checks = [
                {
                    "phase": "upgrade",
                    "name": "prometheus-ready",
                    "passed": True,
                    "status": 200,
                    "details": "all assertions passed",
                },
                {
                    "phase": "upgrade",
                    "name": "legacy-target-up",
                    "passed": not failed,
                    "status": 200,
                    "details": (
                        "JSON path 'data.result.0.value.1': expected '1', got '0'"
                        if failed
                        else "all assertions passed"
                    ),
                },
            ]
            directory = self.output_root / "fake-run"
            directory.mkdir(parents=True)
            report_path = directory / "report.md"
            report = {
                "scenario": self.scenario.name,
                "verdict": "FAIL" if failed else "PASS",
                "stages": stages,
                "checks": checks,
                "failure": "upgrade checks failed" if failed else None,
            }
            (directory / "report.json").write_text(
                json.dumps(report), encoding="utf-8"
            )
            report_path.write_text("evidence", encoding="utf-8")
            (directory / "daytona.json").write_text(
                json.dumps(
                    {
                        "sandboxId": f"id-{self.sandbox}",
                        "sandboxCreated": True,
                    }
                ),
                encoding="utf-8",
            )
            self.callback("evidence_started", {"remote_report": "/report.md"})
            self.callback("evidence_ready", {"local_report": str(report_path)})
            if failed:
                raise DaytonaRehearsalFailed(
                    "expected deterministic failure",
                    local_report=report_path,
                    remote_report=PurePosixPath("/workspace/report.md"),
                    returncode=1,
                )
            return report_path
        finally:
            with self.lock:
                type(self).active -= 1


class FleetTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeDaytonaAdapter.barrier = threading.Barrier(3)
        FakeDaytonaAdapter.active = 0
        FakeDaytonaAdapter.max_active = 0

    def test_runs_three_real_workers_concurrently_and_uses_reports(self) -> None:
        with TemporaryDirectory() as directory:
            fleet = DemoFleet(
                workdir=Path.cwd(),
                output_root=Path(directory),
                adapter_factory=FakeDaytonaAdapter,
            )

            candidate = {
                "prNumber": 42,
                "headSha": "head-sha",
                "oldChartVersion": "25.30.0",
                "newChartVersion": "26.0.0",
                "source": "github",
            }
            result = fleet.run_sync(candidate)

            self.assertEqual(FakeDaytonaAdapter.max_active, 3)
            self.assertEqual(result["summary"]["sandboxes"], 3)
            self.assertEqual(result["summary"]["completed"], 3)
            self.assertEqual(result["summary"]["passed"], 2)
            self.assertEqual(result["summary"]["failed"], 1)
            self.assertEqual(
                {job["sandbox"] for job in result["jobs"]},
                {
                    "kuberehearse-control",
                    "kuberehearse-proposed",
                    "kuberehearse-remediated",
                },
            )
            self.assertTrue(all(job["expectationMet"] for job in result["jobs"]))
            self.assertEqual(
                {tuple(job["baseline"].values()) for job in result["jobs"]},
                {("2.55.1", "/legacy-metrics", "")},
            )
            self.assertFalse(result["insight"]["behaviourPassed"])
            self.assertEqual(result["insight"]["observed"], "0")
            self.assertEqual(result["candidate"], candidate)
            fleet_report = Path(directory) / result["runId"] / "fleet.json"
            self.assertTrue(fleet_report.is_file())
            self.assertEqual(
                json.loads(fleet_report.read_text(encoding="utf-8"))["candidate"],
                candidate,
            )

    def test_judge_mode_runs_exactly_two_workers_concurrently(self) -> None:
        FakeDaytonaAdapter.barrier = threading.Barrier(2)
        with TemporaryDirectory() as directory:
            fleet = DemoFleet(
                workdir=Path.cwd(),
                output_root=Path(directory),
                adapter_factory=FakeDaytonaAdapter,
                universes=("control", "proposed"),
            )

            result = fleet.run_sync()

        self.assertEqual(FakeDaytonaAdapter.max_active, 2)
        self.assertEqual(result["summary"]["sandboxes"], 2)
        self.assertEqual([job["id"] for job in result["jobs"]], ["control", "proposed"])
        self.assertNotIn("remediated", {job["id"] for job in result["jobs"]})

    def test_control_room_exposes_required_routes(self) -> None:
        with TemporaryDirectory() as directory:
            fleet = DemoFleet(
                workdir=Path.cwd(),
                output_root=Path(directory),
                adapter_factory=FakeDaytonaAdapter,
            )
            app = create_app(fleet)
            paths = {route.path for route in app.routes}

            self.assertIn("/", paths)
            self.assertIn("/api/candidate", paths)
            self.assertIn("/api/demo/start", paths)
            self.assertIn("/api/demo", paths)
            self.assertIn("/api/demo/jobs/{job_id}", paths)
            self.assertIn("/api/demo/jobs/{job_id}/report", paths)
            self.assertIn("/api/remediation/start", paths)
            self.assertIn("/api/remediation", paths)
            html = CONTROL_ROOM_HTML.read_text(encoding="utf-8")
            self.assertIn("REHEARSE IN KUBERNETES", html)
            self.assertIn("No eligible upgrade PR found", html)
            self.assertIn("What this brings with it", html)
            self.assertIn("Small diff", html)
            self.assertIn("Major runtime consequence", html)
            self.assertIn("Validated from GitHub", html)
            self.assertIn("version-node proposed", html)
            self.assertIn("Current system", html)
            self.assertIn("Running on Kubernetes", html)
            self.assertIn("Same application. Same exporter.", html)
            self.assertIn("Application is running, but", html)
            self.assertIn("can no longer observe it", html)
            self.assertIn("Open PR ↗", html)
            self.assertIn("DO NOT MERGE AS-IS", html)
            self.assertIn("GREEN DEPLOY.", html)
            self.assertIn("What failed?", html)
            self.assertIn("Expected invariant", html)
            self.assertIn("Observed after upgrade", html)
            self.assertIn("insight.details", html)
            self.assertIn("Two isolated Kubernetes futures", html)
            self.assertIn("Three isolated Kubernetes futures", html)
            self.assertIn("What happens if we apply this upgrade", html)
            self.assertIn("each future runs inside its own Daytona sandbox", html)
            self.assertIn("daytona-badge", html)
            self.assertIn("k8s-icon", html)
            remediated = next(job for job in fleet.snapshot()["jobs"] if job["id"] == "remediated")
            self.assertEqual(remediated["label"], "CANDIDATE REMEDIATION")
            self.assertEqual(remediated["title"], "Does a proposed compatibility fix restore behaviour?")
            self.assertIn('id="theme-toggle"', html)
            self.assertIn("Switch to dark theme", html)
            self.assertIn("localStorage.getItem('kuberehearse-theme')", html)
            self.assertNotIn("prefers-color-scheme", html)
            self.assertNotIn('<option value="system">', html)
            self.assertIn("Evidence &amp; internals", html)
            self.assertIn("← View PR details", html)
            self.assertIn("RETURN TO REHEARSAL", html)
            self.assertIn("function showCandidate()", html)
            self.assertIn("function showRehearsal()", html)
            self.assertNotIn("/legacy-metrics", html)
            self.assertNotIn('id="passed"', html)
            self.assertNotIn('id="failed"', html)
            self.assertNotIn("PR #42", html)
            for product_knowledge in (
                "Prometheus",
                "25.30.0",
                "26.0.0",
                "2.55.1",
                "3.0.0",
                "fallback_scrape_protocol",
            ):
                self.assertNotIn(product_knowledge, html)


if __name__ == "__main__":
    unittest.main()
