"""Modbus master (client) over any Link, with RTU or TCP (MBAP) framing.

Each call returns a TransactionResult that always carries the raw request and
raw response bytes plus a precise status, so callers (quick test, scanner) can
tell "no answer" from "CRC error", "wrong unit", "Modbus exception" etc.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from . import modbus_protocol as mp
from .transport import Link, LinkError

STATUS_OK = "ok"
STATUS_TIMEOUT = "timeout"
STATUS_LINK_ERROR = "link-error"


@dataclass
class TransactionResult:
    unit: int
    function: int
    request: bytes
    response: bytes = b""
    elapsed_ms: float = 0.0
    status: str = STATUS_OK
    message: str = ""
    values: list[int] = field(default_factory=list)
    exception_code: int | None = None
    discarded: bytes = b""  # stale bytes found in the buffer before sending
    response_pdu: bytes = b""

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK

    @property
    def device_responded(self) -> bool:
        """True when a well-formed reply from the addressed unit arrived (incl. Modbus exceptions)."""
        return self.status in (STATUS_OK, mp.ModbusExceptionResponse.status)


class ModbusClient:
    def __init__(self, link: Link, framing: str, timeout: float, baudrate: int = 9600) -> None:
        if framing not in ("rtu", "tcp"):
            raise ValueError("framing must be 'rtu' or 'tcp'")
        self.link = link
        self.framing = framing
        self.timeout = timeout
        self.baudrate = baudrate
        self._lock = asyncio.Lock()
        self._tid = 0
        self._last_rx = 0.0

    def _next_tid(self) -> int:
        self._tid = (self._tid + 1) & 0xFFFF
        return self._tid

    async def read(self, unit: int, function: int, address: int, count: int,
                   timeout: float | None = None) -> TransactionResult:
        """Execute a read (FC 01-04). Never raises for device-side problems."""
        mp.validate_unit(unit, self.framing)
        pdu = mp.build_read_pdu(function, address, count)
        result = await self.transact(unit, pdu, timeout)
        if result.ok:
            try:
                result.values = mp.decode_read(mp.ModbusResponse(unit, function, result.response_pdu), count)
            except mp.ModbusProtocolError as exc:
                result.status, result.message = exc.status, str(exc)
        return result

    async def transact(self, unit: int, pdu: bytes, timeout: float | None = None) -> TransactionResult:
        timeout = self.timeout if timeout is None else timeout
        function = pdu[0]
        async with self._lock:
            if self.framing == "rtu":
                tid = 0
                request = mp.rtu_frame(unit, pdu)
                # Respect the 3.5-character bus silence since the last received byte.
                gap = mp.rtu_silent_interval(self.baudrate) - (time.monotonic() - self._last_rx)
                if gap > 0:
                    await asyncio.sleep(gap)
            else:
                tid = self._next_tid()
                request = mp.tcp_frame(tid, unit, pdu)
            result = TransactionResult(unit=unit, function=function, request=request)
            result.discarded = self.link.clear_input()
            start = time.perf_counter()
            try:
                await self.link.write(request)
                raw = await self._collect(timeout, tid)
            except LinkError as exc:
                result.status, result.message = STATUS_LINK_ERROR, str(exc)
                return result
            finally:
                result.elapsed_ms = (time.perf_counter() - start) * 1000
            self._last_rx = time.monotonic()
            result.response = raw
            if not raw:
                result.status, result.message = STATUS_TIMEOUT, f"no response within {timeout * 1000:.0f} ms"
                return result
            try:
                if self.framing == "rtu":
                    resp = mp.parse_rtu(raw, unit, function)
                else:
                    resp = mp.parse_tcp(raw, tid, unit, function)
                result.response_pdu = resp.pdu
                result.message = "OK"
            except mp.ModbusExceptionResponse as exc:
                result.status, result.message, result.exception_code = exc.status, str(exc), exc.code
            except mp.ModbusProtocolError as exc:
                result.status, result.message = exc.status, str(exc)
            return result

    async def _collect(self, timeout: float, tid: int) -> bytes:
        """Gather one response frame: stop on complete length, timeout or end-of-frame gap."""
        deadline = time.monotonic() + timeout
        buf = bytearray()
        # gap after which an RTU frame is considered finished (generous for USB adapters)
        frame_gap = max(0.02, 4 * mp.rtu_silent_interval(self.baudrate))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return bytes(buf)
            wait = remaining if not buf or self.framing == "tcp" else min(remaining, frame_gap)
            chunk = await self.link.read_some(wait)
            if not chunk:
                if buf and self.framing == "rtu":
                    return bytes(buf)  # silence after data: frame ended
                continue
            buf.extend(chunk)
            if self.framing == "rtu":
                need = mp.expected_rtu_length(buf)
            else:
                need = mp.expected_tcp_length(buf)
                # skip stale replies to older transactions
                while need is not None and len(buf) >= need and int.from_bytes(buf[0:2], "big") != tid:
                    del buf[:need]
                    need = mp.expected_tcp_length(buf)
            if need is not None and len(buf) >= need:
                return bytes(buf[:need])

