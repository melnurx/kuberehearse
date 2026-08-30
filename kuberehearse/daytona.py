"""Host-side Daytona sandbox orchestration."""

from __future__ import annotations

import base64
import io
import json
import shlex
import subprocess
import tarfile
import time
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from kuberehearse.scenario import Scenario


class DaytonaError(RuntimeError):
    """Raised when Daytona lifecycle or remote execution fails."""


class DaytonaRehearsalFailed(DaytonaError):
    """A rehearsal produced a deterministic FAIL report inside Daytona."""

    def __init__(
        self,
        message: str,
        *,
        local_report: Path,
        remote_report: PurePosixPath,
        returncode: int,
    ) -> None:
        super().__init__(message)
        self.local_report = local_report
        self.remote_report = remote_report
        self.returncode = returncode


DaytonaEventCallback = Callable[[str, dict[str, Any]], None]


REMOTE_REPOSITORY = PurePosixPath("/workspace/kuberehearse")
SYNC_ARCHIVE = PurePosixPath("/tmp/kuberehearse-sync.tar.gz.b64")
SYNC_CHUNK_SIZE = 48_000
EXCLUDED_PARTS = {
    ".git",
    ".rehearsals",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".DS_Store",
}


def create_workspace_bundle(workdir: Path) -> bytes:
    """Create a small source-only tarball for an existing sandbox."""

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in sorted(workdir.rglob("*")):
            relative = path.relative_to(workdir)
            if any(part in EXCLUDED_PARTS for part in relative.parts):
                continue
            archive.add(path, arcname=relative.as_posix(), recursive=False)
    return buffer.getvalue()


def parse_report_path(output: str) -> PurePosixPath:
    prefix = "Report: "
    candidates = [
        PurePosixPath(line[len(prefix) :].strip())
        for line in output.splitlines()
        if line.startswith(prefix)
    ]
    if not candidates:
        raise DaytonaError("remote rehearsal did not print a report path")
    report = candidates[-1]
    expected_parent = REMOTE_REPOSITORY / ".rehearsals"
    if report.name != "report.md" or report.parent.parent != expected_parent:
        raise DaytonaError(f"remote rehearsal returned an unexpected report path: {report}")
    return report


