"""Unit ID change: plan (preview) and execute a profile's vendor procedure.

Modbus defines no universal "change Unit ID" command. Everything sent here
comes from a DeviceProfile (registers, function codes, vendor packets,
password handling). The flow is:

1. :func:`build_plan` - validate IDs and build every packet up front, so the
   user sees the exact bytes (passwords masked) before anything is sent.
2. :func:`probe_unit` - optional pre-check that the new ID is not already in use.
3. :class:`IdChangeExecutor` - send the steps in order, check each reply,
   stop on the first failure, then verify that the device answers on the NEW
   ID before reporting success (and check whether the old ID still answers).

No I/O happens in build_plan; only the executor talks to the device.
"""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass, field
from typing import Callable

from ..config.device_profiles import DeviceProfile, ProcedureStep, VerifyConfig, validate_profile
from . import modbus_protocol as mp
from .checksum import check_crc16_modbus
from .command_builder import (
    BuildContext,
    BuiltCommand,
    TemplateError,
    build,
    masked_hex,
    match_pattern,
)
from .modbus_client import STATUS_SENT, ModbusClient, TransactionResult

NEW_ID_RANGE = (1, 247)
#: gateway exceptions: "path unavailable" / "target failed to respond" = nobody at that ID
GATEWAY_NO_TARGET = (0x0A, 0x0B)


class PlanError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


# ---------------------------------------------------------------------------- plan
@dataclass
class PlannedStep:
    index: int
    title: str
    kind: str                  # "modbus" (PDU framed by the client) | "raw" (complete packet) | "delay"
    step: ProcedureStep
    unit: int | None = None
    pdu: bytes = b""
    pdu_mask: tuple[tuple[int, int], ...] = ()
    frame: bytes = b""         # complete packet (raw) or RTU frame preview (modbus)
    frame_mask: tuple[tuple[int, int], ...] = ()
    expect: str = "none"
    pattern: str = ""
    check_crc: bool = False
    expected_data: bytes | None = None   # read steps: required register data
    timeout: float = 1.0
    attempts: int = 1
    delay_after: float = 0.0
    description: str = ""

    def preview(self, framing: str, mask: bool = True) -> str:
        """HEX of what goes on the wire (MBAP transaction id shown as ?? ??)."""
        if self.kind == "delay":
            return f"wait {self.step.delay_ms} ms"
        if self.kind == "raw":
            return masked_hex(self.frame, self.frame_mask if mask else ())
        if framing == "rtu":
            return masked_hex(self.frame, self.frame_mask if mask else ())
        header = struct.pack(">HHB", 0, len(self.pdu) + 1, self.unit or 0)
        body = masked_hex(header + self.pdu, tuple((a + 5, b + 5) for a, b in self.pdu_mask) if mask else ())
        return "?? ?? " + body


@dataclass
class IdChangePlan:
    profile: DeviceProfile
    framing: str
    current_id: int
    new_id: int
    steps: list[PlannedStep]
    verify: VerifyConfig
    expected_verify_data: bytes | None
    warnings: list[str] = field(default_factory=list)

    @property
    def sends_password(self) -> bool:
        return any(s.frame_mask or s.pdu_mask for s in self.steps)

    def preview_lines(self, mask: bool = True) -> list[str]:
        lines = [f"Profile: {self.profile.label()}",
                 f"Modbus {self.framing.upper()}: Unit ID {self.current_id} -> {self.new_id}"]
        for s in self.steps:
            target = "" if s.kind == "delay" else f" -> unit {s.unit}"
            lines.append(f"{s.index + 1}. {s.title}{target}: {s.description}")
            if s.kind != "delay":
                lines.append(f"   TX {s.preview(self.framing, mask)}")
                lines.append(f"   expect {expect_text(s)}; timeout {s.timeout * 1000:.0f} ms, "
                             f"attempts {s.attempts}" + (f", then wait {s.delay_after * 1000:.0f} ms" if s.delay_after else ""))
        v = self.verify
        if self.profile.requires_power_cycle:
            lines.append("Then: power-cycle the device and press Verify (the new ID is active only after restart).")
        elif v.enabled:
            lines.append(f"Verify: wait {v.delay_ms} ms, read FC{v.function:02d} register {v.register} x{v.count} "
                         f"from unit {self.new_id} (up to {v.attempts} attempts)"
                         + (" and compare the data" if self.expected_verify_data is not None else ""))
        else:
            lines.append("Verify: disabled in this profile - the result will be UNVERIFIED.")
        return lines


