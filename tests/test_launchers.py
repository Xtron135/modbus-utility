"""Launcher tests. run.sh is executed on POSIX; run.bat is only checked statically here."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(os.name == "nt", "POSIX launcher")
class RunShTests(unittest.TestCase):
    def run_sh(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        full_env = dict(os.environ, **(env or {}))
        full_env.pop("MODBUS_UTILITY_BOOTSTRAPPED", None)
        return subprocess.run(["sh", str(ROOT / "run.sh"), *args], capture_output=True, text=True,
                              env=full_env, timeout=120, stdin=subprocess.DEVNULL)

    def test_is_executable(self) -> None:
        self.assertTrue(os.access(ROOT / "run.sh", os.X_OK))

    def test_rejects_bad_python_override(self) -> None:
        proc = self.run_sh("--check", env={"MODBUS_UTILITY_PYTHON": "/nonexistent/python"})
        self.assertEqual(proc.returncode, 4)
        self.assertIn("not a working Python", proc.stderr)

    def test_check_uses_override_python(self) -> None:
        proc = self.run_sh("--check", env={"MODBUS_UTILITY_PYTHON": sys.executable})
        self.assertIn("environment check", proc.stdout)
        self.assertIn(proc.returncode, (0, 1))

    def test_works_from_other_directory_and_symlink(self) -> None:
        tmp = Path(self._tmpdir())
        link = tmp / "mu"
        link.symlink_to(ROOT / "run.sh")
        proc = subprocess.run([str(link), "--check"], cwd=tmp, capture_output=True, text=True,
                              timeout=120, stdin=subprocess.DEVNULL,
                              env={k: v for k, v in os.environ.items() if k != "MODBUS_UTILITY_BOOTSTRAPPED"})
        self.assertIn("requirements-lock.txt", proc.stdout)

    def test_no_tty_does_not_install(self) -> None:
        """Without a terminal and without --yes, setup must not happen silently."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "mu"
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".venv", ".git", "__pycache__"))
            proc = subprocess.run(["sh", str(copy / "run.sh")], capture_output=True, text=True, timeout=120,
                                  stdin=subprocess.DEVNULL,
                                  env={k: v for k, v in os.environ.items() if k != "MODBUS_UTILITY_BOOTSTRAPPED"})
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("--yes", proc.stdout)
            self.assertFalse((copy / ".venv").exists())

    def _tmpdir(self) -> str:
        import tempfile

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        return d


class RunBatStaticTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = (ROOT / "run.bat").read_bytes()
        self.text = self.raw.decode("ascii")

    def test_crlf_line_endings(self) -> None:
        self.assertNotIn(b"\n", self.raw.replace(b"\r\n", b""), "run.bat must use CRLF only")

    def test_key_steps_present(self) -> None:
        self.assertIn('cd /d "%~dp0"', self.text)
        self.assertIn("py -%%V", self.text)
        self.assertIn('"%~dp0main.py" %*', self.text)
        self.assertIn("exit /b %ERRORLEVEL%", self.text)

    def test_balanced_parentheses(self) -> None:
        depth = 0
        for line in self.text.splitlines():
            if line.lstrip().lower().startswith(("rem", "echo")):
                continue
            stripped = []
            quoted = False
            for ch in line:
                if ch == '"':
                    quoted = not quoted
                elif not quoted:
                    stripped.append(ch)
            depth += "".join(stripped).count("(") - "".join(stripped).count(")")
            self.assertGreaterEqual(depth, 0, line)
        self.assertEqual(depth, 0)


if __name__ == "__main__":
    unittest.main()
