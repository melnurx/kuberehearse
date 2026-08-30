import base64
from copy import deepcopy
from unittest.mock import patch
import unittest

from kuberehearse.github_candidate import (
    CandidateValidationError,
    GitHubClient,
    GitHubUnavailable,
    UpgradeCandidateService,
    extract_prometheus_dependency_version,
    validate_chart_transition,
)


OLD_CHART = """apiVersion: v2
name: kuberehearse-renovate-demo
version: 0.1.0
dependencies:
  - name: prometheus
    version: "25.30.0"
    repository: "https://prometheus-community.github.io/helm-charts"
"""

NEW_CHART = OLD_CHART.replace('"25.30.0"', '"26.0.0"')


def encoded_chart(chart: str) -> dict[str, str]:
    return {
        "encoding": "base64",
        "content": base64.b64encode(chart.encode("utf-8")).decode("ascii"),
    }


class GitHubFixture:
    def __init__(
        self,
        *,
        author: str = "renovate[bot]",
        files: list[dict[str, str]] | None = None,
        old_chart: str = OLD_CHART,
        new_chart: str = NEW_CHART,
    ) -> None:
        self.pull = {
            "number": 42,
            "title": "Update Helm release prometheus to v26.0.0",
            "state": "open",
            "user": {"login": author},
            "html_url": "https://github.com/melnurx/kuberehearse/pull/42",
            "base": {"sha": "base-sha"},
            "head": {"sha": "head-sha", "ref": "renovate/prometheus-26.x"},
        }
        self.files = files or [
            {
                "filename": "demo/renovate-prometheus/Chart.yaml",
                "status": "modified",
            }
        ]
        self.old_chart = old_chart
        self.new_chart = new_chart

    def fetch(self, path: str):
        if path == "/repos/melnurx/kuberehearse/pulls?state=open&per_page=30":
            return [deepcopy(self.pull)]
        if path == "/repos/melnurx/kuberehearse/pulls/42":
            return deepcopy(self.pull)
        if path == "/repos/melnurx/kuberehearse/pulls/42/files?per_page=100":
            return deepcopy(self.files)
        if path.endswith("?ref=base-sha"):
            return encoded_chart(self.old_chart)
        if path.endswith("?ref=head-sha"):
            return encoded_chart(self.new_chart)
        raise AssertionError(f"unexpected GitHub path: {path}")


class GitHubCandidateTests(unittest.TestCase):
    def test_public_mode_needs_no_token_and_optional_token_is_supported(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(GitHubClient(lambda path: None)._token)
        self.assertEqual(
            GitHubClient(lambda path: None, token="optional-token")._token,
            "optional-token",
        )

    def test_extracts_exact_helm_dependency_version(self) -> None:
        self.assertEqual(extract_prometheus_dependency_version(OLD_CHART), "25.30.0")
        self.assertEqual(extract_prometheus_dependency_version(NEW_CHART), "26.0.0")

    def test_discovers_real_renovate_change_from_file_contents(self) -> None:
        candidate = GitHubClient(GitHubFixture().fetch).discover()

        self.assertIsNotNone(candidate)
        values = candidate.to_dict()
        self.assertEqual(values["prNumber"], 42)
        self.assertEqual(values["authorLogin"], "renovate[bot]")
        self.assertEqual(values["changedFile"], "demo/renovate-prometheus/Chart.yaml")
        self.assertEqual(values["dependencyName"], "prometheus")
        self.assertEqual(values["oldChartVersion"], "25.30.0")
        self.assertEqual(values["newChartVersion"], "26.0.0")
        self.assertEqual(values["source"], "github")

    def test_discovery_does_not_surface_non_renovate_or_unrelated_change(self) -> None:
        non_renovate = GitHubClient(GitHubFixture(author="someone").fetch)
        unrelated = GitHubClient(
            GitHubFixture(
                files=[
                    {
                        "filename": "demo/renovate-prometheus/Chart.yaml",
                        "status": "modified",
                    },
                    {"filename": "README.md", "status": "modified"},
                ]
            ).fetch
        )

        self.assertIsNone(non_renovate.discover())
        self.assertIsNone(unrelated.discover())

    def test_unsupported_transition_is_visible_but_cannot_start(self) -> None:
        wrong_version = GitHubFixture(
            new_chart=NEW_CHART.replace('"26.0.0"', '"27.0.0"')
        )
        service = UpgradeCandidateService(GitHubClient(wrong_version.fetch))
        state = service.snapshot()
        self.assertEqual(state["status"], "unsupported")
        self.assertEqual(state["candidate"]["dependency"]["toVersion"], "27.0.0")
        self.assertIsNone(state["candidate"]["impact"])
        with self.assertRaisesRegex(CandidateValidationError, "No rehearsal profile"):
            service.validate(42, "head-sha")

    def test_fresh_validation_rejects_changed_head(self) -> None:

        service = UpgradeCandidateService(GitHubClient(GitHubFixture().fetch))
        with self.assertRaisesRegex(CandidateValidationError, "changed after selection"):
            service.validate(42, "stale-head")

    def test_transition_rejects_any_other_chart_change(self) -> None:
        unrelated = NEW_CHART.replace(
            "name: kuberehearse-renovate-demo",
            "name: kuberehearse-renovate-demo\ndescription: unrelated edit",
        )

        with self.assertRaisesRegex(CandidateValidationError, "changes beyond"):
            validate_chart_transition(OLD_CHART, unrelated)

    def test_unavailable_state_is_honest_and_real_cache_is_identified(self) -> None:
        fixture = GitHubFixture()

        class SwitchingClient:
            unavailable = False

            def discover(self):
                if self.unavailable:
                    raise GitHubUnavailable("network unavailable")
                return GitHubClient(fixture.fetch).discover()

        client = SwitchingClient()
        service = UpgradeCandidateService(client, cache_seconds=0)
        self.assertEqual(service.snapshot()["status"], "ready")
        client.unavailable = True
        cached = service.snapshot()
        self.assertEqual(cached["status"], "cached")
        self.assertEqual(cached["candidate"]["pr"]["number"], 42)
        self.assertIn("network unavailable", cached["error"])

        empty = UpgradeCandidateService(
            GitHubClient(lambda path: (_ for _ in ()).throw(GitHubUnavailable("offline"))),
            cache_seconds=0,
        ).snapshot()
        self.assertEqual(empty["status"], "unavailable")
        self.assertIsNone(empty["candidate"])


if __name__ == "__main__":
    unittest.main()
