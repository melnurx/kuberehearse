"""Deterministic application upgrade rehearsal runner."""

from __future__ import annotations

import json
import platform
import shlex
import shutil
import socket
import subprocess
import time
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from kuberehearse.checks import CheckResult, run_check
from kuberehearse.scenario import Scenario, VersionSpec


class RehearsalError(RuntimeError):
    """Raised when a rehearsal command or assertion fails."""


@dataclass(frozen=True)
class StageResult:
    name: str
    passed: bool
    duration_seconds: float
    details: str


class CommandRecorder:
    def __init__(self, output_dir: Path, workdir: Path) -> None:
        self.output_dir = output_dir
        self.workdir = workdir
        self.index = 0

    def run(
        self,
        stage: str,
        command: list[str],
        *,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        self.index += 1
        slug = "".join(character if character.isalnum() else "-" for character in stage)
        log_path = self.output_dir / "commands" / f"{self.index:02d}-{slug}.log"
        print(f"[{stage}] $ {shlex.join(command)}", flush=True)
        completed = subprocess.run(
            command,
            cwd=self.workdir,
            text=True,
            capture_output=True,
            check=False,
        )
        log_path.write_text(
            f"$ {shlex.join(command)}\n"
            f"exit_code={completed.returncode}\n\n"
            f"--- stdout ---\n{completed.stdout}\n"
            f"--- stderr ---\n{completed.stderr}\n",
            encoding="utf-8",
        )
        if completed.stdout.strip():
            print(completed.stdout.rstrip(), flush=True)
        if completed.stderr.strip():
            print(completed.stderr.rstrip(), flush=True)
        if check and completed.returncode != 0:
            raise RehearsalError(
                f"{stage} failed with exit code {completed.returncode}; see {log_path}"
            )
        return completed


class RehearsalRunner:
    def __init__(
        self,
        scenario: Scenario,
        scenario_path: Path,
        workdir: Path,
        output_root: Path,
    ) -> None:
        self.scenario = scenario
        self.scenario_path = scenario_path
        self.workdir = workdir.resolve()
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
        self.output_dir = output_root.resolve() / f"{scenario.name}-{timestamp}"
        (self.output_dir / "commands").mkdir(parents=True)
        shutil.copy2(scenario_path, self.output_dir / "scenario.yaml")
        self.commands = CommandRecorder(self.output_dir, self.workdir)
        self.started_at = datetime.now(UTC)
        self.stages: list[StageResult] = []
        self.checks: list[CheckResult] = []
        self.cluster_created = False

    def run(self) -> Path:
        verdict = "PASS"
        failure: str | None = None
        try:
            self._stage("preflight", self._preflight)
            self._stage("cluster", self._ensure_cluster)
            self._stage(
                "baseline-deploy",
                lambda: self._deploy("baseline", self.scenario.baseline),
            )
            self._stage(
                "baseline-checks",
                lambda: self._checks("baseline", self.scenario.baseline),
            )
            self._stage(
                "upgrade-deploy",
                lambda: self._deploy("upgrade", self.scenario.upgrade),
            )
            self._stage(
                "upgrade-checks",
                lambda: self._checks("upgrade", self.scenario.upgrade),
            )
        except Exception as error:
            verdict = "FAIL"
            failure = str(error)
        finally:
            self._write_report(verdict, failure)

        print(f"\n{verdict}: {self.scenario.name}", flush=True)
        print(f"Report: {self.output_dir / 'report.md'}", flush=True)
        if failure is not None:
            raise RehearsalError(failure)
        return self.output_dir

    def _stage(self, name: str, action: Callable[[], None]) -> None:
        started = time.monotonic()
        print(f"\n== {name} ==", flush=True)
        try:
            action()
        except Exception as error:
            self.stages.append(
                StageResult(
                    name=name,
                    passed=False,
                    duration_seconds=round(time.monotonic() - started, 3),
                    details=str(error),
                )
            )
            raise
        self.stages.append(
            StageResult(
                name=name,
                passed=True,
                duration_seconds=round(time.monotonic() - started, 3),
                details="completed",
            )
        )

    def _preflight(self) -> None:
        missing = [
            command
            for command in ("docker", "k3d", "kubectl", "helm")
            if shutil.which(command) is None
        ]
        if missing:
            raise RehearsalError(f"required commands not found: {', '.join(missing)}")
        self.commands.run("docker-info", ["docker", "info"])
        self.commands.run("k3d-version", ["k3d", "version"])
        self.commands.run("kubectl-version", ["kubectl", "version", "--client=true"])
        self.commands.run("helm-version", ["helm", "version", "--short"])

    def _ensure_cluster(self) -> None:
        existing = self.commands.run(
            "cluster-get",
            ["k3d", "cluster", "get", self.scenario.cluster_name],
            check=False,
        )
        if existing.returncode == 0:
            print(f"Using existing cluster {self.scenario.cluster_name}", flush=True)
        else:
            self.commands.run(
                "cluster-create",
                ["k3d", "cluster", "create", self.scenario.cluster_name],
            )
            self.cluster_created = True
        self.commands.run(
            "cluster-kubeconfig",
            [
                "k3d",
                "kubeconfig",
                "merge",
                self.scenario.cluster_name,
                "--kubeconfig-merge-default",
                "--kubeconfig-switch-context",
            ],
        )

    def _deploy(self, phase: str, version: VersionSpec) -> None:
        image = f"{self.scenario.image_repository}:{version.image_tag}"
        context = str((self.workdir / self.scenario.build_context).resolve())
        dockerfile = str((self.workdir / self.scenario.dockerfile).resolve())
        chart = str((self.workdir / self.scenario.chart).resolve())

        self.commands.run(
            f"{phase}-build",
            ["docker", "build", "--tag", image, "--file", dockerfile, context],
        )
        self.commands.run(
            f"{phase}-image-inspect",
            [
                "docker",
                "image",
                "inspect",
                image,
                "--format",
                "{{.Os}}/{{.Architecture}} user={{.Config.User}}",
            ],
        )
        self.commands.run(
            f"{phase}-image-import",
            [
                "k3d",
                "image",
                "import",
                image,
                "--cluster",
                self.scenario.cluster_name,
            ],
        )
        self.commands.run(
            f"{phase}-helm-upgrade",
            self._helm_command(phase, version, chart),
        )
        for deployment in self.scenario.deployments:
            self.commands.run(
                f"{phase}-rollout-{deployment}",
                [
                    "kubectl",
                    "rollout",
                    "status",
                    f"deployment/{deployment}",
                    "--namespace",
                    self.scenario.namespace,
                    "--timeout=120s",
                ],
            )
        self.commands.run(
            f"{phase}-status",
            [
                "kubectl",
                "get",
                "deployment,pods,service",
                "--namespace",
                self.scenario.namespace,
                "-o",
                "wide",
            ],
        )

    def _helm_command(
        self, phase: str, version: VersionSpec, chart: str
    ) -> list[str]:
        command = [
                "helm",
                "upgrade",
                "--install",
                self.scenario.release,
                chart,
                "--namespace",
                self.scenario.namespace,
                "--create-namespace",
                "--set",
                f"image.repository={self.scenario.image_repository}",
                "--set-string",
                f"image.tag={version.image_tag}",
                "--set-string",
                f"app.version={version.app_version}",
        ]
        for key, value in version.helm_values:
            command.extend(["--set-string", f"{key}={value}"])
        return command

    def _checks(self, phase: str, version: VersionSpec) -> None:
        targets = {
            (check.service or self.scenario.service, check.port)
            for check in self.scenario.checks
        }
        with ExitStack() as stack:
            base_urls = {
                target: stack.enter_context(
                    self._port_forward(phase, target[0], target[1])
                )
                for target in targets
            }
            phase_results = [
                run_check(
                    base_urls[(check.service or self.scenario.service, check.port)],
                    phase,
                    check,
                    version.app_version,
                )
                for check in self.scenario.checks
            ]
        self.checks.extend(phase_results)
        for result in phase_results:
            marker = "PASS" if result.passed else "FAIL"
            print(f"[{marker}] {result.name}: {result.details}", flush=True)
        failed = [result.name for result in phase_results if not result.passed]
        if failed:
            raise RehearsalError(f"{phase} checks failed: {', '.join(failed)}")

    @contextmanager
    def _port_forward(self, phase: str, service: str, target_port: int) -> Iterator[str]:
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]

        safe_service = "".join(
            character if character.isalnum() else "-" for character in service
        )
        log_path = self.output_dir / f"{phase}-{safe_service}-port-forward.log"
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [
                    "kubectl",
                    "port-forward",
                    f"service/{service}",
                    f"{port}:{target_port}",
                    "--namespace",
                    self.scenario.namespace,
                ],
                cwd=self.workdir,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
            )
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RehearsalError(
                            f"{phase} port-forward exited early; see {log_path}"
                        )
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            break
                    except OSError:
                        time.sleep(0.2)
                else:
                    raise RehearsalError(
                        f"{phase} port-forward did not become ready; see {log_path}"
                    )
                yield f"http://127.0.0.1:{port}"
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

    def _write_report(self, verdict: str, failure: str | None) -> None:
        finished_at = datetime.now(UTC)
        report: dict[str, Any] = {
            "scenario": self.scenario.name,
            "verdict": verdict,
            "startedAt": self.started_at.isoformat(),
            "finishedAt": finished_at.isoformat(),
            "durationSeconds": round(
                (finished_at - self.started_at).total_seconds(), 3
            ),
            "environment": {
                "system": platform.system(),
                "machine": platform.machine(),
                "cluster": self.scenario.cluster_name,
                "clusterCreated": self.cluster_created,
            },
            "baseline": asdict(self.scenario.baseline),
            "upgrade": asdict(self.scenario.upgrade),
            "stages": [asdict(stage) for stage in self.stages],
            "checks": [check.to_dict() for check in self.checks],
            "failure": failure,
        }
        (self.output_dir / "report.json").write_text(
            json.dumps(report, indent=2) + "\n",
            encoding="utf-8",
        )

        lines = [
            f"# KubeRehearse: {self.scenario.name}",
            "",
            f"**Verdict:** {verdict}",
            f"**Duration:** {report['durationSeconds']} seconds",
            f"**Platform:** {platform.system()}/{platform.machine()}",
            "",
            "## Stages",
            "",
            "| Stage | Result | Seconds | Details |",
            "|---|---:|---:|---|",
        ]
        lines.extend(
            f"| {stage.name} | {'PASS' if stage.passed else 'FAIL'} | "
            f"{stage.duration_seconds} | {stage.details} |"
            for stage in self.stages
        )
        lines.extend(
            [
                "",
                "## Checks",
                "",
                "| Phase | Check | Result | Status | Details |",
                "|---|---|---:|---:|---|",
            ]
        )
        lines.extend(
            f"| {check.phase} | {check.name} | "
            f"{'PASS' if check.passed else 'FAIL'} | {check.status or '-'} | "
            f"{check.details} |"
            for check in self.checks
        )
        if failure:
            lines.extend(["", "## Failure", "", failure])
        lines.extend(
            [
                "",
                "Command stdout and stderr are retained in `commands/`.",
                "",
            ]
        )
        (self.output_dir / "report.md").write_text(
            "\n".join(lines),
            encoding="utf-8",
        )