def expect_text(s: PlannedStep) -> str:
    if s.expect == "pattern":
        return f"reply matching {s.pattern}"
    text = {"modbus_ok": "Modbus reply (no exception)", "any": "any reply", "none": "no reply"}[s.expect]
    if s.check_crc:
        text += " with valid CRC"
    if s.expected_data is not None:
        text += f", data {s.expected_data.hex(' ').upper()}"
    return text


def validate_new_id(new_id: int, current_id: int, profile: DeviceProfile, framing: str) -> list[str]:
    errors = []
    lo, hi = max(NEW_ID_RANGE[0], profile.new_id_min), min(NEW_ID_RANGE[1], profile.new_id_max)
    if not isinstance(new_id, int) or not lo <= new_id <= hi:
        errors.append(f"new Unit ID must be {lo}-{hi}")
    clo, chi = mp.RTU_UNIT_RANGE if framing == "rtu" else mp.TCP_UNIT_RANGE
    if not isinstance(current_id, int) or not clo <= current_id <= chi:
        errors.append(f"current Unit ID must be {clo}-{chi}")
    if not errors and new_id == current_id:
        errors.append("new Unit ID is the same as the current one")
    return errors


def build_plan(profile: DeviceProfile, framing: str, current_id: int, new_id: int,
               password: str | None = None) -> IdChangePlan:
    """Validate everything and build all packets. Raises PlanError (messages never contain the password)."""
    errors = validate_profile(profile)
    if errors:
        raise PlanError([f"profile: {e}" for e in errors])
    if framing not in ("rtu", "tcp"):
        raise PlanError(["framing must be rtu or tcp"])
    if profile.protocol not in ("any", framing):
        raise PlanError([f"profile '{profile.name}' is for Modbus {profile.protocol.upper()} only"])
    errors = validate_new_id(new_id, current_id, profile, framing)
    if errors:
        raise PlanError(errors)
    warnings: list[str] = []
    pw_bytes: bytes | None = None
    pw_text = password if password else profile.auth.password.value
    if profile.uses_password():
        if not pw_text:
            raise PlanError(["this profile needs a password - enter it (it is never written to the log)"])
        try:
            pw_bytes = profile.auth.password.encode(pw_text)
        except TemplateError as exc:
            raise PlanError([f"password: {exc}"]) from None
    if framing == "tcp":
        warnings.append("Modbus TCP: this changes the Modbus Unit ID only - the IP address stays the same.")
    if profile.example:
        warnings.append("EXAMPLE profile: registers/packets are illustrative - confirm them in the device manual.")

    def ctx(step: ProcedureStep | None) -> BuildContext:
        return BuildContext(current_id=current_id, new_id=new_id, password=pw_bytes,
                            function=step.function if step else None, register=step.register if step else None,
                            params=dict(profile.parameters), default_checksum=profile.checksum)

    steps: list[PlannedStep] = []
    for i, step in enumerate(profile.procedure):
        try:
            steps.append(_plan_step(i, step, profile, framing, current_id, new_id, ctx(step)))
        except TemplateError as exc:
            errors.append(f"{step.title(i)}: {exc}")
    expected_verify = None
    if profile.verify.expect_values:
        try:
            expected_verify = build(profile.verify.expect_values, ctx(None)).data
        except TemplateError as exc:
            errors.append(f"verify: {exc}")
        else:
            if len(expected_verify) != profile.verify.count * 2:
                errors.append(f"verify: expect_values gives {len(expected_verify)} bytes, "
                              f"but {profile.verify.count} register(s) = {profile.verify.count * 2} bytes")
    if errors:
        raise PlanError(errors)
    return IdChangePlan(profile, framing, current_id, new_id, steps, profile.verify, expected_verify, warnings)


def _resolve_target(step: ProcedureStep, current_id: int, new_id: int) -> int:
    if step.target == "current":
        return current_id
    if step.target == "new":
        return new_id
    if step.target == "broadcast":
        return 0
    return int(step.target)


