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
STATUS_SENT = "sent"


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
    #: secret byte strings sent in this request (mask them wherever they are displayed)
    secrets: tuple[bytes, ...] = ()

    def response_hex(self, mask: bool = True) -> str:
        from .command_builder import masked_hex, secret_ranges

        return masked_hex(self.response, secret_ranges(self.response, self.secrets) if mask else ())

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

    async def transact(self, unit: int, pdu: bytes, timeout: float | None = None,
                       masked: tuple[tuple[int, int], ...] = (),
                       expect_reply: bool = True) -> TransactionResult:
        """Send one PDU framed for ``unit``. ``masked`` = secret byte ranges inside ``pdu``.

        ``expect_reply=False`` (e.g. RTU broadcast, unit 0) sends and returns at once
        with status ``sent``.
        """
        timeout = self.timeout if timeout is None else timeout
        function = pdu[0]
        header = 1 if self.framing == "rtu" else 7
        wire_mask = tuple((a + header, b + header) for a, b in masked)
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
            result.secrets = tuple(request[a:b] for a, b in wire_mask)
            result.discarded = self.link.clear_input()
            start = time.perf_counter()
            self.link.rx_secrets = result.secrets
            try:
                await self.link.write(request, masked=wire_mask)
                if not expect_reply:
                    result.status, result.message = STATUS_SENT, "sent (no reply expected)"
                    self._last_rx = time.monotonic()
                    return result
                raw = await self._collect(timeout, tid)
            except LinkError as exc:
                result.status, result.message = STATUS_LINK_ERROR, str(exc)
                return result
            finally:
                result.elapsed_ms = (time.perf_counter() - start) * 1000
                self.link.rx_secrets = ()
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

    async def exchange(self, frame: bytes, timeout: float | None = None,
                       masked: tuple[tuple[int, int], ...] = (),
                       expect_reply: bool = True) -> TransactionResult:
        """Send a complete, already framed packet (vendor command) and collect the reply as-is.

        Nothing is parsed: status is ``ok`` when any bytes came back, ``timeout``
        otherwise. On RTU the reply ends at the first inter-frame gap; on TCP
        at the MBAP length (or a gap if the reply is not MBAP).
        """
        timeout = self.timeout if timeout is None else timeout
        async with self._lock:
            if self.framing == "rtu":
                gap = mp.rtu_silent_interval(self.baudrate) - (time.monotonic() - self._last_rx)
                if gap > 0:
                    await asyncio.sleep(gap)
            result = TransactionResult(unit=frame[0] if frame else -1,
                                       function=frame[1] if len(frame) > 1 else -1, request=bytes(frame))
            result.secrets = tuple(bytes(frame[a:b]) for a, b in masked)
            result.discarded = self.link.clear_input()
            start = time.perf_counter()
            self.link.rx_secrets = result.secrets
            try:
                await self.link.write(frame, masked=masked)
                if not expect_reply:
                    result.status, result.message = STATUS_SENT, "sent (no reply expected)"
                    return result
                raw = await self._collect(timeout, None)
            except LinkError as exc:
                result.status, result.message = STATUS_LINK_ERROR, str(exc)
                return result
            finally:
                result.elapsed_ms = (time.perf_counter() - start) * 1000
                self._last_rx = time.monotonic()
                self.link.rx_secrets = ()
            result.response = raw
            if raw:
                result.message = f"{len(raw)} byte(s) received"
            else:
                result.status, result.message = STATUS_TIMEOUT, f"no response within {timeout * 1000:.0f} ms"
            return result

    async def _collect(self, timeout: float, tid: int | None) -> bytes:
        """Gather one response frame: stop on complete length, timeout or end-of-frame gap.

        ``tid=None`` = raw exchange: no Modbus length rules on RTU (gap only).
        """
        deadline = time.monotonic() + timeout
        buf = bytearray()
        # gap after which an RTU frame is considered finished (generous for USB adapters)
        frame_gap = max(0.02, 4 * mp.rtu_silent_interval(self.baudrate))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return bytes(buf)
            gap_mode = self.framing == "rtu" or (tid is None and not _looks_mbap(buf))
            wait = remaining if not buf or not gap_mode else min(remaining, frame_gap)
            chunk = await self.link.read_some(wait)
            if not chunk:
                if buf and gap_mode:
                    return bytes(buf)  # silence after data: frame ended
                continue
            buf.extend(chunk)
            if self.framing == "rtu":
                need = mp.expected_rtu_length(buf) if tid is not None else None
            elif tid is None:
                need = mp.expected_tcp_length(buf) if _looks_mbap(buf) else None
            else:
                need = mp.expected_tcp_length(buf)
                # skip stale replies to older transactions
                while need is not None and len(buf) >= need and int.from_bytes(buf[0:2], "big") != tid:
                    del buf[:need]
                    need = mp.expected_tcp_length(buf)
            if need is not None and len(buf) >= need:
                return bytes(buf[:need])



def _looks_mbap(buf: bytes) -> bool:
    """Protocol id 0 and a plausible length: treat as a Modbus TCP frame."""
    return len(buf) >= 6 and buf[2:4] == b"\x00\x00" and 2 <= int.from_bytes(buf[4:6], "big") <= 260
