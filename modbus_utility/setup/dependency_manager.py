"""Locked-dependency handling: parse the lock, inspect a venv, install (stdlib only).

Design rules (see docs/DEPENDENCY_MANAGEMENT.md):
* The lock file (requirements-lock.txt) is the single source of truth.
* Installed versions are compared *exactly* against the lock - importability alone
  is never accepted as proof that the environment is valid.
* Installation is hash-checked (--require-hashes) and never upgrades anything
  that is not in the lock (--no-deps). Nothing is installed unless the caller
  asks for it (the bootstrap asks the user first).
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import venv
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable

_REQ_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([A-Za-z0-9.+!_-]+)")

#: Script executed by the *venv* interpreter to report its installed distributions.
_INSPECT_SCRIPT = (
    "import json, sys, importlib.metadata as m\n"
    "d = {}\n"
    "for dist in m.distributions():\n"
    "    name = dist.metadata['Name']\n"
    "    if name: d[name] = dist.version\n"
    "print(json.dumps({'python': list(sys.version_info[:3]), 'packages': d}))\n"
)


def normalize_name(name: str) -> str:
    """PEP 503 normalisation: 'Typing_Extensions' -> 'typing-extensions'."""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_requirements(text: str) -> dict[str, str]:
    """Parse ``name==version`` pins from requirements/lock text.

    Hash continuation lines, comments and options are ignored. Any requirement
    that is not an exact ``==`` pin raises ``ValueError`` - unbounded or ranged
    specifiers are forbidden by the project's version policy.
    """
    pins: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("--") or line.startswith("-"):
            continue
        line = line.rstrip("\\").strip()
        if not line:
            continue
        match = _REQ_LINE.match(line)
        if not match:
            raise ValueError(f"Requirement is not an exact '==' pin: {raw.strip()!r}")
        name = match.group(1)
        if "[" in name:
            name = name.split("[", 1)[0]
        pins[normalize_name(name)] = match.group(2)
    return pins


def load_lock(path: Path) -> dict[str, str]:
    """Read and parse a lock/requirements file."""
    return parse_requirements(path.read_text(encoding="utf-8"))


class PackageState(str, Enum):
    OK = "ok"
    MISSING = "missing"
    WRONG_VERSION = "wrong-version"


@dataclass(frozen=True)
class PackageStatus:
    name: str
    required: str
    installed: str | None
    state: PackageState

    def describe(self) -> str:
        if self.state is PackageState.OK:
            return f"{self.name}=={self.required}"
        if self.state is PackageState.MISSING:
            return f"{self.name}=={self.required} (not installed)"
        return f"{self.name}: installed {self.installed}, locked {self.required}"


def compare_packages(locked: dict[str, str], installed: dict[str, str]) -> list[PackageStatus]:
    """Compare locked pins against installed distributions (names normalised)."""
    inst = {normalize_name(k): v for k, v in installed.items()}
    result: list[PackageStatus] = []
    for name, required in sorted(locked.items()):
        have = inst.get(name)
        if have is None:
            state = PackageState.MISSING
        elif have != required:
            state = PackageState.WRONG_VERSION
        else:
            state = PackageState.OK
        result.append(PackageStatus(name, required, have, state))
    return result


def venv_python(venv_dir: Path) -> Path:
    """Path of the interpreter inside a virtual environment."""
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


@dataclass(frozen=True)
class VenvInspection:
    exists: bool
    usable: bool
    python_version: tuple[int, int, int] | None
    packages: dict[str, str]
    error: str = ""


def inspect_venv(venv_dir: Path, timeout: float = 60.0) -> VenvInspection:
    """Ask the venv interpreter which Python version and packages it has."""
    py = venv_python(venv_dir)
    if not venv_dir.exists():
        return VenvInspection(False, False, None, {})
    if not py.exists():
        return VenvInspection(True, False, None, {}, f"interpreter not found at {py}")
    try:
        proc = subprocess.run(
            [str(py), "-I", "-c", _INSPECT_SCRIPT],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return VenvInspection(True, False, None, {}, f"cannot run venv interpreter: {exc}")
    if proc.returncode != 0:
        return VenvInspection(True, False, None, {}, (proc.stderr or proc.stdout).strip()[-500:])
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        version = tuple(int(x) for x in data["python"][:3])
        return VenvInspection(True, True, version, dict(data["packages"]))  # type: ignore[arg-type]
    except (ValueError, KeyError, IndexError) as exc:
        return VenvInspection(True, False, None, {}, f"unexpected inspector output: {exc}")


def has_venv_support() -> tuple[bool, str]:
    """Check that this interpreter can create venvs with pip (ensurepip present)."""
    try:
        import ensurepip  # noqa: F401
    except ImportError:
        return False, "module 'ensurepip' is not available"
    return True, ""


def create_venv(venv_dir: Path, clear: bool = False) -> None:
    """Create the project virtual environment with pip, using the current interpreter."""
    builder = venv.EnvBuilder(with_pip=True, clear=clear, symlinks=(os.name != "nt"))
    builder.create(str(venv_dir))


def internet_available(host: str = "pypi.org", port: int = 443, timeout: float = 3.0) -> bool | None:
    """Return True/False for direct reachability of PyPI, or None if a proxy is configured.

    With a proxy set, a direct socket test is meaningless, so we do not guess.
    """
    for var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "PIP_PROXY"):
        if os.environ.get(var):
            return None
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def find_wheelhouse(project_dir: Path) -> Path | None:
    """Return the local wheelhouse directory if it contains wheel/sdist files."""
    wh = project_dir / "wheelhouse"
    if wh.is_dir() and any(p.suffix in (".whl", ".gz", ".zip") for p in wh.iterdir()):
        return wh
    return None


def build_install_command(python: Path, lock_file: Path, wheelhouse: Path | None) -> list[str]:
    """pip command that installs exactly the locked, hash-verified set (no upgrades)."""
    cmd = [
        str(python), "-m", "pip", "install",
        "--disable-pip-version-check",
        "--no-input",
        "--require-hashes",
        "--no-deps",
        "--only-binary=:all:",
        "-r", str(lock_file),
    ]
    if wheelhouse is not None:
        cmd += ["--no-index", "--find-links", str(wheelhouse)]
    return cmd


def run_streaming(cmd: Iterable[str], on_line: Callable[[str], None] | None = None) -> int:
    """Run a command, forwarding each output line (for live install progress)."""
    printer = on_line or (lambda s: (sys.stdout.write(s + "\n"), sys.stdout.flush()))
    try:
        proc = subprocess.Popen(
            list(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
        )
    except OSError as exc:
        printer(f"Failed to start: {exc}")
        return 127
    assert proc.stdout is not None
    for line in proc.stdout:
        printer(line.rstrip())
    return proc.wait()


def pip_check(python: Path) -> tuple[bool, str]:
    """Run 'pip check' to verify the declared requirements of installed packages are met."""
    try:
        proc = subprocess.run(
            [str(python), "-m", "pip", "check", "--disable-pip-version-check"],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()
