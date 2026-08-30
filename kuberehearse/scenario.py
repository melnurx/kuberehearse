"""Scenario loading and validation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class ScenarioError(ValueError):
    """Raised when a scenario does not match the supported contract."""


@dataclass(frozen=True)
class VersionSpec:
    image_tag: str
    app_version: str
    helm_values: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class CheckSpec:
    name: str
    path: str
    status: int
    json_expect: dict[str, Any] | None
    contains: tuple[str, ...]
    content_type: str
    service: str | None = None
    port: int = 80
    eventually_seconds: float = 0

    def expected_json(self, version: str) -> dict[str, Any] | None:
        if self.json_expect is None:
            return None
        return {
            key: version if value == "$version" else value
            for key, value in self.json_expect.items()
        }


@dataclass(frozen=True)
class Scenario:
    name: str
    cluster_name: str
    build_context: str
    dockerfile: str
    image_repository: str
    chart: str
    release: str
    namespace: str
    deployment: str
    deployments: tuple[str, ...]
    service: str
    baseline: VersionSpec
    upgrade: VersionSpec
    checks: tuple[CheckSpec, ...]


def _mapping(value: Any, location: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ScenarioError(f"{location} must be a mapping")
    return value


def _string(mapping: dict[str, Any], key: str, location: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ScenarioError(f"{location}.{key} must be a non-empty string")
    return value


def _version(mapping: dict[str, Any], location: str) -> VersionSpec:
    helm_values_value = mapping.get("helmValues", {})
    helm_values = _mapping(helm_values_value, f"{location}.helmValues")
    normalized_values: list[tuple[str, str]] = []
    for key, value in helm_values.items():
        if not isinstance(key, str) or not key.strip():
            raise ScenarioError(f"{location}.helmValues keys must be non-empty strings")
        if not isinstance(value, (str, int, float, bool)):
            raise ScenarioError(f"{location}.helmValues.{key} must be a scalar")
        normalized = str(value).lower() if isinstance(value, bool) else str(value)
        normalized_values.append((key, normalized))
    return VersionSpec(
        image_tag=_string(mapping, "imageTag", location),
        app_version=_string(mapping, "appVersion", location),
        helm_values=tuple(normalized_values),
    )


def _check(value: Any, index: int) -> CheckSpec:
    location = f"spec.checks[{index}]"
    mapping = _mapping(value, location)
    name = _string(mapping, "name", location)
    path = _string(mapping, "path", location)
    if not path.startswith("/"):
        raise ScenarioError(f"{location}.path must start with /")

    status = mapping.get("status", 200)
    if not isinstance(status, int) or status < 100 or status > 599:
        raise ScenarioError(f"{location}.status must be a valid HTTP status")

    json_expect = mapping.get("json")
    if json_expect is not None:
        json_expect = _mapping(json_expect, f"{location}.json")

    contains_value = mapping.get("contains", [])
    if not isinstance(contains_value, list) or not all(
        isinstance(item, str) for item in contains_value
    ):
        raise ScenarioError(f"{location}.contains must be a list of strings")

    content_type = mapping.get("contentType", "any")
    if content_type not in {"any", "absent", "prometheus"}:
        raise ScenarioError(
            f"{location}.contentType must be any, absent, or prometheus"
        )

    service = mapping.get("service")
    if service is not None and (not isinstance(service, str) or not service.strip()):
        raise ScenarioError(f"{location}.service must be a non-empty string")
    port = mapping.get("port", 80)
    if not isinstance(port, int) or port < 1 or port > 65535:
        raise ScenarioError(f"{location}.port must be between 1 and 65535")
    eventually_seconds = mapping.get("eventuallySeconds", 0)
    if not isinstance(eventually_seconds, (int, float)) or eventually_seconds < 0:
        raise ScenarioError(f"{location}.eventuallySeconds must be zero or greater")

    return CheckSpec(
        name=name,
        path=path,
        status=status,
        json_expect=json_expect,
        contains=tuple(contains_value),
        content_type=content_type,
        service=service,
        port=port,
        eventually_seconds=float(eventually_seconds),
    )


def load_scenario(path: Path) -> Scenario:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ScenarioError(f"cannot read scenario {path}: {error}") from error
    except yaml.YAMLError as error:
        raise ScenarioError(f"invalid YAML in {path}: {error}") from error

    root = _mapping(data, "scenario")
    if root.get("apiVersion") != "kuberehearse.dev/v1alpha1":
        raise ScenarioError("apiVersion must be kuberehearse.dev/v1alpha1")
    if root.get("kind") != "Rehearsal":
        raise ScenarioError("kind must be Rehearsal")

    metadata = _mapping(root.get("metadata"), "metadata")
    spec = _mapping(root.get("spec"), "spec")
    cluster = _mapping(spec.get("cluster"), "spec.cluster")
    build = _mapping(spec.get("build"), "spec.build")
    helm = _mapping(spec.get("helm"), "spec.helm")
    baseline = _mapping(spec.get("baseline"), "spec.baseline")
    upgrade = _mapping(spec.get("upgrade"), "spec.upgrade")

    deployment = _string(helm, "deployment", "spec.helm")
    deployments_value = helm.get("deployments", [deployment])
    if not isinstance(deployments_value, list) or not deployments_value or not all(
        isinstance(item, str) and item.strip() for item in deployments_value
    ):
        raise ScenarioError("spec.helm.deployments must be a non-empty list of strings")
    deployments = tuple(deployments_value)
    if len(deployments) != len(set(deployments)):
        raise ScenarioError("spec.helm.deployments must be unique")

    checks_value = spec.get("checks")
    if not isinstance(checks_value, list) or not checks_value:
        raise ScenarioError("spec.checks must be a non-empty list")
    checks = tuple(_check(value, index) for index, value in enumerate(checks_value))
    names = [check.name for check in checks]
    if len(names) != len(set(names)):
        raise ScenarioError("spec.checks names must be unique")

    return Scenario(
        name=_string(metadata, "name", "metadata"),
        cluster_name=_string(cluster, "name", "spec.cluster"),
        build_context=_string(build, "context", "spec.build"),
        dockerfile=_string(build, "dockerfile", "spec.build"),
        image_repository=_string(build, "repository", "spec.build"),
        chart=_string(helm, "chart", "spec.helm"),
        release=_string(helm, "release", "spec.helm"),
        namespace=_string(helm, "namespace", "spec.helm"),
        deployment=deployment,
        deployments=deployments,
        service=_string(helm, "service", "spec.helm"),
        baseline=_version(baseline, "spec.baseline"),
        upgrade=_version(upgrade, "spec.upgrade"),
        checks=checks,
    )
