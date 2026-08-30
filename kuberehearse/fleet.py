"""Concurrent orchestration for selectable Daytona demo universes."""

from __future__ import annotations

import copy
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from kuberehearse.daytona import (
    DaytonaAdapter,
    DaytonaRehearsalFailed,
)
from kuberehearse.scenario import Scenario, load_scenario


STEP_NAMES = (
    "Provision sandbox",
    "Start Kubernetes",
    "Install baseline",
    "Verify baseline",
    "Apply upgrade",
    "Verify behaviour",
    "Preserve evidence",
)

STAGE_TO_STEP = {
    "cluster": 1,
    "baseline-deploy": 2,
    "baseline-checks": 3,
    "upgrade-deploy": 4,
    "upgrade-checks": 5,
}


@dataclass(frozen=True)
class UniverseSpec:
    id: str
    label: str
    title: str
    sandbox: str
    scenario: str
    expected_result: str
    intent: str


UNIVERSES = (
    UniverseSpec(
        id="control",
        label="BASELINE",
        title="What works now",
        sandbox="kuberehearse-control",
        scenario="scenarios/prometheus-control.yaml",
        expected_result="PASS",
        intent="Prove the current platform contract behaves correctly.",
    ),
    UniverseSpec(
        id="proposed",
        label="PR CANDIDATE",
        title="What happens if we merge this dependency upgrade",
        sandbox="kuberehearse-proposed",
        scenario="scenarios/prometheus-2-to-3.yaml",
        expected_result="FAIL",
        intent="Apply Prometheus 3.0.0 with the application and exporter unchanged.",
    ),
    UniverseSpec(
        id="remediated",
        label="CANDIDATE REMEDIATION",
        title="Does a proposed compatibility fix restore behaviour?",
        sandbox="kuberehearse-remediated",
        scenario="scenarios/prometheus-2-to-3-fixed.yaml",
        expected_result="PASS",
        intent="Verify a proposed compatibility fallback without changing the application or exporter.",
    ),
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _helm_values(scenario: Scenario, phase: str) -> dict[str, str]:
    version = scenario.baseline if phase == "baseline" else scenario.upgrade
    return dict(version.helm_values)


def _version_summary(scenario: Scenario, phase: str) -> dict[str, str]:
    values = _helm_values(scenario, phase)
    return {
        "prometheus": values.get("prometheus.image.tag", "unknown").removeprefix("v"),
        "scrapePath": values.get("prometheus.scrapePath", "unknown"),
        "fallbackProtocol": values.get("prometheus.fallbackScrapeProtocol", ""),
    }


@dataclass
class FleetStep:
    name: str
    state: str = "pending"

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "state": self.state}


@dataclass
class FleetJob:
    spec: UniverseSpec
    baseline: dict[str, str]
    upgrade: dict[str, str]
    state: str = "pending"
    stage: str = "Waiting for launch"
    result: str | None = None
    expectation_met: bool | None = None
    sandbox_id: str | None = None
    sandbox_created: bool | None = None
    started_at: str | None = None
    finished_at: str | None = None
    duration_seconds: float | None = None
    report_path: str | None = None
    report: dict[str, Any] | None = None
    error: str | None = None
    steps: list[FleetStep] = field(
        default_factory=lambda: [FleetStep(name) for name in STEP_NAMES]
    )

    def to_dict(self, now: datetime) -> dict[str, Any]:
        elapsed = self.duration_seconds
        if elapsed is None and self.started_at is not None:
            started = datetime.fromisoformat(self.started_at)
            elapsed = round((now - started).total_seconds(), 1)
        return {
            "id": self.spec.id,
            "label": self.spec.label,
            "title": self.spec.title,
            "sandbox": self.spec.sandbox,
            "sandboxId": self.sandbox_id,
            "sandboxCreated": self.sandbox_created,
            "scenario": self.spec.scenario,
            "intent": self.spec.intent,
            "expectedResult": self.spec.expected_result,
            "state": self.state,
            "stage": self.stage,
            "result": self.result,
            "expectationMet": self.expectation_met,
            "baseline": self.baseline,
            "upgrade": self.upgrade,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "elapsedSeconds": elapsed or 0,
            "reportPath": self.report_path,
            "checks": (self.report or {}).get("checks", []),
            "stages": (self.report or {}).get("stages", []),
            "failure": (self.report or {}).get("failure"),
            "error": self.error,
            "steps": [step.to_dict() for step in self.steps],
        }


