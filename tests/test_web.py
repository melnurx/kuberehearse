import unittest

from fastapi.testclient import TestClient

from kuberehearse.github_candidate import (
    CandidateValidationError,
    RehearsalCandidate,
    UpgradeCandidate,
)
from kuberehearse.rehearsal_profile import PROMETHEUS_2_TO_3
from kuberehearse.web import create_app


def candidate() -> RehearsalCandidate:
    upgrade = UpgradeCandidate(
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
    return RehearsalCandidate(upgrade=upgrade, profile=PROMETHEUS_2_TO_3)


class RecordingFleet:
    def __init__(self, state=None) -> None:
        self.selected = None
        self.state = state or {"state": "idle", "candidate": None, "jobs": []}

    def start(self, selected):
        self.selected = selected
        return {"state": "running", "candidate": selected}

    def snapshot(self):
        return self.state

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
        self.assertEqual(fleet.selected["pr"]["number"], 42)
        self.assertEqual(fleet.selected["pr"]["baseSha"], "base-sha")
        self.assertEqual(fleet.selected["pr"]["headSha"], "head-sha")
        self.assertEqual(fleet.selected["dependency"]["fromVersion"], "25.30.0")
        self.assertEqual(fleet.selected["dependency"]["toVersion"], "26.0.0")
        self.assertEqual(fleet.selected["rehearsalProfile"], "prometheus-2-to-3")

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

    def test_optional_remediation_requires_and_reuses_verified_regression(self) -> None:
        selected = candidate().to_dict()
        main = RecordingFleet(
            {
                "state": "complete",
                "candidate": selected,
                "jobs": [{"id": "proposed", "result": "FAIL"}],
            }
        )
        remediation = RecordingFleet()
        app = create_app(
            main,
            candidate_service=CandidateService(),
            remediation_fleet=remediation,
        )

        with TestClient(app) as client:
            response = client.post("/api/remediation/start")

        self.assertEqual(response.status_code, 202)
        self.assertEqual(remediation.selected, selected)

    def test_optional_remediation_cannot_run_before_regression(self) -> None:
        remediation = RecordingFleet()
        app = create_app(
            RecordingFleet(),
            candidate_service=CandidateService(),
            remediation_fleet=remediation,
        )

        with TestClient(app) as client:
            response = client.post("/api/remediation/start")

        self.assertEqual(response.status_code, 409)
        self.assertIsNone(remediation.selected)

    def test_full_mode_preserves_three_universe_path_without_optional_fleet(self) -> None:
        full = RecordingFleet(
            {
                "state": "idle",
                "candidate": None,
                "jobs": [
                    {"id": "control"},
                    {"id": "proposed"},
                    {"id": "remediated"},
                ],
            }
        )
        app = create_app(
            full,
            candidate_service=CandidateService(),
            full_mode=True,
        )

        with TestClient(app) as client:
            state = client.get("/api/demo")
            remediation = client.post("/api/remediation/start")

        self.assertEqual(state.json()["mode"], "full")
        self.assertFalse(state.json()["remediationAvailable"])
        self.assertEqual(len(state.json()["jobs"]), 3)
        self.assertEqual(remediation.status_code, 409)


if __name__ == "__main__":
    unittest.main()
