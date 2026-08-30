import unittest

from fastapi.testclient import TestClient

from kuberehearse.github_candidate import (
    CandidateValidationError,
    UpgradeCandidate,
)
from kuberehearse.web import create_app


def candidate() -> UpgradeCandidate:
    return UpgradeCandidate(
        pr_number=42,
        title="Update Helm release prometheus to v26.0.0",
        author_login="renovate[bot]",
        html_url="https://github.com/melnurx/kuberehearse/pull/42",
        base_sha="base-sha",
        head_sha="head-sha",
        branch_name="renovate/prometheus-26.x",
        changed_file="demo/renovate-prometheus/Chart.yaml",
        dependency_name="prometheus",
        old_chart_version="25.30.0",
        new_chart_version="26.0.0",
        fetched_at="2026-08-30T12:00:00+00:00",
    )


class RecordingFleet:
    def __init__(self) -> None:
        self.selected = None

    def start(self, selected):
        self.selected = selected
        return {"state": "running", "candidate": selected}

    def snapshot(self):
        return {"state": "idle", "candidate": None, "jobs": []}

    def job_snapshot(self, job_id):
        return None

    def report(self, job_id):
        return None


class CandidateService:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.selected = candidate()

    def snapshot(self):
        return {"status": "ready", "candidate": self.selected.to_dict(), "error": None}

    def validate(self, pr_number, head_sha):
        if self.error is not None:
            raise self.error
        if (pr_number, head_sha) != (42, "head-sha"):
            raise CandidateValidationError("wrong candidate")
        return self.selected


class WebCandidateTests(unittest.TestCase):
    def test_github_unavailable_returns_no_fake_candidate(self) -> None:
        class UnavailableService:
            def snapshot(self):
                return {
                    "status": "unavailable",
                    "candidate": None,
                    "error": "GitHub candidate lookup failed: offline",
                }

        app = create_app(RecordingFleet(), candidate_service=UnavailableService())

        with TestClient(app) as client:
            response = client.get("/api/candidate")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "unavailable")
        self.assertIsNone(response.json()["candidate"])

    def test_start_revalidates_and_attaches_pr_metadata(self) -> None:
        fleet = RecordingFleet()
        app = create_app(fleet, candidate_service=CandidateService())

        with TestClient(app) as client:
            response = client.post(
                "/api/demo/start",
                json={"prNumber": 42, "headSha": "head-sha"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(fleet.selected["prNumber"], 42)
        self.assertEqual(fleet.selected["baseSha"], "base-sha")
        self.assertEqual(fleet.selected["headSha"], "head-sha")
        self.assertEqual(fleet.selected["oldChartVersion"], "25.30.0")
        self.assertEqual(fleet.selected["newChartVersion"], "26.0.0")

    def test_invalid_pr_never_starts_fleet(self) -> None:
        fleet = RecordingFleet()
        service = CandidateService(
            error=CandidateValidationError("PR no longer has the exact dependency change")
        )
        app = create_app(fleet, candidate_service=service)

        with TestClient(app) as client:
            response = client.post(
                "/api/demo/start",
                json={"prNumber": 42, "headSha": "head-sha"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIsNone(fleet.selected)
        self.assertIn("exact dependency change", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