AdapterFactory = Callable[..., DaytonaAdapter]


class DemoAlreadyRunning(RuntimeError):
    """Raised when a second fleet run is requested while one is active."""


class DemoFleet:
    """Own live state for a selected subset of proven Daytona universes."""

    def __init__(
        self,
        *,
        workdir: Path,
        output_root: Path = Path(".rehearsals/fleet"),
        region: str = "eu",
        cpu: int = 2,
        memory: int = 3,
        disk: int = 10,
        auto_stop: int = 60,
        dockerfile: Path = Path("Dockerfile.daytona"),
        sync: bool = True,
        cleanup: str | None = None,
        adapter_factory: AdapterFactory = DaytonaAdapter,
        universes: tuple[str, ...] | None = None,
    ) -> None:
        self.workdir = workdir.resolve()
        self.output_root = output_root.resolve()
        self.region = region
        self.cpu = cpu
        self.memory = memory
        self.disk = disk
        self.auto_stop = auto_stop
        self.dockerfile = dockerfile
        self.sync = sync
        self.cleanup = cleanup
        self.adapter_factory = adapter_factory
        requested = universes or tuple(spec.id for spec in UNIVERSES)
        available = {spec.id: spec for spec in UNIVERSES}
        unknown = [universe_id for universe_id in requested if universe_id not in available]
        if unknown:
            raise ValueError(f"unknown demo universe: {', '.join(unknown)}")
        if not requested or len(set(requested)) != len(requested):
            raise ValueError("demo universes must be non-empty and unique")
        self.universe_specs = tuple(available[universe_id] for universe_id in requested)
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self.run_id: str | None = None
        self.state = "idle"
        self.started_at: str | None = None
        self.finished_at: str | None = None
        self.candidate: dict[str, Any] | None = None
        self.jobs = self._new_jobs()

    def _new_jobs(self) -> dict[str, FleetJob]:
        jobs: dict[str, FleetJob] = {}
        for spec in self.universe_specs:
            scenario = load_scenario(self.workdir / spec.scenario)
            jobs[spec.id] = FleetJob(
                spec=spec,
                baseline=_version_summary(scenario, "baseline"),
                upgrade=_version_summary(scenario, "upgrade"),
            )
        return jobs

    @property
    def running(self) -> bool:
        with self._lock:
            return self.state == "running"

    def start(self, candidate: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if self.state == "running":
                raise DemoAlreadyRunning("the Daytona fleet is already running")
            self._reset_locked(candidate)
            self._thread = threading.Thread(
                target=self._run_fleet,
                name="kuberehearse-demo-fleet",
                daemon=True,
            )
            self._thread.start()
            return self.snapshot()

    def run_sync(self, candidate: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if self.state == "running":
                raise DemoAlreadyRunning("the Daytona fleet is already running")
            self._reset_locked(candidate)
        self._run_fleet()
        return self.snapshot()

    def wait(self, timeout: float | None = None) -> bool:
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _reset_locked(self, candidate: dict[str, Any] | None = None) -> None:
        started = _utc_now()
        self.run_id = started.strftime("%Y%m%dT%H%M%S.%fZ")
        self.state = "running"
        self.started_at = started.isoformat()
        self.finished_at = None
        self.candidate = copy.deepcopy(candidate)
        self.jobs = self._new_jobs()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = _utc_now()
            jobs = [self.jobs[spec.id].to_dict(now) for spec in self.universe_specs]
            summary = {
                "sandboxes": len(jobs),
                "pending": sum(job["state"] == "pending" for job in jobs),
                "running": sum(job["state"] == "running" for job in jobs),
                "completed": sum(job["state"] == "complete" for job in jobs),
                "errors": sum(job["state"] == "error" for job in jobs),
                "passed": sum(job["result"] == "PASS" for job in jobs),
                "failed": sum(job["result"] == "FAIL" for job in jobs),
            }
            snapshot = {
                "runId": self.run_id,
                "state": self.state,
                "startedAt": self.started_at,
                "finishedAt": self.finished_at,
                "candidate": copy.deepcopy(self.candidate),
                "summary": summary,
                "jobs": jobs,
                "insight": self._failure_insight_locked(),
            }
            return copy.deepcopy(snapshot)

    def job_snapshot(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self.jobs.get(job_id)
            return job.to_dict(_utc_now()) if job is not None else None

    def report(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self.jobs.get(job_id)
            return copy.deepcopy(job.report) if job is not None else None

    def _run_fleet(self) -> None:
        with ThreadPoolExecutor(
            max_workers=len(self.universe_specs),
            thread_name_prefix="kuberehearse-universe",
        ) as executor:
            futures = {
                executor.submit(self._run_universe, spec): spec.id
                for spec in self.universe_specs
            }
            for future in as_completed(futures):
                job_id = futures[future]
                try:
                    future.result()
                except Exception as error:  # defensive boundary around each worker
                    self._mark_error(job_id, error)

        with self._lock:
            self.state = "complete"
            self.finished_at = _utc_now().isoformat()
            self._write_fleet_report_locked()

    def _run_universe(self, spec: UniverseSpec) -> None:
        scenario_path = self.workdir / spec.scenario
        scenario = load_scenario(scenario_path)
        run_root = self.output_root / str(self.run_id) / spec.id
        callback = lambda event, payload: self._handle_event(spec.id, event, payload)
        adapter = self.adapter_factory(
            scenario=scenario,
            scenario_path=scenario_path,
            workdir=self.workdir,
            output_root=run_root,
            sandbox=spec.sandbox,
            region=self.region,
            cpu=self.cpu,
            memory=self.memory,
            disk=self.disk,
            auto_stop=self.auto_stop,
            dockerfile=self.dockerfile,
            sync=self.sync,
            cleanup=self.cleanup,
            event_callback=callback,
        )
        report_path: Path
        try:
            report_path = adapter.run()
        except DaytonaRehearsalFailed as error:
            report_path = error.local_report
        self._finish_from_report(spec.id, report_path)

    def _handle_event(
        self, job_id: str, event: str, payload: dict[str, Any]
    ) -> None:
        with self._lock:
            job = self.jobs[job_id]
            if event == "adapter_started":
                job.state = "running"
                job.started_at = _utc_now().isoformat()
                job.stage = "Provisioning Daytona sandbox"
                job.steps[0].state = "running"
            elif event == "sandbox_ready":
                job.sandbox_id = payload.get("sandbox_id")
                job.sandbox_created = bool(payload.get("created"))
                job.steps[0].state = "complete"
                job.stage = "Sandbox ready · synchronising source"
            elif event == "source_ready":
                job.stage = "Starting deterministic rehearsal"
            elif event == "rehearsal_stage":
                stage = str(payload.get("stage", ""))
                job.stage = stage
                step_index = STAGE_TO_STEP.get(stage)
                if step_index is not None:
                    for index in range(step_index):
                        if job.steps[index].state not in {"failed", "error"}:
                            job.steps[index].state = "complete"
                    job.steps[step_index].state = "running"
            elif event == "evidence_started":
                job.stage = "Preserving deterministic evidence"
                job.steps[6].state = "running"
            elif event == "evidence_ready":
                job.report_path = payload.get("local_report")

    def _finish_from_report(self, job_id: str, report_path: Path) -> None:
        report_file = report_path.parent / "report.json"
        report = json.loads(report_file.read_text(encoding="utf-8"))
        metadata_file = report_path.parent / "daytona.json"
        metadata = (
            json.loads(metadata_file.read_text(encoding="utf-8"))
            if metadata_file.is_file()
            else {}
        )
        with self._lock:
            job = self.jobs[job_id]
            job.report = report
            job.report_path = str(report_path)
            job.sandbox_id = metadata.get("sandboxId", job.sandbox_id)
            job.sandbox_created = metadata.get("sandboxCreated", job.sandbox_created)
            job.result = report.get("verdict")
            job.expectation_met = job.result == job.spec.expected_result
            job.finished_at = _utc_now().isoformat()
            if job.started_at is not None:
                job.duration_seconds = round(
                    (
                        datetime.fromisoformat(job.finished_at)
                        - datetime.fromisoformat(job.started_at)
                    ).total_seconds(),
                    1,
                )
            job.state = "complete"
            job.stage = (
                "Behavioural regression detected"
                if job.result == "FAIL"
                else "Universe verified"
            )
            self._reconcile_steps(job, report)

    def _reconcile_steps(self, job: FleetJob, report: dict[str, Any]) -> None:
        job.steps[0].state = "complete"
        stages = {stage["name"]: stage for stage in report.get("stages", [])}
        for stage_name, step_index in STAGE_TO_STEP.items():
            stage = stages.get(stage_name)
            if stage is None:
                job.steps[step_index].state = "pending"
            else:
                job.steps[step_index].state = (
                    "complete" if stage.get("passed") else "failed"
                )
        job.steps[6].state = "complete"

    def _mark_error(self, job_id: str, error: Exception) -> None:
        with self._lock:
            job = self.jobs[job_id]
            if job.state == "complete":
                return
            job.state = "error"
            job.stage = "Worker error"
            job.error = str(error)
            job.finished_at = _utc_now().isoformat()
            running_step = next(
                (step for step in job.steps if step.state == "running"), None
            )
            if running_step is not None:
                running_step.state = "error"

    def _failure_insight_locked(self) -> dict[str, Any] | None:
        job = self.jobs.get("proposed")
        if job is None or job.report is None or job.result != "FAIL":
            return None
        stages = {stage["name"]: stage for stage in job.report.get("stages", [])}
        upgrade_checks = [
            check
            for check in job.report.get("checks", [])
            if check.get("phase") == "upgrade"
        ]
        behaviour = next(
            (check for check in reversed(upgrade_checks) if not check.get("passed")),
            upgrade_checks[-1] if upgrade_checks else {},
        )
        platform = next(
            (check for check in upgrade_checks if check is not behaviour),
            {},
        )
        details = str(behaviour.get("details", ""))
        values = re.search(r"expected '([^']+)', got '([^']+)'", details)
        candidate = self.candidate or {}
        impact = candidate.get("impact") or {}
        return {
            "title": "Behavioural regression detected",
            "deployment": bool(stages.get("upgrade-deploy", {}).get("passed")),
            "platformReady": bool(platform.get("passed")),
            "behaviourPassed": bool(behaviour.get("passed")),
            "metric": candidate.get("behaviourMetric"),
            "expected": values.group(1) if values else None,
            "observed": values.group(2) if values else None,
            "details": behaviour.get("details"),
            "component": impact.get("component"),
            "baselineVersion": impact.get("fromVersion"),
            "upgradeVersion": impact.get("toVersion"),
        }

    def _write_fleet_report_locked(self) -> None:
        directory = self.output_root / str(self.run_id)
        directory.mkdir(parents=True, exist_ok=True)
        snapshot = self.snapshot()
        (directory / "fleet.json").write_text(
            json.dumps(snapshot, indent=2) + "\n",
            encoding="utf-8",
        )
