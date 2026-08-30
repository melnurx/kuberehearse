import io
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kuberehearse.daytona import (
    DaytonaAdapter,
    DaytonaError,
    create_workspace_bundle,
    parse_report_path,
)


class DaytonaTests(unittest.TestCase):
    def test_workspace_bundle_excludes_runtime_directories(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "app").mkdir()
            (root / "app/main.py").write_text("pass\n", encoding="utf-8")
            (root / ".rehearsals").mkdir()
            (root / ".rehearsals/report.json").write_text("{}", encoding="utf-8")
            (root / ".venv").mkdir()
            (root / ".venv/ignored").write_text("ignored", encoding="utf-8")

            bundle = create_workspace_bundle(root)
            with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:gz") as archive:
                names = archive.getnames()

            self.assertIn("app/main.py", names)
            self.assertFalse(any(name.startswith(".rehearsals") for name in names))
            self.assertFalse(any(name.startswith(".venv") for name in names))

    def test_parses_expected_remote_report_path(self) -> None:
        path = parse_report_path(
            "PASS\nReport: /workspace/kuberehearse/.rehearsals/app-upgrade-123/report.md\n"
        )
        self.assertEqual(
            path,
            PurePosixPath(
                "/workspace/kuberehearse/.rehearsals/app-upgrade-123/report.md"
            ),
        )

    def test_rejects_report_path_outside_workspace(self) -> None:
        with self.assertRaisesRegex(DaytonaError, "unexpected report path"):
            parse_report_path("Report: /tmp/report.md\n")

    def test_observes_real_rehearsal_stage_lines(self) -> None:
        events = []
        adapter = object.__new__(DaytonaAdapter)
        adapter.sandbox = "sandbox"
        adapter.event_callback = lambda event, payload: events.append((event, payload))

        adapter._observe_rehearsal_line("== upgrade-checks ==\n")

        self.assertEqual(events[0][0], "rehearsal_stage")
        self.assertEqual(events[0][1]["stage"], "upgrade-checks")

    def test_create_uses_an_isolated_cli_working_directory(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = object.__new__(DaytonaAdapter)
            adapter.workdir = root
            adapter.output_root = root / "universe-output"

            with patch(
                "kuberehearse.daytona.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    ["daytona", "create"], 0, stdout="", stderr=""
                ),
            ) as run:
                adapter._cli(["create"], stage="create")

            self.assertEqual(
                run.call_args.kwargs["cwd"],
                root / "universe-output" / ".daytona-cli",
            )

    def test_waits_for_fresh_sandbox_to_become_executable(self) -> None:
        adapter = object.__new__(DaytonaAdapter)
        adapter.sandbox = "fresh-sandbox"
        creating = subprocess.CompletedProcess(
            ["daytona", "exec"],
            1,
            stdout="",
            stderr="sandbox is being created. Please wait for it to be ready",
        )
        ready = subprocess.CompletedProcess(
            ["daytona", "exec"], 0, stdout="x86_64\n", stderr=""
        )

        with patch.object(adapter, "_remote", side_effect=[creating, ready]), patch(
            "kuberehearse.daytona.time.sleep"
        ):
            architecture = adapter._wait_for_architecture()

        self.assertEqual(architecture, "x86_64")


if __name__ == "__main__":
    unittest.main()
