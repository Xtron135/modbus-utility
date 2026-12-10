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

A confirmed Unit ID is not proof of one unique physical device: gateways and
many TCP devices answer on every Unit ID, and two devices may share an ID on a
bus. The scanner adds notes when its results suggest such cases.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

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


ResultCallback = Callable[[ScanResult], None]
ProgressCallback = Callable[[ScanSummary], None]


def unit_range(settings: ScanSettings, framing: str) -> range:
    """Validated Unit ID range for the framing (RTU 1-247, TCP 0-255)."""
    lo, hi = mp.RTU_UNIT_RANGE if framing == "rtu" else mp.TCP_UNIT_RANGE
    if settings.start_unit < lo or settings.end_unit > hi:
        raise ValueError(f"Unit IDs for Modbus {framing.upper()} must be {lo}-{hi}")
    return range(settings.start_unit, settings.end_unit + 1)


def estimate_seconds(settings: ScanSettings, units: int, hosts: int = 1) -> tuple[float, float]:
    """(best case, worst case) duration: everyone answers fast / nobody answers."""
    attempts = 1 if settings.strategy == "quick" else 1 + settings.retries
    per_unit_worst = attempts * (settings.timeout + settings.delay)
    return units * hosts * settings.delay, units * hosts * per_unit_worst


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
        self.summary = ScanSummary()
        self.results: list[ScanResult] = []
        self._stop = asyncio.Event()

    # ------------------------------------------------------------------ control
    def stop(self) -> None:
        """Request a stop; the scan ends after the request in flight."""
        self._stop.set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    # ------------------------------------------------------------------ entry points
    async def scan_client(self, client: ModbusClient, host: str = "") -> ScanSummary:
        """Scan the configured Unit ID range through an already connected client."""
        units = unit_range(self.settings, client.framing)
        self._begin(len(units))
        try:
            await self._scan_units(client, host, units)
        finally:
            self._finish()
        return self.summary

    async def scan_hosts(self, hosts: list[str], tcp: TcpSettings,
                         connect: Callable[[TcpSettings], Awaitable[TcpLink]] | None = None) -> ScanSummary:
        """Modbus TCP: open a connection to each host in turn and scan its Unit IDs."""
        units = unit_range(self.settings, "tcp")
        self._begin(len(units) * len(hosts))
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
                    continue
                try:
                    client = ModbusClient(link, "tcp", self.settings.timeout)
                    await self._scan_units(client, settings.summary(), units)
                finally:
                    await link.close()
        finally:
            self._finish()
        return self.summary

    # ------------------------------------------------------------------ internals
    def _begin(self, total: int) -> None:
        self._stop.clear()
        self.results = []
        self.summary = ScanSummary(total=total)
        self._t0 = time.monotonic()
        self.on_progress(self.summary)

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

    async def _scan_units(self, client: ModbusClient, host: str, units: range) -> None:
        cfg = self.settings
        for index, unit in enumerate(units):
            if self._stop.is_set():
                return
            result = await self._probe(client, host, unit)
            self._record(result)
            if result.status == ERROR:
                # the link is gone - remaining IDs of this target cannot be scanned
                remaining = len(units) - index - 1
                if remaining:
                    self._record(ScanResult(host, -1, ERROR, 0, None, cfg.function,
                                            error=result.error, details=f"{remaining} remaining IDs skipped"),
                                 counts_units=remaining)
                return
            if cfg.delay:
                await asyncio.sleep(cfg.delay)

    async def _probe(self, client: ModbusClient, host: str, unit: int) -> ScanResult:
        cfg = self.settings
        max_attempts = 1 if cfg.strategy == "quick" else 1 + cfg.retries
        last: TransactionResult | None = None
        attempts = 0
        for attempts in range(1, max_attempts + 1):
            last = await client.read(unit, cfg.function, cfg.address, cfg.count, timeout=cfg.timeout)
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
            again = await client.read(unit, cfg.function, cfg.address, cfg.count, timeout=cfg.timeout)
            result.attempts += 1
            if not again.device_responded:
                result.status = UNVERIFIED
                result.error = f"first reply OK, confirmation request: {again.status} {again.message}".strip()
        if result.confirmed and cfg.read_device_id and not self._stop.is_set():
            result.device_info = await self._device_id(client, unit)
        return result

    def _classify(self, host: str, unit: int, r: TransactionResult, attempts: int) -> ScanResult:
        cfg = self.settings
        res = ScanResult(host, unit, NO_RESPONSE, attempts, None, cfg.function,
                         request=r.request, response=r.response)
        if r.ok:
            res.status = RESPONDING
            res.elapsed_ms = r.elapsed_ms
            res.details = _preview(cfg.function, r.values)
            res.signature = r.response_pdu
        elif r.status == mp.ModbusExceptionResponse.status and r.exception_code in (0x0A, 0x0B):
            # A gateway answered on behalf of a serial device that is absent / silent.
            res.elapsed_ms = r.elapsed_ms
            res.error = f"gateway exception {r.exception_code:02X}h: {mp.EXCEPTION_NAMES[r.exception_code]}"
        elif r.status == mp.ModbusExceptionResponse.status:
            res.status = EXCEPTION
            res.elapsed_ms = r.elapsed_ms
            res.details = f"exception {r.exception_code:02X}h {mp.EXCEPTION_NAMES.get(r.exception_code or 0, '')}"
            res.signature = bytes([cfg.function | 0x80, r.exception_code or 0])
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
    by_host: dict[str, list[ScanResult]] = {}
    for r in results:
        if r.unit >= 0:
            by_host.setdefault(r.host, []).append(r)
    for host, rows in by_host.items():
        label = f"{host}: " if host else ""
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