def _plan_step(i: int, step: ProcedureStep, profile: DeviceProfile, framing: str,
               current_id: int, new_id: int, ctx: BuildContext) -> PlannedStep:
    timeout = (step.timeout_ms or profile.timeout_ms) / 1000.0
    attempts = 1 + (profile.retries if step.retries < 0 else step.retries)
    ps = PlannedStep(i, step.title(i), "delay", step, timeout=timeout, attempts=attempts,
                     delay_after=step.delay_ms / 1000.0)
    if step.type == "delay":
        ps.delay_after = step.delay_ms / 1000.0
        ps.description = f"wait {step.delay_ms} ms"
        return ps
    unit = _resolve_target(step, current_id, new_id)
    broadcast = step.target == "broadcast"
    expect = step.expect
    if expect == "auto":
        expect = "none" if broadcast else ("any" if step.type == "raw" and step.frame == "none" else "modbus_ok")
    ps.unit, ps.expect, ps.pattern, ps.check_crc = unit, expect, step.pattern, step.check_crc
    if step.type == "raw" and step.frame == "none":
        built = build(step.template, ctx)
        ps.kind, ps.frame, ps.frame_mask = "raw", built.data, built.masked_ranges
        ps.description = f"vendor packet ({len(built.data)} bytes)"
        return ps
    if step.type == "raw":
        built = build(step.template, ctx)
        pdu, mask = built.data, built.masked_ranges
        ps.description = f"vendor PDU, function {pdu[0]:02X}h" if pdu else "vendor PDU"
    elif step.type == "modbus_write":
        built = build(step.values, ctx)
        data = built.data
        if step.function == 6:
            if len(data) != 2:
                raise TemplateError(f"FC06 needs exactly 2 data bytes, values give {len(data)}")
            pdu = struct.pack(">BH", 6, step.register) + data
            offset = 3
        else:
            if not data or len(data) % 2 or len(data) > 246:
                raise TemplateError(f"FC16 needs an even number of data bytes (2-246), values give {len(data)}")
            pdu = struct.pack(">BHHB", 16, step.register, len(data) // 2, len(data)) + data
            offset = 6
        mask = tuple((a + offset, b + offset) for a, b in built.masked_ranges)
        ps.description = (f"write {'register' if step.function == 6 else f'{len(data) // 2} registers'} "
                          f"{step.register} (FC{step.function:02d}) = {_masked_values(built)}")
    else:  # read
        pdu = mp.build_read_pdu(step.function, step.register, step.count)
        mask = ()
        if step.values.strip():
            expected = build(step.values, ctx)
            if len(expected.data) != step.count * 2:
                raise TemplateError(f"expected data is {len(expected.data)} bytes but {step.count} "
                                    f"register(s) = {step.count * 2} bytes")
            ps.expected_data = expected.data
        ps.description = f"read FC{step.function:02d} register {step.register} x{step.count}"
    if not pdu:
        raise TemplateError("empty PDU")
    ps.kind, ps.pdu, ps.pdu_mask = "modbus", pdu, mask
    ps.frame = mp.rtu_frame(unit, pdu) if framing == "rtu" else pdu
    ps.frame_mask = tuple((a + 1, b + 1) for a, b in mask) if framing == "rtu" else mask
    return ps


def _masked_values(built: BuiltCommand) -> str:
    return built.hex(mask=True)


# ---------------------------------------------------------------------------- execution
@dataclass
class StepOutcome:
    index: int
    title: str
    status: str                # ok | failed | sent | waited | stopped
    message: str
    request: str = ""          # masked HEX
    response: str = ""
    elapsed_ms: float = 0.0
    attempts: int = 0

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "sent", "waited")


@dataclass
class IdChangeOutcome:
    state: str                 # verified | verify-failed | unverified | step-failed | stopped
    message: str
    steps: list[StepOutcome] = field(default_factory=list)
    new_id_answers: bool | None = None
    old_id_answers: bool | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def success(self) -> bool:
        return self.state == "verified"


StepCallback = Callable[[StepOutcome], None]
MessageCallback = Callable[[str], None]


@dataclass
class ProbeResult:
    responded: bool
    result: TransactionResult | None
    message: str


