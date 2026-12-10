"""Device command profiles: model, validation and .txt (JSON) storage.

A profile describes how ONE device family changes its Modbus Unit ID: optional
password, a sequence of command steps (Modbus writes, vendor HEX templates,
delays, reads) and how to verify the result. Modbus has no standard "change
Unit ID" command, so nothing here is assumed - every register, function code
and packet comes from the profile.

File format (UTF-8 JSON in a ``.txt`` file, one profile per file)::

    {
      "format": "modbus-utility/device-profile",
      "version": 1,
      "name": "Energy Meter A",
      "manufacturer": "...", "model": "...",
      "procedure": [ {"type": "modbus_write", "function": 6, "register": 256,
                      "values": "[NEW_ID:u16]"} ],
      ...
    }

Profiles are data only. Templates are parsed by core.command_builder's
whitelist; nothing in a profile is ever executed as code.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from ..core.checksum import CHECKSUMS
from ..core.command_builder import (
    BuildContext,
    PasswordSpec,
    TemplateError,
    build,
    parse_pattern,
    parse_template,
    template_fields,
)

PROFILE_FORMAT = "modbus-utility/device-profile"
PROFILE_VERSION = 1
PROFILE_SUFFIX = ".txt"
MAX_PROFILE_BYTES = 256 * 1024

STEP_TYPES = {
    "modbus_write": "Modbus write (FC06 single register / FC16 multiple registers)",
    "raw": "Vendor HEX template (complete packet, or a PDU framed as Modbus)",
    "read": "Modbus read (FC03/FC04), optionally checking the returned data",
    "delay": "Wait (e.g. for the device to store settings or restart)",
}
TARGETS = ("current", "new", "broadcast")
EXPECTS = {
    "auto": "Modbus reply for Modbus steps, any reply for raw packets",
    "modbus_ok": "valid Modbus reply without exception",
    "any": "any reply bytes",
    "pattern": "reply must match the HEX pattern (?? = any byte, ... = any rest)",
    "none": "do not wait for a reply",
}
AUTH_METHODS = {
    "none": "No password",
    "separate": "Separate authentication / unlock command before the ID change",
    "embedded": "Password embedded inside the ID-change packet",
    "register_sequence": "Password written as part of a register write sequence",
}
PROTOCOLS = {"any": "Modbus RTU and TCP", "rtu": "Modbus RTU only", "tcp": "Modbus TCP only"}

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()\-+]{0,63}$")


class ProfileError(ValueError):
    """Invalid profile. ``errors`` lists every problem found."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


# ---------------------------------------------------------------------------- model
@dataclass
class SerialDefaults:
    baudrate: int = 9600
    bytesize: int = 8
    parity: str = "N"
    stopbits: float = 1.0


@dataclass
class AuthConfig:
    method: str = "none"
    password_required: bool = False
    password: PasswordSpec = field(default_factory=PasswordSpec)


@dataclass
class ProcedureStep:
    type: str = "modbus_write"
    name: str = ""
    target: Any = "current"       # current | new | broadcast | fixed unit number
    function: int = 6             # modbus_write: 6/16 ; read: 3/4
    register: int = 0
    count: int = 1                # read
    values: str = ""              # modbus_write: data template; read: expected data (optional)
    template: str = ""            # raw
    frame: str = "none"           # raw: none (template is the full packet) | modbus (template is a PDU)
    expect: str = "auto"
    pattern: str = ""
    check_crc: bool = False       # raw: reply must end with a valid Modbus CRC
    timeout_ms: int = 0           # 0 = profile default
    retries: int = -1             # -1 = profile default
    delay_ms: int = 0             # delay step: wait time; other steps: wait after the step

    def title(self, index: int) -> str:
        return self.name or f"Step {index + 1} ({self.type})"


@dataclass
class VerifyConfig:
    enabled: bool = True
    function: int = 3
    register: int = 0
    count: int = 1
    delay_ms: int = 500
    attempts: int = 3
    expect_values: str = ""       # optional template, e.g. "[NEW_ID:u16]"
    check_old_id: bool = True


