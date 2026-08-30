"""HTTP assertions used by rehearsal stages."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, replace
from typing import Any

from kuberehearse.scenario import CheckSpec


@dataclass(frozen=True)
class CheckResult:
    phase: str
    name: str
    path: str
    passed: bool
    status: int | None
    content_type: str | None
    duration_seconds: float
    details: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_check(
    base_url: str,
    phase: str,
    spec: CheckSpec,
    version: str,
) -> CheckResult:
    started = time.monotonic()
    deadline = started + spec.eventually_seconds
    while True:
        result = _run_check_once(base_url, phase, spec, version)
        if result.passed or time.monotonic() >= deadline:
            return replace(
                result,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        time.sleep(min(0.5, max(0, deadline - time.monotonic())))


def _json_path(value: object, path: str) -> tuple[bool, object]:
    current = value
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _run_check_once(
    base_url: str,
    phase: str,
    spec: CheckSpec,
    version: str,
) -> CheckResult:
    started = time.monotonic()
    status: int | None = None
    content_type: str | None = None
    errors: list[str] = []

    try:
        request = urllib.request.Request(f"{base_url}{spec.path}", method="GET")
        with urllib.request.urlopen(request, timeout=5) as response:
            status = response.status
            content_type = response.headers.get("Content-Type")
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        status = error.code
        content_type = error.headers.get("Content-Type")
        try:
            body = error.read().decode("utf-8")
        except UnicodeDecodeError as decode_error:
            return CheckResult(
                phase=phase,
                name=spec.name,
                path=spec.path,
                passed=False,
                status=status,
                content_type=content_type,
                duration_seconds=round(time.monotonic() - started, 3),
                details=f"response is not UTF-8: {decode_error}",
            )
    except (urllib.error.URLError, TimeoutError, UnicodeDecodeError) as error:
        return CheckResult(
            phase=phase,
            name=spec.name,
            path=spec.path,
            passed=False,
            status=status,
            content_type=content_type,
            duration_seconds=round(time.monotonic() - started, 3),
            details=f"request failed: {error}",
        )

    if status != spec.status:
        errors.append(f"expected status {spec.status}, got {status}")

    if spec.content_type == "absent" and content_type is not None:
        errors.append(f"expected no Content-Type header, got {content_type!r}")
    if spec.content_type == "prometheus" and not (
        content_type and content_type.startswith("text/plain; version=0.0.4")
    ):
        errors.append(f"expected Prometheus Content-Type, got {content_type!r}")

    for expected_text in spec.contains:
        if expected_text not in body:
            errors.append(f"response does not contain {expected_text!r}")

    expected_json = spec.expected_json(version)
    if expected_json is not None:
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as error:
            errors.append(f"response is not valid JSON: {error}")
        else:
            if not isinstance(parsed, dict):
                errors.append("JSON response is not an object")
            else:
                for key, expected_value in expected_json.items():
                    found, actual_value = _json_path(parsed, key)
                    if not found:
                        errors.append(f"JSON path {key!r} was not found")
                    elif actual_value != expected_value:
                        errors.append(
                            f"JSON path {key!r}: expected {expected_value!r}, "
                            f"got {actual_value!r}"
                        )

    return CheckResult(
        phase=phase,
        name=spec.name,
        path=spec.path,
        passed=not errors,
        status=status,
        content_type=content_type,
        duration_seconds=round(time.monotonic() - started, 3),
        details="; ".join(errors) if errors else "all assertions passed",
    )
