"""Connection settings model, validation and JSON persistence.

settings.json layout (schema_version 1)::

    {
      "schema_version": 1,
      "last_mode": "modbus_rtu",
      "modes": {
        "modbus_rtu": {"port": "/dev/ttyUSB0", "baudrate": 9600, ...},
        "modbus_tcp": {"host": "192.168.1.10", "port": 502, ...}
      }
    }

Loading is forgiving: unknown keys are ignored, invalid values fall back to
defaults (with a warning), and a corrupt file is backed up instead of lost.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Union

from ..core.modes import CommunicationMode

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

BAUD_RATES: tuple[int, ...] = (
    1200, 2400, 4800, 9600, 14400, 19200, 38400, 57600, 115200, 230400, 460800, 921600,
)
DATA_BITS: tuple[int, ...] = (5, 6, 7, 8)
STOP_BITS: tuple[float, ...] = (1.0, 1.5, 2.0)
#: pyserial parity codes -> label
PARITIES: dict[str, str] = {"N": "None", "E": "Even", "O": "Odd", "M": "Mark", "S": "Space"}
#: RS485 direction control strategies
RS485_DIRECTION: dict[str, str] = {
    "auto": "Automatic (adapter handles TX/RX direction)",
    "rts_high_tx": "RTS high while transmitting",
    "rts_low_tx": "RTS low while transmitting",
}

_HOSTNAME = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


def _check_timeout(name: str, value: float, errors: list[str], lo: float = 0.01, hi: float = 600.0) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not lo <= float(value) <= hi:
        errors.append(f"{name} must be between {lo} and {hi} seconds")


def is_valid_host(host: str) -> bool:
    """Accept IPv4/IPv6 literals and RFC 1123 host names."""
    host = host.strip()
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if re.fullmatch(r"[0-9.]+", host):  # looks like a (bad) IPv4 address, e.g. 192.168.1.300
        return False
    return bool(_HOSTNAME.match(host))


@dataclass
class SerialSettings:
    port: str = ""
    baudrate: int = 9600
    bytesize: int = 8
    parity: str = "N"
    stopbits: float = 1.0
    read_timeout: float = 1.0
    write_timeout: float = 1.0
    rs485_direction: str = "auto"

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not isinstance(self.port, str):
            errors.append("port must be text")
        if not isinstance(self.baudrate, int) or isinstance(self.baudrate, bool) or not 50 <= self.baudrate <= 4_000_000:
            errors.append("baud rate must be an integer between 50 and 4000000")
        if self.bytesize not in DATA_BITS:
            errors.append(f"data bits must be one of {DATA_BITS}")
        if self.parity not in PARITIES:
            errors.append(f"parity must be one of {tuple(PARITIES)}")
        if self.stopbits not in STOP_BITS:
            errors.append(f"stop bits must be one of {STOP_BITS}")
        if self.stopbits == 1.5 and self.bytesize != 5:
            errors.append("1.5 stop bits is only valid with 5 data bits")
        _check_timeout("read timeout", self.read_timeout, errors)
        _check_timeout("write timeout", self.write_timeout, errors)
        if self.rs485_direction not in RS485_DIRECTION:
            errors.append(f"RS485 direction must be one of {tuple(RS485_DIRECTION)}")
        return errors

    def summary(self) -> str:
        stop = int(self.stopbits) if float(self.stopbits).is_integer() else self.stopbits
        return f"{self.port or '(no port)'}  {self.baudrate} {self.bytesize}{self.parity}{stop}"


@dataclass
class TcpSettings:
    host: str = "192.168.1.100"
    port: int = 502
    connect_timeout: float = 3.0
    receive_timeout: float = 1.0

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not isinstance(self.host, str) or not is_valid_host(self.host):
            errors.append("host must be a valid IPv4/IPv6 address or host name")
        if not isinstance(self.port, int) or isinstance(self.port, bool) or not 1 <= self.port <= 65535:
            errors.append("port must be an integer between 1 and 65535")
        _check_timeout("connect timeout", self.connect_timeout, errors)
        _check_timeout("receive timeout", self.receive_timeout, errors)
        return errors

    def summary(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


ConnectionSettings = Union[SerialSettings, TcpSettings]

SCAN_STRATEGIES: dict[str, str] = {
    "quick": "Quick - one request per ID, no retries",
    "standard": "Standard - retry IDs with no/garbled reply",
    "thorough": "Thorough - retries + second request to confirm each hit",
}
SCAN_FUNCTIONS: tuple[int, ...] = (1, 2, 3, 4)


@dataclass
class ScanSettings:
    """Last used scanner parameters (persisted)."""

    start_unit: int = 1
    end_unit: int = 247
    timeout: float = 0.5
    retries: int = 1
    function: int = 3
    address: int = 0
    count: int = 1
    strategy: str = "standard"
    delay: float = 0.02
    read_device_id: bool = False
    tcp_hosts: str = ""
    #: False = scan every Unit ID (1-247); True = only start_unit..end_unit
    limit_range: bool = False
    #: nothing found -> automatically retry with the other baud rates / read functions
    auto_sweep: bool = True

    def validate(self) -> list[str]:
        errors: list[str] = []

        def is_int(v: object) -> bool:
            return isinstance(v, int) and not isinstance(v, bool)

        if not (is_int(self.start_unit) and is_int(self.end_unit) and 0 <= self.start_unit <= self.end_unit <= 255):
            errors.append("unit range must satisfy 0 <= start <= end <= 255")
        _check_timeout("scan timeout", self.timeout, errors, lo=0.02, hi=30.0)
        if not is_int(self.retries) or not 0 <= self.retries <= 10:
            errors.append("retries must be 0-10")
        if self.function not in SCAN_FUNCTIONS:
            errors.append("function must be 01-04")
        if not is_int(self.address) or not 0 <= self.address <= 0xFFFF:
            errors.append("register address must be 0-65535")
        limit = 2000 if self.function in (1, 2) else 125
        if not is_int(self.count) or not 1 <= self.count <= limit:
            errors.append(f"count must be 1-{limit}")
        elif is_int(self.address) and self.address + self.count > 0x10000:
            errors.append("address + count exceeds 65536")
        if self.strategy not in SCAN_STRATEGIES:
            errors.append(f"strategy must be one of {tuple(SCAN_STRATEGIES)}")
        if not isinstance(self.delay, (int, float)) or isinstance(self.delay, bool) or not 0 <= self.delay <= 10:
            errors.append("delay between requests must be 0-10 s")
        if not isinstance(self.read_device_id, bool):
            errors.append("read_device_id must be true/false")
        if not isinstance(self.tcp_hosts, str):
            errors.append("tcp_hosts must be text")
        if not isinstance(self.limit_range, bool) or not isinstance(self.auto_sweep, bool):
            errors.append("limit_range / auto_sweep must be true/false")
        return errors


def _fill_dataclass(obj: Any, data: Any, warnings: list[str], context: str) -> Any:
    """Copy valid, type-matching fields from ``data`` into the dataclass ``obj``."""
    if not isinstance(data, dict):
        warnings.append(f"{context}: expected an object, using defaults")
        return obj
    for f in fields(obj):
        if f.name not in data:
            continue
        value = data[f.name]
        default = getattr(obj, f.name)
        if isinstance(default, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if type(value) is not type(default):
            warnings.append(f"{context}.{f.name}: invalid type, using default {default!r}")
            continue
        setattr(obj, f.name, value)
    return obj


def default_settings_for(mode: CommunicationMode) -> ConnectionSettings:
    if mode.is_serial:
        return SerialSettings()
    return TcpSettings(port=mode.info.default_tcp_port)


def settings_from_dict(mode: CommunicationMode, data: Any, warnings: list[str]) -> ConnectionSettings:
    """Build mode settings from a dict, keeping defaults for bad/missing fields."""
    context = f"modes.{mode.key}"
    obj = _fill_dataclass(default_settings_for(mode), data, warnings, context)
    errors = obj.validate()
    if errors:
        warnings.append(f"{context}: {'; '.join(errors)} - using defaults for this mode")
        return default_settings_for(mode)
    return obj


@dataclass
class AppSettings:
    last_mode: str | None = None
    modes: dict[str, ConnectionSettings] = field(default_factory=dict)
    scan: ScanSettings = field(default_factory=ScanSettings)
    schema_version: int = SCHEMA_VERSION

    def for_mode(self, mode: CommunicationMode) -> ConnectionSettings:
        """Settings for a mode (defaults if never saved). Returns a live object."""
        if mode.key not in self.modes:
            self.modes[mode.key] = default_settings_for(mode)
        return self.modes[mode.key]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "last_mode": self.last_mode,
            "modes": {k: asdict(v) for k, v in sorted(self.modes.items())},
            "scan": asdict(self.scan),
        }

    @classmethod
    def from_dict(cls, data: Any) -> tuple["AppSettings", list[str]]:
        warnings: list[str] = []
        settings = cls()
        if not isinstance(data, dict):
            return settings, ["settings file does not contain a JSON object - using defaults"]
        version = data.get("schema_version", SCHEMA_VERSION)
        if not isinstance(version, int) or version > SCHEMA_VERSION:
            warnings.append(f"settings schema_version {version!r} is newer than supported ({SCHEMA_VERSION}); "
                            "reading known fields only")
        last = data.get("last_mode")
        if isinstance(last, str):
            try:
                CommunicationMode.from_key(last)
                settings.last_mode = last
            except KeyError:
                warnings.append(f"unknown last_mode {last!r} ignored")
        modes = data.get("modes", {})
        if isinstance(modes, dict):
            for key, value in modes.items():
                try:
                    mode = CommunicationMode.from_key(key)
                except KeyError:
                    warnings.append(f"unknown mode {key!r} ignored")
                    continue
                settings.modes[key] = settings_from_dict(mode, value, warnings)
        if "scan" in data:
            scan = _fill_dataclass(ScanSettings(), data["scan"], warnings, "scan")
            errors = scan.validate()
            if errors:
                warnings.append(f"scan: {'; '.join(errors)} - using default scan settings")
                scan = ScanSettings()
            settings.scan = scan
        return settings, warnings


class SettingsStore:
    """Loads and atomically saves AppSettings to a JSON file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> tuple[AppSettings, list[str]]:
        if not self.path.exists():
            return AppSettings(), []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            backup = self.path.with_name(f"{self.path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
            try:
                os.replace(self.path, backup)
                note = f"backed up to {backup.name}"
            except OSError:
                note = "could not back it up"
            log.warning("settings file unreadable (%s); %s", exc, note)
            return AppSettings(), [f"settings file was unreadable ({exc}); {note}; using defaults"]
        settings, warnings = AppSettings.from_dict(data)
        for w in warnings:
            log.warning("settings: %s", w)
        return settings, warnings

    def save(self, settings: AppSettings) -> None:
        """Write atomically (temp file + rename) so a crash never leaves a half-written file."""
        for key, value in [*settings.modes.items(), ("scan", settings.scan)]:
            errors = value.validate()
            if errors:
                raise ValueError(f"refusing to save invalid settings for {key}: {'; '.join(errors)}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(settings.to_dict(), indent=2, sort_keys=False) + "\n"
        fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