@dataclass
class DeviceProfile:
    name: str = "New profile"
    manufacturer: str = ""
    model: str = ""
    description: str = ""
    protocol: str = "any"
    serial: SerialDefaults = field(default_factory=SerialDefaults)
    default_unit: int = 1
    new_id_min: int = 1
    new_id_max: int = 247
    auth: AuthConfig = field(default_factory=AuthConfig)
    checksum: str = "crc16_modbus"
    parameters: dict[str, int] = field(default_factory=dict)
    procedure: list[ProcedureStep] = field(default_factory=list)
    verify: VerifyConfig = field(default_factory=VerifyConfig)
    requires_power_cycle: bool = False
    timeout_ms: int = 1000
    retries: int = 0
    notes: str = ""
    example: bool = False

    # ------------------------------------------------------------------ helpers
    @property
    def has_password(self) -> bool:
        return bool(self.auth.password.value)

    def label(self) -> str:
        vendor = " ".join(p for p in (self.manufacturer, self.model) if p)
        return f"{self.name} ({vendor})" if vendor else self.name

    def uses_password(self) -> bool:
        for step in self.procedure:
            for text in (step.values, step.template):
                if text and "PASSWORD" in _safe_fields(text):
                    return True
        return False

    def to_dict(self, include_password: bool = True) -> dict[str, Any]:
        data = asdict(self)
        out: dict[str, Any] = {"format": PROFILE_FORMAT, "version": PROFILE_VERSION}
        out.update(data)
        if not include_password:
            out["auth"]["password"]["value"] = ""
            if self.has_password:
                out["password_excluded"] = True
        return out

    def to_text(self, include_password: bool = True) -> str:
        return json.dumps(self.to_dict(include_password), indent=2, ensure_ascii=False) + "\n"

    def copy(self) -> "DeviceProfile":
        profile, _ = profile_from_dict(self.to_dict())
        return profile


def _safe_fields(text: str) -> set[str]:
    try:
        return template_fields(text)
    except TemplateError:
        return set()


# ---------------------------------------------------------------------------- parsing / validation
def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check_int(errors: list[str], where: str, value: Any, lo: int, hi: int) -> None:
    if not _is_int(value) or not lo <= value <= hi:
        errors.append(f"{where} must be a whole number {lo}-{hi} (got {value!r})")


def _fill(cls, data: Any, where: str, errors: list[str], warnings: list[str], nested: dict | None = None):
    """Build dataclass ``cls`` from ``data``: defaults for missing keys, warn on unknown keys."""
    nested = nested or {}
    if data is None:
        return cls()
    if not isinstance(data, dict):
        errors.append(f"{where} must be an object")
        return cls()
    known = {f.name: f for f in fields(cls)}
    kwargs = {}
    for key, value in data.items():
        if key not in known:
            warnings.append(f"{where}: unknown field '{key}' ignored")
            continue
        if key in nested:
            kwargs[key] = nested[key](value, f"{where}.{key}")
            continue
        default = getattr(cls(), key)
        if isinstance(default, bool):
            if not isinstance(value, bool):
                errors.append(f"{where}.{key} must be true or false")
                continue
        elif isinstance(default, float):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                errors.append(f"{where}.{key} must be a number")
                continue
            value = float(value)
        elif isinstance(default, int):
            if not _is_int(value):
                errors.append(f"{where}.{key} must be a whole number")
                continue
        elif isinstance(default, str):
            if not isinstance(value, str):
                errors.append(f"{where}.{key} must be text")
                continue
        kwargs[key] = value
    return cls(**kwargs)


