"""Operating-system, architecture and Python runtime detection (stdlib only)."""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path

#: Minimum Python version the application runs on.
MIN_PYTHON: tuple[int, int] = (3, 11)
#: Python minor versions the locked dependency set has been tested on.
TESTED_PYTHON: tuple[tuple[int, int], ...] = ((3, 11), (3, 12), (3, 13), (3, 14))


@dataclass(frozen=True)
class PlatformInfo:
    """Snapshot of the host platform."""

    system: str  # "Windows", "Linux", "Darwin", ...
    release: str
    machine: str  # "AMD64", "x86_64", "aarch64", "armv7l", ...
    distro_id: str = ""  # from /etc/os-release, e.g. "debian", "raspbian", "ubuntu"
    distro_name: str = ""
    is_raspberry_pi: bool = False
    pi_model: str = ""
    is_headless: bool = False
    python_version: tuple[int, int, int] = (0, 0, 0)
    python_executable: str = ""
    python_implementation: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def is_windows(self) -> bool:
        return self.system == "Windows"

    @property
    def is_linux(self) -> bool:
        return self.system == "Linux"

    @property
    def python_version_str(self) -> str:
        return ".".join(str(p) for p in self.python_version)

    def describe(self) -> str:
        """One-line human readable description."""
        if self.is_raspberry_pi:
            os_part = f"Raspberry Pi ({self.pi_model or 'unknown model'}), {self.distro_name or 'Linux'}"
        elif self.is_linux:
            os_part = self.distro_name or f"Linux {self.release}"
        else:
            os_part = f"{self.system} {self.release}"
        return f"{os_part} [{self.machine}]"


def parse_os_release(text: str) -> dict[str, str]:
    """Parse the KEY=value format of /etc/os-release."""
    data: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def detect_raspberry_pi(model_text: str | None = None) -> tuple[bool, str]:
    """Return (is_pi, model) using the device-tree model string."""
    if model_text is None:
        model_text = _read_text(Path("/proc/device-tree/model"))
    model = model_text.replace("\x00", "").strip()
    return ("raspberry pi" in model.lower(), model)


def detect_headless(system: str, env: dict[str, str] | None = None) -> bool:
    """Best-effort guess whether there is no graphical session (informational only)."""
    env = dict(os.environ) if env is None else env
    if system == "Windows":
        return False
    if system == "Darwin":
        return bool(env.get("SSH_CONNECTION"))
    return not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def detect_platform() -> PlatformInfo:
    """Collect information about the running platform."""
    system = platform.system()
    distro: dict[str, str] = {}
    is_pi, pi_model = False, ""
    if system == "Linux":
        distro = parse_os_release(_read_text(Path("/etc/os-release")))
        is_pi, pi_model = detect_raspberry_pi()
    return PlatformInfo(
        system=system,
        release=platform.release(),
        machine=platform.machine(),
        distro_id=distro.get("ID", ""),
        distro_name=distro.get("PRETTY_NAME", ""),
        is_raspberry_pi=is_pi,
        pi_model=pi_model,
        is_headless=detect_headless(system),
        python_version=tuple(sys.version_info[:3]),  # type: ignore[arg-type]
        python_executable=sys.executable,
        python_implementation=platform.python_implementation(),
        extra={"distro_like": distro.get("ID_LIKE", "")},
    )


def python_install_guidance(info: PlatformInfo) -> list[str]:
    """OS-specific instructions for installing a compatible Python runtime."""
    want = f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]}"
    if info.is_windows:
        return [
            f"Install Python {want} or newer (3.12 / 3.13 recommended):",
            "  winget install --id Python.Python.3.12 -e",
            "  or download from https://www.python.org/downloads/windows/",
            "  (tick 'Add python.exe to PATH' and keep the 'py launcher' option enabled)",
        ]
    ids = f"{info.distro_id} {info.extra.get('distro_like', '')}".lower()
    if info.is_linux and any(d in ids for d in ("debian", "ubuntu", "raspbian")):
        return [
            f"Install Python {want}+ with venv support:",
            "  sudo apt update && sudo apt install python3 python3-venv python3-pip",
            "  (Raspberry Pi OS Bookworm ships 3.11, Trixie ships 3.13 - both supported)",
        ]
    if info.is_linux and any(d in ids for d in ("fedora", "rhel", "centos")):
        return [f"Install Python {want}+:", "  sudo dnf install python3 python3-pip"]
    if info.is_linux and "arch" in ids:
        return [f"Install Python {want}+:", "  sudo pacman -S python python-pip"]
    if info.system == "Darwin":
        return [f"Install Python {want}+:", "  brew install python@3.12"]
    return [f"Install Python {want} or newer from your OS package manager or https://www.python.org/"]


def venv_support_guidance(info: PlatformInfo) -> list[str]:
    """Instructions when the 'venv'/'ensurepip' modules are missing (common on Debian)."""
    v = f"{info.python_version[0]}.{info.python_version[1]}"
    ids = f"{info.distro_id} {info.extra.get('distro_like', '')}".lower()
    if info.is_linux and any(d in ids for d in ("debian", "ubuntu", "raspbian")):
        return [
            "Python's virtual-environment support is not installed. Run:",
            f"  sudo apt install python3-venv python{v}-venv",
        ]
    return ["Python's 'venv'/'ensurepip' modules are missing. Reinstall Python with pip/venv support."]
