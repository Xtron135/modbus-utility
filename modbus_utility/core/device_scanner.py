"""Modbus Unit ID scanner (RTU and TCP, single or multiple hosts).

Read-only: it sends only read requests (FC 01-04, optionally FC 43/14).

Classification of each Unit ID
------------------------------
* ``responding``   valid reply                                  -> confirmed
* ``exception``    Modbus exception reply (device exists)       -> confirmed
* ``unverified``   bytes came back but could not be trusted (CRC error, wrong unit,
                   malformed) or a hit could not be repeated (thorough strategy)
* ``no-response``  nothing within timeout after all attempts
* ``error``        the link failed (port/socket error, host unreachable)

Automatic sweep
---------------
``build_steps`` turns the settings into an ordered list of (baud rate, function)
combinations. The first step is the configured baud rate (9600 by default) with
the configured function (FC03 by default), then every other combination: the
read functions (FC03, FC04, FC01, FC02) at every baud rate in ``AUTO_BAUDRATES``.
The sweep does NOT stop when a device is found - a bus can hold several devices
at different Unit IDs (and even baud rates); the user stops it when satisfied.
A Unit ID already confirmed at a baud rate is not asked again at that baud rate
(it answered; another function would only find the same device).
Baud rates only apply to Modbus RTU; Modbus TCP sweeps the functions only.
Parity / data / stop bits are never changed.

A confirmed Unit ID is not proof of one unique physical device: gateways and
many TCP devices answer on every Unit ID, and two devices may share an ID on a
bus. The scanner adds notes when its results suggest such cases.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Iterable

from ..config.settings import ScanSettings, TcpSettings
from . import modbus_protocol as mp
from .modbus_client import STATUS_LINK_ERROR, STATUS_TIMEOUT, ModbusClient, TransactionResult
from .raw_tcp import TcpLink
from .transport import LinkError

RESPONDING = "responding"
EXCEPTION = "exception"
UNVERIFIED = "unverified"
NO_RESPONSE = "no-response"
ERROR = "error"
CONFIRMED_STATES = (RESPONDING, EXCEPTION)

#: baud rates tried by the automatic sweep (after the configured one), in this order
AUTO_BAUDRATES = (9600, 4800, 19200, 115200)
#: read functions tried by the automatic sweep (after the configured one), in this order
AUTO_FUNCTIONS = (3, 4, 1, 2)
#: Unit IDs scanned when the range is not limited
FULL_RANGE = mp.RTU_UNIT_RANGE


@dataclass(frozen=True)
class ScanStep:
    """One (baud rate, function) combination. ``baudrate`` None = keep the link as it is."""

    baudrate: int | None
    function: int

    def label(self) -> str:
        return (f"{self.baudrate} baud, " if self.baudrate else "") + f"FC{self.function:02d}"


def _unique(values: Iterable) -> list:
    out: list = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


def build_steps(settings: ScanSettings, framing: str, baudrate: int | None = None,
                baudrates: Iterable[int] = AUTO_BAUDRATES,
                functions: Iterable[int] = AUTO_FUNCTIONS) -> list[ScanStep]:
    """Ordered scan steps: configured baud + function first, then (auto sweep) every other combination.

    The order is function-major (all baud rates with FC03, then all with FC04 ...)
    because the function the device supports is usually FC03 and a wrong baud rate
    is the more common reason for "nothing answers".
    """
    rtu = framing == "rtu" and baudrate is not None
    first = ScanStep(baudrate if rtu else None, settings.function)
    if not settings.auto_sweep:
        return [first]
    bauds = _unique([baudrate, *baudrates]) if rtu else [None]
    steps = [first]
    for fc in _unique([settings.function, *functions]):
        for baud in bauds:
            step = ScanStep(baud, fc)
            if step not in steps:
                steps.append(step)
    return steps


@dataclass
class ScanResult:
    host: str
    unit: int
    status: str
    attempts: int
    elapsed_ms: float | None
    function: int
    details: str = ""
    error: str = ""
    baudrate: int | None = None  # RTU baud rate the request was sent at
    device_info: str = ""
    request: bytes = b""
    response: bytes = b""
    signature: bytes = b""  # reply PDU, used to spot "one device answering every ID"

    @property
    def confirmed(self) -> bool:
        return self.status in CONFIRMED_STATES


@dataclass
class ScanSummary:
    total: int = 0
    done: int = 0
    confirmed: int = 0
    unverified: int = 0
    no_response: int = 0
    errors: int = 0
    stopped: bool = False
    duration_s: float = 0.0
    notes: list[str] = field(default_factory=list)
    steps_total: int = 1
    steps_done: int = 0
    step: str = ""        # label of the combination being scanned
    found_steps: list[str] = field(default_factory=list)  # combinations that confirmed devices
    tried: list[str] = field(default_factory=list)  # labels of every combination scanned


ResultCallback = Callable[[ScanResult], None]
ProgressCallback = Callable[[ScanSummary], None]
BaudSetter = Callable[[int], Awaitable[None]]


def unit_range(settings: ScanSettings, framing: str) -> range:
    """Unit IDs to scan: every ID (1-247) unless the range is limited (RTU 1-247, TCP 0-255)."""
    if not settings.limit_range:
        return range(FULL_RANGE[0], FULL_RANGE[1] + 1)
    lo, hi = mp.RTU_UNIT_RANGE if framing == "rtu" else mp.TCP_UNIT_RANGE
    if settings.start_unit < lo or settings.end_unit > hi:
        raise ValueError(f"Unit IDs for Modbus {framing.upper()} must be {lo}-{hi}")
    return range(settings.start_unit, settings.end_unit + 1)


def estimate_seconds(settings: ScanSettings, units: int, hosts: int = 1, steps: int = 1) -> tuple[float, float]:
    """(best case, worst case) duration: everyone answers fast at the first step / nobody answers at all."""
    attempts = 1 if settings.strategy == "quick" else 1 + settings.retries
    per_unit_worst = attempts * (settings.timeout + settings.delay)
    return units * hosts * settings.delay, units * hosts * steps * per_unit_worst


class DeviceScanner:
    def __init__(self, settings: ScanSettings,
                 on_result: ResultCallback | None = None,
                 on_progress: ProgressCallback | None = None) -> None:
        errors = settings.validate()
        if errors:
            raise ValueError("; ".join(errors))
        self.settings = settings
        self.on_result = on_result or (lambda r: None)
        self.on_progress = on_progress or (lambda s: None)
        self.on_step: Callable[[ScanSummary], None] = lambda s: None
        self.summary = ScanSummary()
        self.results: list[ScanResult] = []
        self._stop = asyncio.Event()
        self._function = settings.function
        self._baudrate: int | None = None

    # ------------------------------------------------------------------ control
    def stop(self) -> None:
        """Request a stop; the scan ends after the request in flight."""
        self._stop.set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    # ------------------------------------------------------------------ entry points
    async def scan_client(self, client: ModbusClient, host: str = "",
                          steps: list[ScanStep] | None = None,
                          set_baudrate: BaudSetter | None = None) -> ScanSummary:
        """Scan the Unit IDs through an already connected client.

        ``steps`` (see build_steps) are tried in order until one confirms a device;
        ``set_baudrate`` switches the open serial link to another baud rate.
        Default: one step with the configured function at the current baud rate.
        """
        units = unit_range(self.settings, client.framing)
        steps = steps or [ScanStep(None, self.settings.function)]
        self._begin(len(units) * len(steps), len(steps))
        try:
            await self._sweep(client, host, units, steps, set_baudrate)
            if not self._stop.is_set():
                self.summary.total = self.summary.done  # link failure: later steps were not possible
        finally:
            self._finish()
        return self.summary

    async def scan_hosts(self, hosts: list[str], tcp: TcpSettings,
                         connect: Callable[[TcpSettings], Awaitable[TcpLink]] | None = None) -> ScanSummary:
        """Modbus TCP: open a connection to each host in turn and scan its Unit IDs."""
        units = unit_range(self.settings, "tcp")
        steps = build_steps(self.settings, "tcp")
        self._begin(len(units) * len(hosts) * len(steps), len(steps))
        connect = connect or _open_tcp
        try:
            for host in hosts:
                if self._stop.is_set():
                    break
                settings = TcpSettings(host=host, port=tcp.port, connect_timeout=tcp.connect_timeout,
                                       receive_timeout=tcp.receive_timeout)
                try:
                    link = await connect(settings)
                except LinkError as exc:
                    self._record(ScanResult(host, -1, ERROR, 1, None, self.settings.function,
                                            error=str(exc), details="host not reachable - IDs skipped"),
                                 counts_units=len(units))
                    self.summary.total -= len(units) * (len(steps) - 1)  # no sweep without a connection
                    self.on_progress(self.summary)
                    continue
                try:
                    client = ModbusClient(link, "tcp", self.settings.timeout)
                    done_before = self.summary.done
                    await self._sweep(client, settings.summary(), units, steps, None)
                    # a host whose link failed skips its remaining steps: keep the bar honest
                    skipped = len(units) * len(steps) - (self.summary.done - done_before)
                    if skipped > 0 and not self._stop.is_set():
                        self.summary.total -= skipped
                        self.on_progress(self.summary)
                finally:
                    await link.close()
        finally:
            self._finish()
        return self.summary

    # ------------------------------------------------------------------ internals
    def _begin(self, total: int, steps: int = 1) -> None:
        self._stop.clear()
        self.results = []
        self.summary = ScanSummary(total=total, steps_total=steps)
        self._t0 = time.monotonic()
        self.on_progress(self.summary)

    async def _sweep(self, client: ModbusClient, host: str, units: range, steps: list[ScanStep],
                     set_baudrate: BaudSetter | None) -> None:
        """Scan ``units`` once per step (all steps, until stopped or the link fails)."""
        s = self.summary
        known: set[tuple[int | None, int]] = set()  # (baud rate, unit) already confirmed
        for index, step in enumerate(steps):
            if self._stop.is_set():
                return
            if step.baudrate is not None and step.baudrate != client.baudrate:
                if set_baudrate is None:
                    raise ValueError("a baud rate step needs set_baudrate")
                try:
                    await set_baudrate(step.baudrate)
                except LinkError as exc:
                    self._record(ScanResult(host, -1, ERROR, 0, None, step.function, baudrate=step.baudrate,
                                            error=f"cannot switch to {step.baudrate} baud: {exc}",
                                            details="sweep aborted"),
                                 counts_units=len(units) * (len(steps) - index))
                    return
            self._function = step.function
            self._baudrate = client.baudrate if client.framing == "rtu" else None
            s.step = ScanStep(self._baudrate, step.function).label()
            s.steps_done = index
            self.on_step(s)
            confirmed_before, done_before = s.confirmed, s.done
            ok = await self._scan_units(client, host, units,
                                        skip={u for b, u in known if b == self._baudrate})
            if self._stop.is_set() and s.done - done_before < len(units):
                s.tried.append(f"{s.step} (stopped)")
                return
            s.tried.append(s.step)
            s.steps_done = index + 1
            if not ok:
                return
            if s.confirmed > confirmed_before:
                s.found_steps.append(s.step)
            known.update((r.baudrate, r.unit) for r in self.results
                         if r.confirmed and r.host == host and r.unit >= 0)

    def _finish(self) -> None:
        self.summary.stopped = self._stop.is_set() and self.summary.done < self.summary.total
        self.summary.duration_s = time.monotonic() - self._t0
        self.summary.notes = analyse(self.results)
        self.on_progress(self.summary)

    def _record(self, result: ScanResult, counts_units: int = 1) -> None:
        self.results.append(result)
        s = self.summary
        s.done += counts_units
        if result.confirmed:
            s.confirmed += 1
        elif result.status == UNVERIFIED:
            s.unverified += 1
        elif result.status == NO_RESPONSE:
            s.no_response += 1
        else:
            s.errors += 1
        self.on_result(result)
        self.on_progress(s)

    async def _scan_units(self, client: ModbusClient, host: str, units: range,
                          skip: set[int] | frozenset[int] = frozenset()) -> bool:
        """Scan one step. Returns False when the link failed (nothing more can be scanned)."""
        cfg = self.settings
        for index, unit in enumerate(units):
            if self._stop.is_set():
                return True
            if unit in skip:  # already confirmed at this baud rate in an earlier step
                self.summary.done += 1
                continue
            result = await self._probe(client, host, unit)
            self._record(result)
            if result.status == ERROR:
                # the link is gone - remaining IDs (and steps) of this target cannot be scanned
                remaining = len(units) - index - 1
                if remaining:
                    self._record(ScanResult(host, -1, ERROR, 0, None, self._function, baudrate=self._baudrate,
                                            error=result.error, details=f"{remaining} remaining requests skipped"),
                                 counts_units=remaining)
                return False
            if cfg.delay:
                await asyncio.sleep(cfg.delay)
        return True

    async def _probe(self, client: ModbusClient, host: str, unit: int) -> ScanResult:
        cfg = self.settings
        max_attempts = 1 if cfg.strategy == "quick" else 1 + cfg.retries
        last: TransactionResult | None = None
        attempts = 0
        for attempts in range(1, max_attempts + 1):
            last = await client.read(unit, self._function, cfg.address, cfg.count, timeout=cfg.timeout)
            if last.status == STATUS_LINK_ERROR:
                break
            if last.device_responded and last.exception_code not in (0x0A, 0x0B):
                break
            if self._stop.is_set():
                break
            if attempts < max_attempts and cfg.delay:
                await asyncio.sleep(cfg.delay)
        assert last is not None
        result = self._classify(host, unit, last, attempts)

        if result.confirmed and cfg.strategy == "thorough" and not self._stop.is_set():
            again = await client.read(unit, self._function, cfg.address, cfg.count, timeout=cfg.timeout)
            result.attempts += 1
            if not again.device_responded:
                result.status = UNVERIFIED
                result.error = f"first reply OK, confirmation request: {again.status} {again.message}".strip()
        if result.confirmed and cfg.read_device_id and not self._stop.is_set():
            result.device_info = await self._device_id(client, unit)
        return result

    def _classify(self, host: str, unit: int, r: TransactionResult, attempts: int) -> ScanResult:
        function = self._function
        res = ScanResult(host, unit, NO_RESPONSE, attempts, None, function, baudrate=self._baudrate,
                         request=r.request, response=r.response)
        if r.ok:
            res.status = RESPONDING
            res.elapsed_ms = r.elapsed_ms
            res.details = _preview(function, r.values)
            res.signature = r.response_pdu
        elif r.status == mp.ModbusExceptionResponse.status and r.exception_code in (0x0A, 0x0B):
            # A gateway answered on behalf of a serial device that is absent / silent.
            res.elapsed_ms = r.elapsed_ms
            res.error = f"gateway exception {r.exception_code:02X}h: {mp.EXCEPTION_NAMES[r.exception_code]}"
        elif r.status == mp.ModbusExceptionResponse.status:
            res.status = EXCEPTION
            res.elapsed_ms = r.elapsed_ms
            res.details = f"exception {r.exception_code:02X}h {mp.EXCEPTION_NAMES.get(r.exception_code or 0, '')}"
            res.signature = bytes([function | 0x80, r.exception_code or 0])
        elif r.status == STATUS_TIMEOUT:
            res.error = "timeout"
        elif r.status == STATUS_LINK_ERROR:
            res.status = ERROR
            res.error = r.message
        else:  # crc-error, wrong-unit, invalid
            res.status = UNVERIFIED
            res.elapsed_ms = r.elapsed_ms
            res.error = f"{r.status}: {r.message}"
            res.details = f"raw: {r.response.hex(' ').upper()[:47]}"
        return res

    async def _device_id(self, client: ModbusClient, unit: int) -> str:
        r = await client.transact(unit, mp.build_device_id_pdu(1, 0), timeout=self.settings.timeout)
        if r.ok:
            try:
                return mp.format_device_id(mp.decode_device_id(r.response_pdu)) or "(empty)"
            except mp.ModbusProtocolError as exc:
                return f"(invalid FC43 reply: {exc})"
        if r.status == mp.ModbusExceptionResponse.status:
            return "(FC43 not supported)"
        return f"(FC43 {r.status})"


def _preview(function: int, values: list[int]) -> str:
    if function in (1, 2):
        text = "".join(str(v) for v in values[:32])
        return f"bits {text}{'…' if len(values) > 32 else ''}"
    shown = ", ".join(str(v) for v in values[:8])
    return f"regs {shown}{' …' if len(values) > 8 else ''}"


def analyse(results: list[ScanResult]) -> list[str]:
    """Warnings derived from the result set (duplicate devices, gateways, collisions)."""
    notes: list[str] = []
    by_host: dict[tuple, list[ScanResult]] = {}
    for r in results:
        if r.unit >= 0:
            by_host.setdefault((r.host, r.baudrate, r.function), []).append(r)
    multi = len({(b, f) for _, b, f in by_host}) > 1
    for (host, baud, function), rows in by_host.items():
        parts = [host] if host else []
        if multi:
            parts.append(ScanStep(baud, function).label())
        label = f"{' '.join(parts)}: " if parts else ""
        confirmed = [r for r in rows if r.confirmed]
        if len(confirmed) >= 5 and len(confirmed) >= 0.9 * len(rows):
            same = len({r.signature for r in confirmed}) == 1
            notes.append(
                f"{label}{len(confirmed)} of {len(rows)} Unit IDs answered"
                + (" with identical data" if same else "")
                + " - this is usually ONE device (or a gateway) that ignores the Unit ID, not many devices."
            )
        unverified = [r.unit for r in rows if r.status == UNVERIFIED]
        if unverified:
            notes.append(
                f"{label}unverified replies at ID(s) {', '.join(map(str, unverified[:20]))}"
                f"{' …' if len(unverified) > 20 else ''}: CRC/garbled data usually means wrong serial "
                "settings, noise/termination problems, or two devices sharing the same ID."
            )
        gateway = [r.unit for r in rows if r.error.startswith("gateway exception")]
        if gateway:
            notes.append(f"{label}a gateway answered with exception 0Ah/0Bh for {len(gateway)} ID(s): the gateway "
                         "is reachable but no serial device replied at those IDs (counted as no response).")
    return notes


async def _open_tcp(settings: TcpSettings) -> TcpLink:
    link = TcpLink(settings)
    await link.open()
    return link