def profile_from_dict(data: Any, source: str = "profile") -> tuple[DeviceProfile, list[str]]:
    """Parse and validate. Returns (profile, warnings). Raises ProfileError."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(data, dict):
        raise ProfileError([f"{source}: top level must be a JSON object"])
    fmt = data.get("format")
    if fmt != PROFILE_FORMAT:
        raise ProfileError([f"{source}: not a Modbus Utility device profile (format must be '{PROFILE_FORMAT}')"])
    version = data.get("version")
    if not _is_int(version) or version < 1:
        raise ProfileError([f"{source}: missing or invalid profile version"])
    if version > PROFILE_VERSION:
        raise ProfileError([f"{source}: profile version {version} is newer than supported ({PROFILE_VERSION}); "
                            "update Modbus Utility"])
    body = {k: v for k, v in data.items() if k not in ("format", "version", "password_excluded")}

    def steps(value, where):
        if not isinstance(value, list):
            errors.append(f"{where} must be a list of steps")
            return []
        if len(value) > 32:
            errors.append(f"{where}: at most 32 steps")
        return [_fill(ProcedureStep, item, f"{where}[{i + 1}]", errors, warnings, {"target": lambda v, w: v})
                for i, item in enumerate(value)]

    def auth(value, where):
        return _fill(AuthConfig, value, where, errors, warnings,
                     {"password": lambda v, w: _fill(PasswordSpec, v, w, errors, warnings)})

    def params(value, where):
        if not isinstance(value, dict):
            errors.append(f"{where} must be an object of name: number")
            return {}
        out = {}
        for key, v in value.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,31}", key):
                errors.append(f"{where}: invalid parameter name {key!r}")
            elif not _is_int(v) or not -(2**31) <= v < 2**32:
                errors.append(f"{where}.{key} must be a whole number")
            else:
                out[key] = v
        return out

    profile = _fill(DeviceProfile, body, source, errors, warnings, {
        "serial": lambda v, w: _fill(SerialDefaults, v, w, errors, warnings),
        "auth": auth,
        "verify": lambda v, w: _fill(VerifyConfig, v, w, errors, warnings),
        "procedure": steps,
        "parameters": params,
    })
    if errors:
        raise ProfileError(errors)
    errors.extend(validate_profile(profile))
    if errors:
        raise ProfileError(errors)
    warnings.extend(profile_warnings(profile))
    return profile, warnings


def validate_profile(p: DeviceProfile) -> list[str]:
    """Semantic checks. Returns a list of errors (empty = valid)."""
    errors: list[str] = []
    if not isinstance(p.name, str) or not _NAME_RE.match(p.name.strip()):
        errors.append("name must be 1-64 characters: letters, digits, space . _ - ( ) +")
    for key in ("manufacturer", "model"):
        if len(getattr(p, key)) > 80:
            errors.append(f"{key} is too long (max 80)")
    if len(p.description) > 2000 or len(p.notes) > 8000:
        errors.append("description/notes are too long")
    if p.protocol not in PROTOCOLS:
        errors.append(f"protocol must be one of {', '.join(PROTOCOLS)}")
    s = p.serial
    _check_int(errors, "serial.baudrate", s.baudrate, 50, 4_000_000)
    if s.bytesize not in (5, 6, 7, 8):
        errors.append("serial.bytesize must be 5-8")
    if s.parity not in ("N", "E", "O", "M", "S"):
        errors.append("serial.parity must be N, E, O, M or S")
    if s.stopbits not in (1.0, 1.5, 2.0):
        errors.append("serial.stopbits must be 1, 1.5 or 2")
    _check_int(errors, "default_unit", p.default_unit, 0, 255)
    _check_int(errors, "new_id_min", p.new_id_min, 1, 247)
    _check_int(errors, "new_id_max", p.new_id_max, 1, 247)
    if _is_int(p.new_id_min) and _is_int(p.new_id_max) and p.new_id_min > p.new_id_max:
        errors.append("new_id_min is greater than new_id_max")
    if p.auth.method not in AUTH_METHODS:
        errors.append(f"auth.method must be one of {', '.join(AUTH_METHODS)}")
    errors.extend(f"auth.password: {e}" for e in p.auth.password.validate())
    if p.checksum not in CHECKSUMS:
        errors.append(f"checksum must be one of {', '.join(CHECKSUMS)}")
    _check_int(errors, "timeout_ms", p.timeout_ms, 20, 60_000)
    _check_int(errors, "retries", p.retries, 0, 10)
    if not p.procedure:
        errors.append("procedure has no steps")
    for i, step in enumerate(p.procedure):
        errors.extend(f"{step.title(i)}: {e}" for e in validate_step(step, p))
    v = p.verify
    if v.function not in (3, 4):
        errors.append("verify.function must be 3 or 4")
    _check_int(errors, "verify.register", v.register, 0, 0xFFFF)
    _check_int(errors, "verify.count", v.count, 1, 125)
    _check_int(errors, "verify.delay_ms", v.delay_ms, 0, 120_000)
    _check_int(errors, "verify.attempts", v.attempts, 1, 20)
    if v.expect_values:
        errors.extend(f"verify.expect_values: {e}" for e in _template_errors(v.expect_values, p))
    if p.uses_password() and p.auth.method == "none":
        errors.append("a step uses [PASSWORD] but auth.method is 'none'")
    return errors


def _template_errors(text: str, p: DeviceProfile) -> list[str]:
    try:
        names = template_fields(text)
    except TemplateError as exc:
        return [str(exc)]
    builtin = {"CURRENT_ID", "UNIT", "DEVICE_ADDRESS", "NEW_ID", "NEW_UNIT_ID", "FUNCTION", "FUNCTION_CODE",
               "REGISTER", "VALUE", "PASSWORD", "DATA"}
    errors = [f"unknown parameter [{n}] - add it to the profile parameters"
              for n in sorted(names - builtin) if n not in p.parameters]
    if "DATA" in names:
        errors.append("[DATA] is only available in the HEX command builder, not in profiles")
    if "VALUE" in names:
        errors.append("[VALUE] is only available in the HEX command builder; use a profile parameter")
    return errors


def validate_step(step: ProcedureStep, p: DeviceProfile) -> list[str]:
    errors: list[str] = []
    if step.type not in STEP_TYPES:
        return [f"type must be one of {', '.join(STEP_TYPES)}"]
    if len(step.name) > 80:
        errors.append("name is too long")
    if not (step.target in TARGETS or (_is_int(step.target) and 0 <= step.target <= 255)):
        errors.append("target must be 'current', 'new', 'broadcast' or a Unit ID 0-255")
    if step.expect not in EXPECTS:
        errors.append(f"expect must be one of {', '.join(EXPECTS)}")
    if step.expect == "pattern":
        try:
            parse_pattern(step.pattern)
        except TemplateError as exc:
            errors.append(f"pattern: {exc}")
    _check_int(errors, "timeout_ms", step.timeout_ms, 0, 60_000)
    _check_int(errors, "retries", step.retries, -1, 10)
    _check_int(errors, "delay_ms", step.delay_ms, 0, 120_000)
    if step.type == "delay":
        if step.delay_ms <= 0:
            errors.append("delay step needs delay_ms > 0")
        return errors
    if step.type == "modbus_write":
        if step.function not in (6, 16):
            errors.append("modbus_write function must be 6 or 16")
        _check_int(errors, "register", step.register, 0, 0xFFFF)
        if not step.values.strip():
            errors.append("values template is empty (e.g. \"[NEW_ID:u16]\")")
        else:
            errors.extend(f"values: {e}" for e in _template_errors(step.values, p))
            if not errors:
                errors.extend(_check_write_size(step, p))
    elif step.type == "read":
        if step.function not in (3, 4):
            errors.append("read function must be 3 or 4")
        _check_int(errors, "register", step.register, 0, 0xFFFF)
        _check_int(errors, "count", step.count, 1, 125)
        if step.values.strip():
            errors.extend(f"values: {e}" for e in _template_errors(step.values, p))
    elif step.type == "raw":
        if step.frame not in ("none", "modbus"):
            errors.append("frame must be 'none' or 'modbus'")
        if not step.template.strip():
            errors.append("template is empty")
        else:
            errors.extend(f"template: {e}" for e in _template_errors(step.template, p))
        if step.expect == "modbus_ok" and step.frame != "modbus":
            errors.append("expect 'modbus_ok' needs frame 'modbus'")
    if step.target == "broadcast" and step.expect not in ("none", "auto"):
        errors.append("broadcast steps get no reply: use expect 'none'")
    return errors


def _check_write_size(step: ProcedureStep, p: DeviceProfile) -> list[str]:
    """Build the values with sample IDs to check the register data length."""
    spec = p.auth.password
    sample_pw = bytes(spec.length or 2)
    try:
        built = build(step.values, BuildContext(current_id=1, new_id=2, password=sample_pw,
                                                function=step.function, register=step.register,
                                                params=dict(p.parameters), default_checksum=p.checksum))
    except TemplateError as exc:
        return [f"values: {exc}"]
    n = len(built.data)
    natural_pw = "PASSWORD" in _safe_fields(step.values) and not spec.length
    if natural_pw:
        return []  # length known only at run time; checked then
    if step.function == 6 and n != 2:
        return [f"FC06 writes exactly 2 bytes (one register) but values give {n} byte(s)"]
    if step.function == 16 and (n == 0 or n % 2 or n > 246):
        return [f"FC16 needs an even number of bytes (2-246) but values give {n}"]
    return []


def profile_warnings(p: DeviceProfile) -> list[str]:
    warnings = []
    uses_new = any("NEW_ID" in _safe_fields(s.values) | _safe_fields(s.template) or
                   "NEW_UNIT_ID" in _safe_fields(s.values) | _safe_fields(s.template) for s in p.procedure)
    if not uses_new:
        warnings.append("no step uses [NEW_ID] - this procedure cannot change the Unit ID by itself")
    if p.auth.method != "none" and not p.uses_password() and p.auth.password_required:
        warnings.append("a password is required but no step uses [PASSWORD]")
    if p.example:
        warnings.append("example profile - check every register/packet against your device manual before use")
    return warnings


# ---------------------------------------------------------------------------- files
def profile_filename(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._") or "profile"
    return stem[:64] + PROFILE_SUFFIX


def load_profile_file(path: Path) -> tuple[DeviceProfile, list[str]]:
    """Read and validate one profile file. Raises ProfileError (also for I/O and JSON errors)."""
    try:
        if path.stat().st_size > MAX_PROFILE_BYTES:
            raise ProfileError([f"{path.name}: file is larger than {MAX_PROFILE_BYTES // 1024} KB"])
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ProfileError([f"{path.name}: cannot read ({exc.strerror or exc})"]) from None
    except UnicodeDecodeError:
        raise ProfileError([f"{path.name}: not UTF-8 text"]) from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProfileError([f"{path.name}: not valid JSON (line {exc.lineno}, column {exc.colno}: {exc.msg})"]) from None
    return profile_from_dict(data, path.name)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=PROFILE_SUFFIX)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@dataclass
class ProfileEntry:
    profile: DeviceProfile
    path: Path
    builtin: bool  # shipped example (read-only)
    warnings: list[str]


class DeviceProfileStore:
    """User profiles in ``<data>/DeviceProfile`` plus read-only examples shipped with the app."""

    def __init__(self, directory: Path, examples_dir: Path | None = None) -> None:
        self.directory = directory
        self.examples_dir = examples_dir

    def list(self) -> tuple[list[ProfileEntry], list[str]]:
        """All valid profiles (user first, then examples) and problems with invalid files."""
        entries: list[ProfileEntry] = []
        problems: list[str] = []
        seen: set[str] = set()
        for directory, builtin in ((self.directory, False), (self.examples_dir, True)):
            if directory is None or not directory.is_dir():
                continue
            for path in sorted(directory.glob("*" + PROFILE_SUFFIX)):
                if path.name.startswith("."):
                    continue
                try:
                    profile, warnings = load_profile_file(path)
                except ProfileError as exc:
                    problems.append(("example " if builtin else "") + str(exc))
                    continue
                key = profile.name.casefold()
                if key in seen:
                    if not builtin:
                        problems.append(f"{path.name}: duplicate profile name '{profile.name}' ignored")
                    continue
                seen.add(key)
                entries.append(ProfileEntry(profile, path, builtin, warnings))
        return entries, problems

    def path_for(self, name: str) -> Path:
        return self.directory / profile_filename(name)

    def find(self, name: str) -> ProfileEntry | None:
        entries, _ = self.list()
        for entry in entries:
            if entry.profile.name.casefold() == name.casefold():
                return entry
        return None

    def exists(self, name: str) -> bool:
        entry = self.find(name)
        return (entry is not None and not entry.builtin) or self.path_for(name).exists()

    def save(self, profile: DeviceProfile, overwrite: bool = False, old_name: str | None = None) -> Path:
        """Validate and write a user profile. ``old_name`` = rename/update of that profile."""
        errors = validate_profile(profile)
        if errors:
            raise ProfileError(errors)
        path = self.path_for(profile.name)
        renamed = old_name is not None and profile_filename(old_name) != path.name
        if path.exists() and not overwrite and (old_name is None or renamed):
            raise FileExistsError(f"a profile file named {path.name} already exists")
        _atomic_write(path, profile.to_text(include_password=True))
        if renamed:
            try:
                self.path_for(old_name).unlink()
            except FileNotFoundError:
                pass
        return path

    def delete(self, name: str) -> None:
        entry = self.find(name)
        if entry is None or entry.builtin:
            raise FileNotFoundError(f"no user profile named '{name}'")
        entry.path.unlink()

    def duplicate(self, name: str, new_name: str) -> DeviceProfile:
        entry = self.find(name)
        if entry is None:
            raise FileNotFoundError(f"no profile named '{name}'")
        if self.find(new_name) is not None:
            raise FileExistsError(f"a profile named '{new_name}' already exists")
        copy = entry.profile.copy()
        copy.name = new_name
        copy.example = False
        self.save(copy)
        return copy

    def import_file(self, path: Path, overwrite: bool = False) -> tuple[DeviceProfile, list[str]]:
        """Validate an external file and add it to the library."""
        profile, warnings = load_profile_file(path)
        profile.example = False
        existing = self.find(profile.name)
        if existing is not None and (existing.builtin or not overwrite):
            raise FileExistsError(f"a profile named '{profile.name}' already exists")
        self.save(profile, overwrite=overwrite)
        return profile, warnings

    @staticmethod
    def export(profile: DeviceProfile, path: Path, include_password: bool = False,
               overwrite: bool = False) -> Path:
        if path.is_dir():
            path = path / profile_filename(profile.name)
        if path.suffix.lower() != PROFILE_SUFFIX:
            path = path.with_suffix(PROFILE_SUFFIX)
        if path.exists() and not overwrite:
            raise FileExistsError(f"{path} already exists")
        _atomic_write(path, profile.to_text(include_password=include_password))
        return path


def examples_dir() -> Path:
    """profiles/examples next to the package (read-only, shipped with the source)."""
    return Path(__file__).resolve().parents[2] / "profiles" / "examples"
