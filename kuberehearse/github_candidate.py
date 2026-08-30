"""Read-only discovery and validation of the Renovate demo pull request."""

from __future__ import annotations

import base64
import copy
import json
import os
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import yaml

from kuberehearse.rehearsal_profile import RehearsalProfile, profile_for


GITHUB_API = "https://api.github.com"
REPOSITORY = "melnurx/kuberehearse"
TARGET_FILE = "demo/renovate-prometheus/Chart.yaml"
DEPENDENCY = "prometheus"
DEPENDENCY_REPOSITORY = "https://prometheus-community.github.io/helm-charts"
class GitHubCandidateError(RuntimeError):
    """Base class for candidate discovery failures."""


class GitHubUnavailable(GitHubCandidateError):
    """Raised when public GitHub metadata cannot be retrieved."""


class CandidateValidationError(GitHubCandidateError):
    """Raised when a selected PR is no longer the expected upgrade."""


@dataclass(frozen=True)
class UpgradeCandidate:
    pr_number: int
    title: str
    author_login: str
    html_url: str
    base_sha: str
    head_sha: str
    branch_name: str
    changed_file: str
    dependency_name: str
    old_chart_version: str
    new_chart_version: str
    fetched_at: str
    source: str = "github"

    def to_dict(self) -> dict[str, Any]:
        values = asdict(self)
        return {
            "prNumber": values["pr_number"],
            "title": values["title"],
            "authorLogin": values["author_login"],
            "htmlUrl": values["html_url"],
            "baseSha": values["base_sha"],
            "headSha": values["head_sha"],
            "branchName": values["branch_name"],
            "changedFile": values["changed_file"],
            "dependencyName": values["dependency_name"],
            "oldChartVersion": values["old_chart_version"],
            "newChartVersion": values["new_chart_version"],
            "fetchedAt": values["fetched_at"],
            "source": values["source"],
        }


@dataclass(frozen=True)
class RehearsalCandidate:
    """A real GitHub candidate paired with an explicitly supported profile."""

    upgrade: UpgradeCandidate
    profile: RehearsalProfile | None

    @property
    def pr_number(self) -> int:
        return self.upgrade.pr_number

    @property
    def head_sha(self) -> str:
        return self.upgrade.head_sha

    def to_dict(self) -> dict[str, Any]:
        candidate = self.upgrade
        profile = self.profile
        return {
            "pr": {
                "number": candidate.pr_number,
                "title": candidate.title,
                "author": candidate.author_login,
                "url": candidate.html_url,
                "baseSha": candidate.base_sha,
                "headSha": candidate.head_sha,
                "branch": candidate.branch_name,
                "fetchedAt": candidate.fetched_at,
                "source": candidate.source,
            },
            "dependency": {
                "name": candidate.dependency_name,
                "source": profile.dependency_source if profile else None,
                "fromVersion": candidate.old_chart_version,
                "toVersion": candidate.new_chart_version,
                "changedFile": candidate.changed_file,
            },
            "impact": profile.impact_dict() if profile else None,
            "constants": list(profile.constants) if profile else [],
            "rehearsalProfile": profile.id if profile else None,
            "behaviourMetric": profile.behaviour_metric if profile else None,
            "fixtureDisclosure": profile.fixture_disclosure if profile else None,
            "remediation": profile.remediation_dict() if profile else None,
        }


JsonFetcher = Callable[[str], Any]


def _load_chart(chart_yaml: str) -> dict[str, Any]:
    try:
        document = yaml.safe_load(chart_yaml)
    except yaml.YAMLError as error:
        raise CandidateValidationError(f"invalid Helm chart YAML: {error}") from error
    if not isinstance(document, dict) or document.get("apiVersion") != "v2":
        raise CandidateValidationError("candidate file is not a Helm v3 Chart.yaml")
    return document


def _prometheus_dependency(document: dict[str, Any]) -> dict[str, Any]:
    dependencies = document.get("dependencies")
    if not isinstance(dependencies, list):
        raise CandidateValidationError("candidate chart has no dependencies list")
    matches = [
        dependency
        for dependency in dependencies
        if isinstance(dependency, dict) and dependency.get("name") == DEPENDENCY
    ]
    if len(matches) != 1:
        raise CandidateValidationError(
            "candidate chart must contain exactly one Prometheus dependency"
        )
    dependency = matches[0]
    if dependency.get("repository") != DEPENDENCY_REPOSITORY:
        raise CandidateValidationError(
            "candidate Prometheus dependency uses an unexpected repository"
        )
    return dependency


