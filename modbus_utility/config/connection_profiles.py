"""Named connection profiles ("Plant A - RS485 line 2") saved as JSON files.

Stored in <user-data>/connections/<slug>.json::

    {
      "format": "modbus-utility/connection-profile",
      "version": 1,
      "name": "Plant A line 2",
      "mode": "modbus_rtu",
      "notes": "",
      "settings": { ...SerialSettings or TcpSettings fields... }
    }

Connection profiles hold transport settings only (no passwords). Device
command profiles (vendor ID-change procedures) live in config/device_profiles.py.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from ..core.modes import CommunicationMode
from .settings import ConnectionSettings, settings_from_dict

FORMAT = "modbus-utility/connection-profile"
VERSION = 1
MAX_NAME = 64
_NAME_OK = re.compile(r"^[\w][\w .()+#@&,-]*$", re.UNICODE)


class ProfileError(Exception):
    pass


@dataclass
class ConnectionProfile:
    name: str
    mode: CommunicationMode
    settings: ConnectionSettings
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "format": FORMAT,
            "version": VERSION,
            "name": self.name,
            "mode": self.mode.key,
            "notes": self.notes,
            "settings": asdict(self.settings),
        }

    def summary(self) -> str:
        return f"{self.mode.title}  {self.settings.summary()}"


def validate_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ProfileError("profile name is empty")
    if len(name) > MAX_NAME:
        raise ProfileError(f"profile name is longer than {MAX_NAME} characters")
    if not _NAME_OK.match(name):
        raise ProfileError("profile name may contain letters, digits, spaces and . - _ ( ) + # @ & ,")
    return name


def slugify(name: str) -> str:
    slug = re.sub(r"[^\w.-]+", "_", name.strip(), flags=re.UNICODE).strip("._")
    return slug.lower() or "profile"


def profile_from_dict(data: object) -> tuple[ConnectionProfile, list[str]]:
    """Validate parsed JSON. Raises ProfileError if unusable; returns warnings otherwise."""
    if not isinstance(data, dict):
        raise ProfileError("not a JSON object")
    if data.get("format") != FORMAT:
        raise ProfileError(f"not a connection profile (format {data.get('format')!r})")
    version = data.get("version")
    if not isinstance(version, int) or version < 1:
        raise ProfileError(f"invalid version {version!r}")
    warnings: list[str] = []
    if version > VERSION:
        warnings.append(f"profile version {version} is newer than supported ({VERSION}); known fields only")
    name = validate_name(str(data.get("name", "")))
    try:
        mode = CommunicationMode.from_key(str(data.get("mode")))
    except KeyError:
        raise ProfileError(f"unknown mode {data.get('mode')!r}") from None
    settings = settings_from_dict(mode, data.get("settings"), warnings)
    notes = data.get("notes", "")
    return ConnectionProfile(name, mode, settings, notes if isinstance(notes, str) else ""), warnings


class ConnectionProfileStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def path_for(self, name: str) -> Path:
        return self.directory / f"{slugify(name)}.json"

    def list(self) -> tuple[list[ConnectionProfile], list[str]]:
        """All readable profiles (sorted by name) and a list of problems with unreadable files."""
        profiles: list[ConnectionProfile] = []
        problems: list[str] = []
        if not self.directory.is_dir():
            return profiles, problems
        for path in sorted(self.directory.glob("*.json")):
            try:
                profile, _ = profile_from_dict(json.loads(path.read_text(encoding="utf-8")))
                profiles.append(profile)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ProfileError) as exc:
                problems.append(f"{path.name}: {exc}")
        profiles.sort(key=lambda p: p.name.lower())
        return profiles, problems

    def exists(self, name: str) -> bool:
        return self.path_for(validate_name(name)).exists()

    def load(self, name: str) -> tuple[ConnectionProfile, list[str]]:
        path = self.path_for(validate_name(name))
        try:
            return profile_from_dict(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            raise ProfileError(f"profile '{name}' not found") from None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProfileError(f"cannot read profile '{name}': {exc}") from exc

    def save(self, profile: ConnectionProfile, overwrite: bool = False) -> Path:
        profile.name = validate_name(profile.name)
        errors = profile.settings.validate()
        if errors:
            raise ProfileError("invalid settings: " + "; ".join(errors))
        path = self.path_for(profile.name)
        if path.exists() and not overwrite:
            raise ProfileError(f"a profile named '{profile.name}' already exists")
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".profile-", suffix=".tmp", dir=str(self.directory))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(profile.to_dict(), fh, indent=2)
                fh.write("\n")
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return path

    def delete(self, name: str) -> None:
        path = self.path_for(validate_name(name))
        try:
            path.unlink()
        except FileNotFoundError:
            raise ProfileError(f"profile '{name}' not found") from None
