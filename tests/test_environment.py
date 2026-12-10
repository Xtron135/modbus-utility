"""Tests for the first-run setup framework (stdlib only - runs without the venv)."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modbus_utility.setup import bootstrap  # noqa: E402
from modbus_utility.setup import dependency_manager as dm  # noqa: E402
from modbus_utility.setup.environment_checker import (  # noqa: E402
    ProjectPaths,
    Status,
    build_report,
    check_python,
)
from modbus_utility.setup.platform_detector import (  # noqa: E402
    MIN_PYTHON,
    PlatformInfo,
    detect_platform,
    detect_raspberry_pi,
    parse_os_release,
    python_install_guidance,
)


class ParseRequirementsTests(unittest.TestCase):
    def test_parses_hash_locked_lines(self) -> None:
        text = (
            "# comment\n"
            "Typing_Extensions==4.15.0 \\\n"
            "    --hash=sha256:abc \\\n"
            "    --hash=sha256:def\n"
            "    # via textual\n"
            "pyserial==3.5\n"
        )
        self.assertEqual(dm.parse_requirements(text), {"typing-extensions": "4.15.0", "pyserial": "3.5"})

    def test_rejects_unbounded_or_ranged_specifiers(self) -> None:
        for bad in ("textual>=8.0", "rich", "pymodbus~=3.16", "pyserial<4"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dm.parse_requirements(bad + "\n")

    def test_normalize_name(self) -> None:
        self.assertEqual(dm.normalize_name("Markdown_It.Py"), "markdown-it-py")


class LockFileTests(unittest.TestCase):
    """The real lock file must stay consistent with requirements.txt and the policy."""

    def setUp(self) -> None:
        self.lock_text = (ROOT / "requirements-lock.txt").read_text(encoding="utf-8")
        self.lock = dm.parse_requirements(self.lock_text)
        self.direct = dm.load_lock(ROOT / "requirements.txt")

    def test_direct_pins_match_lock(self) -> None:
        for name, version in self.direct.items():
            with self.subTest(package=name):
                self.assertEqual(self.lock.get(name), version)

    def test_expected_direct_dependencies(self) -> None:
        self.assertEqual(set(self.direct), {"textual", "rich", "pymodbus", "pyserial"})

    def test_every_lock_entry_has_hashes(self) -> None:
        blocks = [b for b in self.lock_text.split("\n") if "==" in b and not b.lstrip().startswith("#")]
        self.assertEqual(len(blocks), len(self.lock))
        self.assertGreaterEqual(self.lock_text.count("--hash=sha256:"), len(self.lock))
        for line in blocks:
            self.assertTrue(line.rstrip().endswith("\\"), f"no hashes for {line!r}")


class ComparePackagesTests(unittest.TestCase):
    def test_states(self) -> None:
        locked = {"textual": "8.2.8", "rich": "14.3.4", "pyserial": "3.5"}
        installed = {"Textual": "8.2.8", "rich": "15.0.0"}
        result = {p.name: p.state for p in dm.compare_packages(locked, installed)}
        self.assertEqual(result["textual"], dm.PackageState.OK)
        self.assertEqual(result["rich"], dm.PackageState.WRONG_VERSION)
        self.assertEqual(result["pyserial"], dm.PackageState.MISSING)


class PythonVersionTests(unittest.TestCase):
    def test_classification(self) -> None:
        self.assertIs(check_python((3, 10, 12)).status, Status.FAIL)
        self.assertIs(check_python((3, 11, 2)).status, Status.OK)
        self.assertIs(check_python((3, 13, 5)).status, Status.OK)
        self.assertIs(check_python((3, 15, 0)).status, Status.WARN)

    def test_running_interpreter_is_supported(self) -> None:
        self.assertGreaterEqual(sys.version_info[:2], MIN_PYTHON)


class PlatformTests(unittest.TestCase):
    def test_os_release(self) -> None:
        data = parse_os_release('ID=raspbian\nID_LIKE=debian\nPRETTY_NAME="Raspbian GNU/Linux 12 (bookworm)"\n')
        self.assertEqual(data["ID"], "raspbian")
        self.assertEqual(data["PRETTY_NAME"], "Raspbian GNU/Linux 12 (bookworm)")

    def test_raspberry_pi_model(self) -> None:
        self.assertEqual(detect_raspberry_pi("Raspberry Pi 4 Model B Rev 1.4\x00"), (True, "Raspberry Pi 4 Model B Rev 1.4"))
        self.assertEqual(detect_raspberry_pi(""), (False, ""))

    def test_guidance_per_os(self) -> None:
        win = PlatformInfo(system="Windows", release="11", machine="AMD64")
        deb = PlatformInfo(system="Linux", release="6", machine="aarch64", distro_id="debian")
        self.assertIn("winget", " ".join(python_install_guidance(win)))
        self.assertIn("apt install", " ".join(python_install_guidance(deb)))

    def test_detect_platform_runs(self) -> None:
        info = detect_platform()
        self.assertTrue(info.system)
        self.assertEqual(info.python_version[:2], tuple(sys.version_info[:2]))


class InstallCommandTests(unittest.TestCase):
    def test_install_is_locked_and_never_upgrades(self) -> None:
        cmd = dm.build_install_command(Path("py"), Path("requirements-lock.txt"), None)
        for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:"):
            self.assertIn(flag, cmd)
        self.assertNotIn("--upgrade", cmd)
        self.assertNotIn("-U", cmd)
        self.assertNotIn("--no-index", cmd)

    def test_wheelhouse_is_offline(self) -> None:
        cmd = dm.build_install_command(Path("py"), Path("lock"), Path("wheelhouse"))
        self.assertIn("--no-index", cmd)
        self.assertEqual(cmd[cmd.index("--find-links") + 1], "wheelhouse")

    def test_find_wheelhouse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(dm.find_wheelhouse(root))
            (root / "wheelhouse").mkdir()
            self.assertIsNone(dm.find_wheelhouse(root))
            (root / "wheelhouse" / "x-1.0-py3-none-any.whl").write_bytes(b"")
            self.assertEqual(dm.find_wheelhouse(root), root / "wheelhouse")


class ReportTests(unittest.TestCase):
    def test_missing_venv_is_auto_repairable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements-lock.txt").write_text("pyserial==3.5 \\\n    --hash=sha256:x\n")
            report = build_report(ProjectPaths(root), detect_platform())
            self.assertFalse(report.ready)
            self.assertTrue(report.needs_new_venv)
            names = {c.name: c.status for c in report.checks}
            self.assertIs(names["Virtual environment"], Status.FAIL)
            if dm.has_venv_support()[0]:
                self.assertTrue(report.can_auto_repair)

    def test_missing_lock_is_not_auto_repairable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = build_report(ProjectPaths(Path(tmp)), detect_platform())
            self.assertFalse(report.ready)
            self.assertFalse(report.can_auto_repair)

    def test_broken_venv_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".venv").mkdir()
            (root / "requirements-lock.txt").write_text("pyserial==3.5\n")
            report = build_report(ProjectPaths(root), detect_platform())
            self.assertFalse(report.venv.usable)
            self.assertTrue(report.needs_new_venv)


class BootstrapCliTests(unittest.TestCase):
    def test_check_mode_reports_not_ready_without_venv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements-lock.txt").write_text("pyserial==3.5\n")
            with contextlib.redirect_stdout(io.StringIO()):
                code = bootstrap.run(root, ["--check"])
            self.assertEqual(code, bootstrap.EXIT_NOT_READY)
            self.assertFalse((root / ".venv").exists(), "--check must never modify anything")

    def test_manual_mode_does_not_modify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements-lock.txt").write_text("pyserial==3.5\n")
            with contextlib.redirect_stdout(io.StringIO()):
                code = bootstrap.run(root, ["--manual"])
            self.assertEqual(code, bootstrap.EXIT_OK)
            self.assertFalse((root / ".venv").exists())

    def test_manual_instructions(self) -> None:
        paths = ProjectPaths(Path("/opt/mu"))
        lin = bootstrap.manual_instructions(paths, PlatformInfo(system="Linux", release="", machine=""))
        win = bootstrap.manual_instructions(paths, PlatformInfo(system="Windows", release="", machine=""))
        self.assertTrue(any("--require-hashes" in line for line in lin))
        self.assertTrue(any(r".venv\Scripts\python.exe" in line for line in win))


if __name__ == "__main__":
    unittest.main()