def extract_prometheus_dependency_version(chart_yaml: str) -> str:
    """Return the exact Prometheus dependency version from a Helm v3 chart."""

    dependency = _prometheus_dependency(_load_chart(chart_yaml))
    version = dependency.get("version")
    if not isinstance(version, str):
        raise CandidateValidationError(
            "candidate Prometheus dependency has no string version"
        )
    return version


def validate_chart_transition(old_chart: str, new_chart: str) -> tuple[str, str]:
    """Require one semantic change: the exact Prometheus dependency version."""

    old_document = _load_chart(old_chart)
    new_document = _load_chart(new_chart)
    old_dependency = _prometheus_dependency(old_document)
    new_dependency = _prometheus_dependency(new_document)
    old_version = old_dependency.get("version")
    new_version = new_dependency.get("version")
    if not isinstance(old_version, str) or not isinstance(new_version, str):
        raise CandidateValidationError(
            "candidate Prometheus dependency has no string version"
        )
    normalized_new = copy.deepcopy(new_document)
    _prometheus_dependency(normalized_new)["version"] = old_version
    if normalized_new != old_document:
        raise CandidateValidationError(
            "candidate Chart.yaml contains changes beyond the Prometheus version"
        )
    return old_version, new_version


class GitHubClient:
    """Minimal read-only GitHub REST client for one public repository."""

    def __init__(
        self,
        fetch_json: JsonFetcher | None = None,
        *,
        token: str | None = None,
    ) -> None:
        self._token = token or os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
        self._fetch_json = fetch_json or self._request_json

    def discover(self) -> UpgradeCandidate | None:
        pulls = self._fetch_json(
            f"/repos/{REPOSITORY}/pulls?state=open&per_page=30"
        )
        if not isinstance(pulls, list):
            raise GitHubUnavailable("GitHub returned an invalid pull request list")
        for pull in pulls:
            if not isinstance(pull, dict) or not self._is_renovate_author(pull):
                continue
            try:
                return self._candidate_from_pull(pull)
            except CandidateValidationError:
                continue
        return None

    def fetch_candidate(self, pr_number: int) -> UpgradeCandidate:
        pull = self._fetch_json(f"/repos/{REPOSITORY}/pulls/{pr_number}")
        if not isinstance(pull, dict):
            raise GitHubUnavailable("GitHub returned invalid pull request metadata")
        if pull.get("state") != "open":
            raise CandidateValidationError(f"PR #{pr_number} is not open")
        if not self._is_renovate_author(pull):
            raise CandidateValidationError(f"PR #{pr_number} is not authored by Renovate")
        return self._candidate_from_pull(pull)

    def _candidate_from_pull(self, pull: dict[str, Any]) -> UpgradeCandidate:
        number = pull.get("number")
        if not isinstance(number, int):
            raise CandidateValidationError("pull request has no numeric PR number")
        files = self._fetch_json(
            f"/repos/{REPOSITORY}/pulls/{number}/files?per_page=100"
        )
        if not isinstance(files, list):
            raise GitHubUnavailable("GitHub returned an invalid changed-file list")
        filenames = [
            file.get("filename") for file in files if isinstance(file, dict)
        ]
        if filenames != [TARGET_FILE]:
            raise CandidateValidationError(
                f"PR #{number} must change only {TARGET_FILE}"
            )
        file_metadata = files[0]
        if file_metadata.get("status") != "modified":
            raise CandidateValidationError(
                f"PR #{number} does not modify the existing dependency fixture"
            )
        base_sha = self._nested_string(pull, "base", "sha")
        head_sha = self._nested_string(pull, "head", "sha")
        old_chart = self._chart_at_ref(base_sha)
        new_chart = self._chart_at_ref(head_sha)
        old_version, new_version = validate_chart_transition(old_chart, new_chart)
        html_url = self._required_string(pull, "html_url")
        expected_url = f"https://github.com/{REPOSITORY}/pull/{number}"
        if html_url != expected_url:
            raise CandidateValidationError(
                f"PR #{number} returned an unexpected GitHub URL"
            )
        return UpgradeCandidate(
            pr_number=number,
            title=self._required_string(pull, "title"),
            author_login=self._nested_string(pull, "user", "login"),
            html_url=html_url,
            base_sha=base_sha,
            head_sha=head_sha,
            branch_name=self._nested_string(pull, "head", "ref"),
            changed_file=TARGET_FILE,
            dependency_name=DEPENDENCY,
            old_chart_version=old_version,
            new_chart_version=new_version,
            fetched_at=datetime.now(UTC).isoformat(),
        )

    def _chart_at_ref(self, ref: str) -> str:
        payload = self._fetch_json(
            f"/repos/{REPOSITORY}/contents/{TARGET_FILE}?ref={quote(ref, safe='')}"
        )
        if not isinstance(payload, dict) or payload.get("encoding") != "base64":
            raise GitHubUnavailable("GitHub returned invalid Chart.yaml content")
        content = payload.get("content")
        if not isinstance(content, str):
            raise GitHubUnavailable("GitHub returned empty Chart.yaml content")
        try:
            return base64.b64decode(content).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise GitHubUnavailable("GitHub returned unreadable Chart.yaml content") from error

    @staticmethod
    def _is_renovate_author(pull: dict[str, Any]) -> bool:
        user = pull.get("user")
        login = user.get("login") if isinstance(user, dict) else None
        return isinstance(login, str) and login.lower() in {
            "renovate[bot]",
            "renovate-bot",
        }

    @staticmethod
    def _required_string(payload: dict[str, Any], key: str) -> str:
        value = payload.get(key)
        if not isinstance(value, str) or not value:
            raise CandidateValidationError(f"pull request has no {key}")
        return value

    @staticmethod
    def _nested_string(payload: dict[str, Any], outer: str, inner: str) -> str:
        nested = payload.get(outer)
        value = nested.get(inner) if isinstance(nested, dict) else None
        if not isinstance(value, str) or not value:
            raise CandidateValidationError(
                f"pull request has no {outer}.{inner}"
            )
        return value

    def _request_json(self, path: str) -> Any:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "kuberehearse-hacksprint-demo",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        request = Request(
            GITHUB_API + path,
            headers=headers,
        )
        try:
            with urlopen(request, timeout=8) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            detail = f"HTTP {error.code}"
            if error.code == 403:
                detail += " (public API rate limit may be exhausted)"
            raise GitHubUnavailable(f"GitHub candidate lookup failed: {detail}") from error
        except (URLError, TimeoutError, json.JSONDecodeError) as error:
            raise GitHubUnavailable(f"GitHub candidate lookup failed: {error}") from error


