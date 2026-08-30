"""Deterministic mappings from dependency upgrades to rehearsal fixtures."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RehearsalProfile:
    """Describe one supported dependency boundary without coupling it to the UI."""

    id: str
    dependency_name: str
    dependency_source: str
    dependency_from_version: str
    dependency_to_version: str
    impact_component: str
    impact_from_version: str
    impact_to_version: str
    impact_severity: str
    constants: tuple[str, ...]
    behaviour_metric: str
    fixture_disclosure: str
    remediation_name: str
    remediation_summary: str
    remediation_detail: str

    def impact_dict(self) -> dict[str, Any]:
        return {
            "component": self.impact_component,
            "fromVersion": self.impact_from_version,
            "toVersion": self.impact_to_version,
            "severity": self.impact_severity,
        }

    def remediation_dict(self) -> dict[str, str]:
        return {
            "name": self.remediation_name,
            "summary": self.remediation_summary,
            "detail": self.remediation_detail,
        }


PROMETHEUS_2_TO_3 = RehearsalProfile(
    id="prometheus-2-to-3",
    dependency_name="prometheus",
    dependency_source="prometheus-community/prometheus",
    dependency_from_version="25.30.0",
    dependency_to_version="26.0.0",
    impact_component="Prometheus runtime",
    impact_from_version="2.55.1",
    impact_to_version="3.0.0",
    impact_severity="MAJOR RUNTIME BOUNDARY",
    constants=("Application unchanged", "Exporter unchanged"),
    behaviour_metric="up",
    fixture_disclosure=(
        "The real Renovate PR identifies the upstream chart transition. "
        "KubeRehearse executes the exact Prometheus 2.55.1 → 3.0.0 behavioural "
        "boundary introduced by that dependency change in its lightweight "
        "Kubernetes rehearsal fixture."
    ),
    remediation_name="Known compatibility remediation",
    remediation_summary=(
        "A documented compatibility fallback for legacy exporters can be "
        "verified in a third isolated future."
    ),
    remediation_detail="fallback_scrape_protocol: PrometheusText0.0.4",
)


PROFILES = (PROMETHEUS_2_TO_3,)


def profile_for(
    dependency_name: str,
    from_version: str,
    to_version: str,
) -> RehearsalProfile | None:
    """Return a supported profile, never an inferred or guessed mapping."""

    for profile in PROFILES:
        if (
            profile.dependency_name == dependency_name
            and profile.dependency_from_version == from_version
            and profile.dependency_to_version == to_version
        ):
            return profile
    return None
