"""Environment checks run before the application starts (stdlib only)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from . import dependency_manager as dm
from .platform_detector import (
    MIN_PYTHON,
    TESTED_PYTHON,
    PlatformInfo,
    python_install_guidance,
    venv_support_guidance,
)


class Status(str, Enum):
    OK = "OK"
    WARN = "WARN"
    FAIL = "FAIL"
    INFO = "INFO"


@dataclass
class CheckResult:
    name: str
    status: Status
    detail: str
    fix: list[str] = field(default_factory=list)


@dataclass
class EnvironmentReport:
    platform: PlatformInfo
    checks: list[CheckResult]
    packages: list[dm.PackageStatus]
    venv: dm.VenvInspection

    @property
    def ready(self) -> bool:
        """True when the app can be launched from the project venv as-is."""
        return not any(c.status is Status.FAIL for c in self.checks)

    @property
    def can_auto_repair(self) -> bool:
        """True when every failure is something the setup manager can fix itself."""
        fixable = {"Virtual environment", "Locked packages"}
        return all(c.name in fixable for c in self.checks if c.status is Status.FAIL)

    @property
    def needs_new_venv(self) -> bool:
        return (not self.venv.exists) or (not self.venv.usable) or (
            self.venv.python_version is not None
            and tuple(self.venv.python_version[:2]) < MIN_PYTHON
        )


@dataclass(frozen=True)
class ProjectPaths:
    root: Path

    @property
    def venv_dir(self) -> Path:
        return self.root / ".venv"

    @property
    def lock_file(self) -> Path:
        return self.root / "requirements-lock.txt"

    @property
    def requirements_file(self) -> Path:
        return self.root / "requirements.txt"


def check_python(version: tuple[int, ...], label: str = "Python runtime") -> CheckResult:
    """Classify an interpreter version against the documented policy."""
    vstr = ".".join(str(p) for p in version[:3])
    minor = tuple(version[:2])
    if minor < MIN_PYTHON:
        return CheckResult(label, Status.FAIL, f"{vstr} is too old (need >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]})")
    if minor in TESTED_PYTHON:
        return CheckResult(label, Status.OK, f"{vstr} (tested)")
    if minor > max(TESTED_PYTHON):
        return CheckResult(
            label, Status.WARN,
            f"{vstr} is newer than the tested range "
            f"({'/'.join(f'{a}.{b}' for a, b in TESTED_PYTHON)}); it should work but is untested",
        )
    return CheckResult(label, Status.OK, vstr)


def check_serial_access(info: PlatformInfo) -> CheckResult | None:
    """On Linux, serial ports usually require membership of 'dialout' (or 'uucp' on Arch)."""
    if not info.is_linux or not hasattr(os, "getgroups"):
        return None
    try:
        import grp  # POSIX only

        names = {grp.getgrgid(g).gr_name for g in os.getgroups()}
    except (ImportError, KeyError, OSError):
        return None
    if os.geteuid() == 0 or names & {"dialout", "uucp", "tty"}:
        return CheckResult("Serial port access", Status.OK, "user can open serial ports")
    group = "uucp" if "arch" in info.distro_id else "dialout"
    return CheckResult(
        "Serial port access", Status.WARN,
        f"current user is not in the '{group}' group; RS232/RS485 ports may be inaccessible",
        [f"sudo usermod -aG {group} $USER   (then log out and back in)"],
    )


def build_report(paths: ProjectPaths, info: PlatformInfo) -> EnvironmentReport:
    """Run every check and return the combined report. Never modifies anything."""
    checks: list[CheckResult] = [CheckResult("Platform", Status.INFO, info.describe())]

    py = check_python(info.python_version, "Python runtime")
    if py.status is Status.FAIL:
        py.fix = python_install_guidance(info)
    checks.append(py)

    # Lock file
    try:
        locked = dm.load_lock(paths.lock_file)
        checks.append(CheckResult("Dependency lock", Status.OK, f"{paths.lock_file.name}: {len(locked)} packages"))
    except (OSError, ValueError) as exc:
        locked = {}
        checks.append(CheckResult("Dependency lock", Status.FAIL, f"cannot read {paths.lock_file.name}: {exc}",
                                  ["Restore requirements-lock.txt from the project repository (git checkout)."]))

    inspection = dm.inspect_venv(paths.venv_dir)
    packages: list[dm.PackageStatus] = []

    if not inspection.exists:
        ok, why = dm.has_venv_support()
        detail = f"{paths.venv_dir.name} does not exist yet"
        checks.append(CheckResult("Virtual environment", Status.FAIL, detail, ["Run automatic setup to create it."]))
        if not ok:
            checks.append(CheckResult("venv support", Status.FAIL, why, venv_support_guidance(info)))
    elif not inspection.usable:
        checks.append(CheckResult("Virtual environment", Status.FAIL, f"broken: {inspection.error}",
                                  ["Run setup with --repair to rebuild .venv."]))
    else:
        assert inspection.python_version is not None
        vpy = check_python(inspection.python_version, "Venv Python")
        if vpy.status is Status.FAIL:
            vpy.name = "Virtual environment"
            vpy.fix = ["Rebuild .venv with a supported Python (setup --repair)."]
        checks.append(vpy)
        if vpy.status is not Status.FAIL:
            checks.append(CheckResult("Virtual environment", Status.OK, str(paths.venv_dir)))

    if inspection.usable and locked:
        packages = dm.compare_packages(locked, inspection.packages)
        bad = [p for p in packages if p.state is not dm.PackageState.OK]
        if bad:
            checks.append(CheckResult(
                "Locked packages", Status.FAIL,
                f"{len(bad)} of {len(packages)} not matching the lock: " + "; ".join(p.describe() for p in bad),
                ["Run automatic setup to install the locked versions."],
            ))
        else:
            checks.append(CheckResult("Locked packages", Status.OK, f"all {len(packages)} match the lock"))
    elif locked:
        packages = dm.compare_packages(locked, {})

    serial = check_serial_access(info)
    if serial:
        checks.append(serial)

    return EnvironmentReport(info, checks, packages, inspection)