class DaytonaAdapter:
    def __init__(
        self,
        *,
        scenario: Scenario,
        scenario_path: Path,
        workdir: Path,
        output_root: Path,
        sandbox: str,
        region: str,
        cpu: int,
        memory: int,
        disk: int,
        auto_stop: int,
        dockerfile: Path,
        sync: bool,
        cleanup: str | None,
        event_callback: DaytonaEventCallback | None = None,
    ) -> None:
        self.scenario = scenario
        self.scenario_path = scenario_path.resolve()
        self.workdir = workdir.resolve()
        self.output_root = output_root.resolve()
        self.sandbox = sandbox
        self.region = region
        self.cpu = cpu
        self.memory = memory
        self.disk = disk
        self.auto_stop = auto_stop
        self.dockerfile = dockerfile
        self.sync = sync
        self.cleanup = cleanup
        self.event_callback = event_callback
        try:
            self.relative_scenario = self.scenario_path.relative_to(self.workdir)
        except ValueError as error:
            raise DaytonaError("scenario must be inside --workdir") from error

    def run(self) -> Path:
        created = False
        remote_report: PurePosixPath | None = None
        local_report: Path | None = None
        remote_result: subprocess.CompletedProcess[str] | None = None

        self._emit("adapter_started", sandbox=self.sandbox)
        try:
            sandbox_info = self._find_sandbox()
            if sandbox_info is None:
                self._create_sandbox()
                created = True
                sandbox_info = self._sandbox_info()
            else:
                self._ensure_started(sandbox_info)
                sandbox_info = self._sandbox_info()

            self._emit(
                "sandbox_ready",
                sandbox=self.sandbox,
                sandbox_id=sandbox_info.get("id"),
                created=created,
                region=sandbox_info.get("target"),
            )

            architecture = self._wait_for_architecture()
            if architecture not in {"x86_64", "amd64"}:
                raise DaytonaError(
                    f"expected Daytona linux/amd64 sandbox, got {architecture!r}"
                )

            if self.sync:
                self._sync_workspace()
            self._emit("source_ready", sandbox=self.sandbox, architecture=architecture)

            remote_scenario = REMOTE_REPOSITORY / self.relative_scenario.as_posix()
            remote_command = (
                f"cd {shlex.quote(str(REMOTE_REPOSITORY))} && "
                f"./scripts/daytona-rehearse.sh run {shlex.quote(str(remote_scenario))}"
            )
            remote_result = self._remote(
                ["bash", "-lc", remote_command],
                stage="rehearsal",
                check=False,
            )
            combined_output = remote_result.stdout + "\n" + remote_result.stderr
            remote_report = parse_report_path(combined_output)
            self._emit(
                "evidence_started",
                sandbox=self.sandbox,
                remote_report=str(remote_report),
            )
            local_report = self._download_report(remote_report, sandbox_info, created)
            self._emit(
                "evidence_ready",
                sandbox=self.sandbox,
                local_report=str(local_report),
                remote_report=str(remote_report),
            )

            if remote_result.returncode != 0:
                raise DaytonaRehearsalFailed(
                    f"remote rehearsal failed with exit code {remote_result.returncode}; "
                    f"evidence downloaded to {local_report.parent}",
                    local_report=local_report,
                    remote_report=remote_report,
                    returncode=remote_result.returncode,
                )
        finally:
            if self.cleanup == "stop":
                self._cli(["stop", self.sandbox], stage="stop", check=False)
            elif self.cleanup == "delete":
                self._cli(["delete", self.sandbox], stage="delete", check=False)

        if local_report is None or remote_report is None or remote_result is None:
            raise DaytonaError("Daytona rehearsal ended without a downloaded report")
        print(f"\nDAYTONA PASS: {self.scenario.name}", flush=True)
        print(f"Remote report: {remote_report}", flush=True)
        print(f"Local report: {local_report}", flush=True)
        self._emit(
            "adapter_completed",
            sandbox=self.sandbox,
            local_report=str(local_report),
        )
        return local_report

    def _emit(self, event: str, **payload: Any) -> None:
        if self.event_callback is not None:
            self.event_callback(event, payload)

    def _wait_for_architecture(self, timeout_seconds: float = 90) -> str:
        """Wait through Daytona's brief post-create readiness window."""

        deadline = time.monotonic() + timeout_seconds
        while True:
            result = self._remote(
                ["uname", "-m"],
                stage="architecture",
                check=False,
            )
            if result.returncode == 0:
                return result.stdout.strip()
            details = f"{result.stdout}\n{result.stderr}".lower()
            if "being created" not in details or time.monotonic() >= deadline:
                raise DaytonaError(
                    f"Daytona architecture check failed with exit code "
                    f"{result.returncode}"
                )
            print(f"Waiting for sandbox {self.sandbox} to become executable…", flush=True)
            time.sleep(2)

    def _observe_rehearsal_line(self, line: str) -> None:
        stripped = line.strip()
        if stripped.startswith("== ") and stripped.endswith(" =="):
            self._emit(
                "rehearsal_stage",
                sandbox=self.sandbox,
                stage=stripped[3:-3].strip(),
            )
        elif stripped.startswith("Report: "):
            self._emit(
                "report_announced",
                sandbox=self.sandbox,
                remote_report=stripped.removeprefix("Report: ").strip(),
            )

    def _find_sandbox(self) -> dict[str, Any] | None:
        result = self._cli(["list", "--format", "json"], stage="list")
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise DaytonaError(f"cannot parse Daytona sandbox list: {error}") from error
        for item in payload.get("items", []):
            if item.get("name") == self.sandbox:
                return item
        return None

    def _sandbox_info(self) -> dict[str, Any]:
        result = self._cli(
            ["info", self.sandbox, "--format", "json"],
            stage="info",
        )
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise DaytonaError(f"cannot parse Daytona sandbox info: {error}") from error

    def _create_sandbox(self) -> None:
        dockerfile = self.dockerfile
        if not dockerfile.is_absolute():
            dockerfile = self.workdir / dockerfile
        if not dockerfile.is_file():
            raise DaytonaError(f"Daytona Dockerfile not found: {dockerfile}")
        self._cli(
            [
                "create",
                "--name",
                self.sandbox,
                "--target",
                self.region,
                "--cpu",
                str(self.cpu),
                "--memory",
                str(self.memory),
                "--disk",
                str(self.disk),
                "--auto-stop",
                str(self.auto_stop),
                "--dockerfile",
                str(dockerfile),
                "--context",
                str(self.workdir),
            ],
            stage="create",
        )

    def _ensure_started(self, info: dict[str, Any]) -> None:
        state = info.get("state")
        if state == "started":
            print(f"Reusing started sandbox {self.sandbox}", flush=True)
            return
        if state == "build_failed":
            raise DaytonaError(
                f"sandbox {self.sandbox} is build_failed: {info.get('errorReason')}"
            )
        self._cli(["start", self.sandbox], stage="start")

    def _sync_workspace(self) -> None:
        bundle = create_workspace_bundle(self.workdir)
        encoded = base64.b64encode(bundle).decode("ascii")
        print(
            f"[sync] uploading {len(bundle)} bytes of source to {self.sandbox}",
            flush=True,
        )
        self._remote(
            ["sh", "-lc", f": > {shlex.quote(str(SYNC_ARCHIVE))}"],
            stage="sync-init",
        )
        for offset in range(0, len(encoded), SYNC_CHUNK_SIZE):
            chunk = encoded[offset : offset + SYNC_CHUNK_SIZE]
            self._remote(
                [
                    "sh",
                    "-lc",
                    f"printf %s {chunk} >> {shlex.quote(str(SYNC_ARCHIVE))}",
                ],
                stage="sync-chunk",
            )
        extract_command = (
            f"base64 -d {shlex.quote(str(SYNC_ARCHIVE))} | "
            f"tar -xzf - -C {shlex.quote(str(REMOTE_REPOSITORY))}; "
            f"rm -f {shlex.quote(str(SYNC_ARCHIVE))}; "
            f"chmod +x {shlex.quote(str(REMOTE_REPOSITORY / 'scripts/daytona-rehearse.sh'))}"
        )
        self._remote(
            ["sh", "-lc", extract_command],
            stage="sync-extract",
        )

    def _download_report(
        self,
        report: PurePosixPath,
        sandbox_info: dict[str, Any],
        created: bool,
    ) -> Path:
        run_directory = report.parent
        bundle_command = (
            "printf '__KUBEREHEARSE_BUNDLE_BEGIN__\\n'; "
            f"tar -czf - -C {shlex.quote(str(run_directory.parent))} "
            f"{shlex.quote(run_directory.name)} | base64; "
            "printf '\\n__KUBEREHEARSE_BUNDLE_END__\\n'"
        )
        result = self._remote(
            ["sh", "-lc", bundle_command],
            stage="download-report",
        )
        begin = "__KUBEREHEARSE_BUNDLE_BEGIN__"
        end = "__KUBEREHEARSE_BUNDLE_END__"
        if begin not in result.stdout or end not in result.stdout:
            raise DaytonaError("Daytona report bundle markers were not returned")
        payload = result.stdout.split(begin, 1)[1].split(end, 1)[0]
        try:
            archive_bytes = base64.b64decode("".join(payload.split()))
        except ValueError as error:
            raise DaytonaError(f"cannot decode Daytona report bundle: {error}") from error

        self.output_root.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
            members = archive.getmembers()
            for member in members:
                destination = (self.output_root / member.name).resolve()
                if not destination.is_relative_to(self.output_root):
                    raise DaytonaError("unsafe path in Daytona report bundle")
                if member.issym() or member.islnk():
                    raise DaytonaError("links are not allowed in Daytona report bundle")
            archive.extractall(self.output_root, members=members)

        local_directory = self.output_root / run_directory.name
        metadata = {
            "sandbox": self.sandbox,
            "sandboxId": sandbox_info.get("id"),
            "sandboxCreated": created,
            "region": sandbox_info.get("target"),
            "remoteReport": str(report),
            "retrievedAt": datetime.now(UTC).isoformat(),
        }
        (local_directory / "daytona.json").write_text(
            json.dumps(metadata, indent=2) + "\n",
            encoding="utf-8",
        )
        local_report = local_directory / "report.md"
        if not local_report.is_file():
            raise DaytonaError("downloaded Daytona bundle does not contain report.md")
        return local_report

    def _remote(
        self,
        command: list[str],
        *,
        stage: str,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        return self._cli(
            ["exec", self.sandbox, "--", *command],
            stage=stage,
            check=check,
        )

    def _cli(
        self,
        arguments: list[str],
        *,
        stage: str,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        command = ["daytona", *arguments]
        command_cwd = self.workdir
        if stage == "create":
            # Daytona CLI v0.207 writes a fixed `context.tar` in its process cwd.
            # Give concurrent sandbox builds isolated working directories so the
            # CLI processes cannot delete one another's build context.
            command_cwd = self.output_root / ".daytona-cli"
            command_cwd.mkdir(parents=True, exist_ok=True)
        if stage == "sync-chunk":
            print("[daytona:sync-chunk] uploading source chunk", flush=True)
        else:
            print(f"[daytona:{stage}] $ {shlex.join(command)}", flush=True)
        if stage == "rehearsal":
            process = subprocess.Popen(
                command,
                cwd=command_cwd,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=1,
            )
            output: list[str] = []
            assert process.stdout is not None
            for line in process.stdout:
                output.append(line)
                print(f"[{self.sandbox}] {line}", end="", flush=True)
                self._observe_rehearsal_line(line)
            returncode = process.wait()
            completed = subprocess.CompletedProcess(
                command,
                returncode,
                stdout="".join(output),
                stderr="",
            )
        else:
            completed = subprocess.run(
                command,
                cwd=command_cwd,
                text=True,
                capture_output=True,
                check=False,
            )
        quiet_output_stages = {
            "list",
            "info",
            "sync-init",
            "sync-chunk",
            "sync-extract",
            "download-report",
        }
        if (
            completed.stdout.strip()
            and stage not in quiet_output_stages
            and stage != "rehearsal"
        ):
            print(completed.stdout.rstrip(), flush=True)
        if completed.stderr.strip():
            print(completed.stderr.rstrip(), flush=True)
        if check and completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip().splitlines()
            suffix = f": {detail[-1]}" if detail else ""
            raise DaytonaError(
                f"Daytona {stage} failed with exit code {completed.returncode}{suffix}"
            )
        return completed