async def probe_unit(client: ModbusClient, unit: int, verify: VerifyConfig,
                     attempts: int = 1, timeout: float | None = None) -> ProbeResult:
    """Read-only check whether ``unit`` answers (used for duplicate check and verification)."""
    last: TransactionResult | None = None
    for _ in range(max(1, attempts)):
        last = await client.read(unit, verify.function, verify.register, verify.count, timeout)
        if last.device_responded and last.exception_code not in GATEWAY_NO_TARGET:
            return ProbeResult(True, last, last.message)
        if last.status == "link-error":
            break
    return ProbeResult(False, last, last.message if last else "not tried")


class IdChangeExecutor:
    def __init__(self, client: ModbusClient, plan: IdChangePlan,
                 on_step: StepCallback | None = None, on_message: MessageCallback | None = None) -> None:
        if client.framing != plan.framing:
            raise ValueError(f"plan is for {plan.framing.upper()} but the connection is {client.framing.upper()}")
        self.client = client
        self.plan = plan
        self.on_step = on_step or (lambda s: None)
        self.on_message = on_message or (lambda m: None)
        self._stop = False

    def stop(self) -> None:
        """Stop before the next step (a packet already on the wire cannot be recalled)."""
        self._stop = True

    async def run(self) -> IdChangeOutcome:
        outcome = IdChangeOutcome("stopped", "")
        wrote = False
        for ps in self.plan.steps:
            if self._stop:
                outcome.message = f"Stopped by user before '{ps.title}'."
                return await self._after_failure(outcome, wrote)
            step_out = await self._run_step(ps)
            outcome.steps.append(step_out)
            self.on_step(step_out)
            if ps.kind != "delay" and ps.step.type != "read":
                wrote = True
            if not step_out.ok:
                outcome.state = "step-failed"
                outcome.message = f"'{ps.title}' failed: {step_out.message}"
                return await self._after_failure(outcome, wrote)
            if ps.delay_after and ps.kind != "delay":
                await asyncio.sleep(ps.delay_after)
        if self.plan.profile.requires_power_cycle:
            outcome.state = "unverified"
            outcome.message = ("All commands accepted. This device applies the new ID after a restart: "
                               "power-cycle it, then press Verify.")
            return outcome
        if not self.plan.verify.enabled:
            outcome.state = "unverified"
            outcome.message = ("All commands accepted, but verification is disabled in the profile - "
                               "the new ID is NOT confirmed. Scan or test-read Unit "
                               f"{self.plan.new_id} to check.")
            return outcome
        return await self.verify(outcome)

    async def verify(self, outcome: IdChangeOutcome | None = None, wait: bool = True) -> IdChangeOutcome:
        """Confirm the device answers at the new ID (and check the old ID)."""
        outcome = outcome or IdChangeOutcome("verify-failed", "")
        plan, v = self.plan, self.plan.verify
        if wait and v.delay_ms:
            self.on_message(f"Waiting {v.delay_ms} ms before verification ...")
            await asyncio.sleep(v.delay_ms / 1000.0)
        self.on_message(f"Verifying: reading unit {plan.new_id} (up to {v.attempts} attempts) ...")
        probe = await probe_unit(self.client, plan.new_id, v, attempts=v.attempts)
        outcome.new_id_answers = probe.responded
        if not probe.responded:
            outcome.state = "verify-failed"
            outcome.message = (f"No valid reply from the NEW Unit ID {plan.new_id} ({probe.message}). "
                               "The ID change is NOT confirmed.")
            await self._check_old(outcome)
            if outcome.old_id_answers:
                outcome.notes.append(f"Unit {plan.current_id} still answers: the change was probably not applied "
                                     "(wrong register/password, or the device needs a save command or restart).")
            return outcome
        result = probe.result
        assert result is not None
        if result.status == mp.ModbusExceptionResponse.status:
            outcome.state = "verify-failed"
            outcome.message = (f"Unit {plan.new_id} answered with a Modbus exception ({result.message}), not with "
                               "data - the ID change is NOT confirmed. Check the profile's verify register, or "
                               "another device/gateway may be answering.")
            await self._check_old(outcome)
            return outcome
        if plan.expected_verify_data is not None:
            data = result.response_pdu[2:]
            if data != plan.expected_verify_data:
                outcome.state = "verify-failed"
                outcome.message = (f"Unit {plan.new_id} answered, but register data {data.hex(' ').upper()} "
                                   f"!= expected {plan.expected_verify_data.hex(' ').upper()}. "
                                   "Another device may already use this ID.")
                await self._check_old(outcome)
                return outcome
        outcome.state = "verified"
        outcome.message = f"Verified: the device answers at Unit ID {plan.new_id}."
        await self._check_old(outcome)
        if outcome.old_id_answers:
            outcome.notes.append(f"Unit {plan.current_id} ALSO still answers - the device may need a save/restart, "
                                 "or two devices are on the bus.")
        return outcome

    async def _check_old(self, outcome: IdChangeOutcome) -> None:
        if not self.plan.verify.check_old_id or self.plan.current_id == self.plan.new_id:
            return
        probe = await probe_unit(self.client, self.plan.current_id, self.plan.verify, attempts=1)
        outcome.old_id_answers = probe.responded

    async def _after_failure(self, outcome: IdChangeOutcome, wrote: bool) -> IdChangeOutcome:
        """After a failed/stopped step, tell the user where the device answers now."""
        if not wrote:
            outcome.notes.append("No configuration command was sent.")
            return outcome
        probe = await probe_unit(self.client, self.plan.new_id, self.plan.verify, attempts=1)
        outcome.new_id_answers = probe.responded
        if probe.responded:
            outcome.notes.append(f"However, Unit {self.plan.new_id} now answers: the change may have been applied "
                                 "(some devices reply from the new ID or not at all). Check before retrying.")
        await self._check_old(outcome)
        if outcome.old_id_answers:
            outcome.notes.append(f"Unit {self.plan.current_id} still answers.")
        return outcome

    async def _run_step(self, ps: PlannedStep) -> StepOutcome:
        if ps.kind == "delay":
            await asyncio.sleep(ps.delay_after)
            return StepOutcome(ps.index, ps.title, "waited", ps.description)
        request = ps.preview(self.plan.framing, mask=True)
        out = StepOutcome(ps.index, ps.title, "failed", "", request=request)
        expect_reply = ps.expect != "none"
        for attempt in range(1, ps.attempts + 1):
            out.attempts = attempt
            if ps.kind == "raw":
                result = await self.client.exchange(ps.frame, ps.timeout, masked=ps.frame_mask,
                                                    expect_reply=expect_reply)
            else:
                assert ps.unit is not None
                result = await self.client.transact(ps.unit, ps.pdu, ps.timeout, masked=ps.pdu_mask,
                                                    expect_reply=expect_reply)
            out.elapsed_ms = result.elapsed_ms
            out.response = result.response_hex(mask=True)
            ok, message = self._check(ps, result)
            out.message = message
            if ok:
                out.status = "sent" if result.status == STATUS_SENT else "ok"
                return out
            if result.status in ("link-error",) or result.status == mp.ModbusExceptionResponse.status:
                break  # a retry will not help
        return out

    @staticmethod
    def _check(ps: PlannedStep, r: TransactionResult) -> tuple[bool, str]:
        if r.status == STATUS_SENT:
            return True, r.message
        if r.status == "link-error":
            return False, f"link error: {r.message}"
        if ps.kind == "raw":
            if not r.response:
                return False, r.message
            if ps.check_crc and not check_crc16_modbus(r.response):
                return False, "reply CRC is invalid"
            if ps.expect == "pattern" and not match_pattern(ps.pattern, r.response):
                return False, f"reply does not match {ps.pattern}"
            return True, r.message
        # Modbus PDU step
        if ps.expect == "any":
            return (bool(r.response), r.message)
        if ps.expect == "pattern":
            if not r.response:
                return False, r.message
            return (True, "reply matches pattern") if match_pattern(ps.pattern, r.response) \
                else (False, f"reply does not match {ps.pattern}")
        if not r.ok:
            return False, r.message
        if ps.expected_data is not None:
            data = r.response_pdu[2:]
            if data != ps.expected_data:
                return False, f"read {data.hex(' ').upper()}, expected {ps.expected_data.hex(' ').upper()}"
        return True, r.message
