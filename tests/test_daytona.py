import io
from pathlib import Path, PurePosixPath
import tarfile
from tempfile import TemporaryDirectory
import unittest

from kuberehearse.daytona import (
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


if __name__ == "__main__":
    unittest.main()
