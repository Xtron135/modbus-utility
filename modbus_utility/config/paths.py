"""Locations of user data (settings, profiles, logs).

User data lives OUTSIDE the source tree so application updates (git pull,
new zip) never overwrite it:

* Windows:  %APPDATA%\\ModbusUtility
* macOS:    ~/Library/Application Support/ModbusUtility
* Linux/Pi: $XDG_DATA_HOME/modbus-utility (default ~/.local/share/modbus-utility)

Set MODBUS_UTILITY_HOME to override (portable installs, USB sticks, tests).
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

HOME_ENV = "MODBUS_UTILITY_HOME"


def default_data_dir(env: dict[str, str] | None = None, platform: str | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    platform = sys.platform if platform is None else platform
    if env.get(HOME_ENV):
        return Path(env[HOME_ENV]).expanduser()
    if platform.startswith("win"):
        base = env.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "ModbusUtility"
    if platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "ModbusUtility"
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "modbus-utility"


@dataclass(frozen=True)
class DataPaths:
    root: Path

    @property
    def settings_file(self) -> Path:
        return self.root / "settings.json"

    @property
    def profiles_dir(self) -> Path:
        return self.root / "DeviceProfile"

    @property
    def connections_dir(self) -> Path:
        return self.root / "connections"

    @property
    def scans_dir(self) -> Path:
        return self.root / "scans"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    def ensure(self) -> "DataPaths":
        """Create the directories (idempotent)."""
        for d in (self.root, self.profiles_dir, self.connections_dir, self.scans_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)
        return self

    @classmethod
    def default(cls) -> "DataPaths":
        return cls(default_data_dir())