class UpgradeCandidateService:
    """Cache discovery briefly and force fresh validation before execution."""

    def __init__(
        self,
        client: GitHubClient | None = None,
        *,
        cache_seconds: float = 300,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client or GitHubClient()
        self.cache_seconds = cache_seconds
        self.clock = clock
        self._last_state: dict[str, Any] | None = None
        self._last_checked = 0.0
        self._last_candidate: RehearsalCandidate | None = None

    @staticmethod
    def _with_profile(candidate: UpgradeCandidate) -> RehearsalCandidate:
        return RehearsalCandidate(
            upgrade=candidate,
            profile=profile_for(
                candidate.dependency_name,
                candidate.old_chart_version,
                candidate.new_chart_version,
            ),
        )

    def snapshot(self, *, force: bool = False) -> dict[str, Any]:
        now = self.clock()
        if (
            not force
            and self._last_state is not None
            and now - self._last_checked < self.cache_seconds
        ):
            return copy.deepcopy(self._last_state)
        try:
            discovered = self.client.discover()
            candidate = self._with_profile(discovered) if discovered is not None else None
        except GitHubUnavailable as error:
            if self._last_candidate is not None:
                state = {
                    "status": "cached",
                    "candidate": self._last_candidate.to_dict(),
                    "error": str(error),
                }
            else:
                state = {
                    "status": "unavailable",
                    "candidate": None,
                    "error": str(error),
                }
        else:
            self._last_candidate = candidate
            state = {
                "status": (
                    "ready"
                    if candidate is not None and candidate.profile is not None
                    else "unsupported"
                    if candidate is not None
                    else "none"
                ),
                "candidate": candidate.to_dict() if candidate is not None else None,
                "error": (
                    "No rehearsal profile is available for this dependency transition."
                    if candidate is not None and candidate.profile is None
                    else None
                ),
            }
        self._last_state = state
        self._last_checked = now
        return copy.deepcopy(state)

    def validate(self, pr_number: int, head_sha: str) -> RehearsalCandidate:
        try:
            discovered = self.client.fetch_candidate(pr_number)
        except GitHubUnavailable:
            raise
        candidate = self._with_profile(discovered)
        if candidate.head_sha != head_sha:
            raise CandidateValidationError(
                f"PR #{pr_number} changed after selection; refresh and review it again"
            )
        if candidate.profile is None:
            raise CandidateValidationError(
                "No rehearsal profile is available for this dependency transition."
            )
        self._last_candidate = candidate
        self._last_state = {
            "status": "ready",
            "candidate": candidate.to_dict(),
            "error": None,
        }
        self._last_checked = self.clock()
        return candidate
