"""Test helpers: pymodbus reference servers and a virtual serial cable (POSIX)."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import threading
from contextlib import asynccontextmanager

logging.getLogger("pymodbus").setLevel(logging.CRITICAL)

HOLDING = [100 + i for i in range(20)]  # holding registers 0..19 on every simulated unit
UNITS = (1, 17, 247)


def free_tcp_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _silence_pymodbus_prints():
    """pymodbus 3.16 prints deprecation notices for the classic datastore via print()."""
    import contextlib
    import io

    return contextlib.redirect_stdout(io.StringIO())


def _context():
    from pymodbus.datastore import ModbusDeviceContext, ModbusSequentialDataBlock, ModbusServerContext

    with _silence_pymodbus_prints():
        return _build_context(ModbusDeviceContext, ModbusSequentialDataBlock, ModbusServerContext)


def _build_context(ModbusDeviceContext, ModbusSequentialDataBlock, ModbusServerContext):
    devices = {}
    for unit in UNITS:
        devices[unit] = ModbusDeviceContext(
            hr=ModbusSequentialDataBlock(1, list(HOLDING)),
            ir=ModbusSequentialDataBlock(1, [7] * 20),
            co=ModbusSequentialDataBlock(1, [True, False, True] + [False] * 17),
            di=ModbusSequentialDataBlock(1, [False] * 20),
        )
    return ModbusServerContext(devices=devices, single=False)


@asynccontextmanager
async def modbus_tcp_server():
    """Yield the port of a running pymodbus TCP server (units 1, 17, 247)."""
    from pymodbus.server import ModbusTcpServer

    port = free_tcp_port()
    server = ModbusTcpServer(_context(), address=("127.0.0.1", port), ignore_missing_devices=True)
    await server.serve_forever(background=True)
    try:
        yield port
    finally:
        await server.shutdown()


class VirtualSerialCable:
    """Two pseudo-terminals joined like a null-modem cable: bytes written to one
    end appear on the other. POSIX only (uses pty)."""

    def __init__(self) -> None:
        import tty

        self._m1, s1 = os.openpty()
        self._m2, s2 = os.openpty()
        for fd in (s1, s2):
            tty.setraw(fd)
        self.port_a = os.ttyname(s1)
        self.port_b = os.ttyname(s2)
        self._slaves = (s1, s2)
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._pump, args=(self._m1, self._m2), daemon=True),
            threading.Thread(target=self._pump, args=(self._m2, self._m1), daemon=True),
        ]
        for t in self._threads:
            t.start()

    def _pump(self, src: int, dst: int) -> None:
        import select

        while not self._stop.is_set():
            r, _, _ = select.select([src], [], [], 0.05)
            if not r:
                continue
            try:
                data = os.read(src, 4096)
            except OSError:
                continue
            if data:
                try:
                    os.write(dst, data)
                except OSError:
                    pass

    def close(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(1)
        for fd in (self._m1, self._m2, *self._slaves):
            try:
                os.close(fd)
            except OSError:
                pass


@asynccontextmanager
async def modbus_rtu_server(baudrate: int = 19200):
    """Yield (client_port, cable) with a pymodbus RTU server on the other end."""
    from pymodbus.server import ModbusSerialServer

    cable = VirtualSerialCable()
    server = ModbusSerialServer(_context(), port=cable.port_b, baudrate=baudrate, ignore_missing_devices=True)
    await server.serve_forever(background=True)
    await asyncio.sleep(0.2)
    try:
        yield cable.port_a, cable
    finally:
        await server.shutdown()
        cable.close()


class ScriptedSerialDevice:
    """A fake serial device on one end of a VirtualSerialCable.

    ``handler(request_bytes) -> bytes | None`` decides the reply (None = stay silent),
    which lets tests produce timeouts, CRC errors, garbage and wrong-unit replies.
    """

    def __init__(self, port: str, handler) -> None:
        import serial

        self.ser = serial.Serial(port, 19200, timeout=0.02)
        self.handler = handler
        self.requests: list[bytes] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        buf = bytearray()
        while not self._stop.is_set():
            chunk = self.ser.read(256)
            if chunk:
                buf.extend(chunk)
                continue
            if buf:  # inter-frame silence -> one request complete
                req = bytes(buf)
                buf.clear()
                self.requests.append(req)
                reply = self.handler(req)
                if reply:
                    self.ser.write(reply)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(1)
        self.ser.close()


# --------------------------------------------------------------------------- simple fake devices
def fake_pdu_reply(pdu: bytes, registers: int = 0x1234, device_id: dict[int, bytes] | None = None) -> bytes:
    """Answer a request PDU like a tiny Modbus device (all registers = ``registers``)."""
    import struct

    fc = pdu[0]
    if fc in (3, 4):
        _, _, count = struct.unpack(">BHH", pdu[:5])
        return bytes([fc, 2 * count]) + struct.pack(f">{count}H", *([registers] * count))
    if fc in (1, 2):
        _, _, count = struct.unpack(">BHH", pdu[:5])
        return bytes([fc, (count + 7) // 8]) + b"\x00" * ((count + 7) // 8)
    if fc == 0x2B and device_id is not None:
        body = b"".join(bytes([k, len(v)]) + v for k, v in sorted(device_id.items()))
        return bytes([0x2B, 0x0E, 0x01, 0x01, 0x00, 0x00, len(device_id)]) + body
    return bytes([fc | 0x80, 0x01])


@asynccontextmanager
async def fake_tcp_device(units=(1,), mode: str = "listed", device_id: dict[int, bytes] | None = None):
    """Minimal Modbus TCP server.

    mode "listed": answer only ``units``, stay silent otherwise.
    mode "all":    answer every Unit ID (typical TCP device ignoring the Unit ID).
    mode "gateway": answer ``units``, exception 0B for others.
    """
    import struct

    writers = set()

    async def handle(reader, writer):
        writers.add(writer)
        try:
            while True:
                header = await reader.readexactly(7)
                tid, _proto, length, unit = struct.unpack(">HHHB", header)
                pdu = await reader.readexactly(length - 1)
                if mode == "all" or unit in units:
                    reply = fake_pdu_reply(pdu, device_id=device_id)
                elif mode == "gateway":
                    reply = bytes([pdu[0] | 0x80, 0x0B])
                else:
                    continue
                writer.write(struct.pack(">HHHB", tid, 0, len(reply) + 1, unit) + reply)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writers.discard(writer)
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()
        for w in list(writers):  # Python 3.12+: wait_closed() waits for open client connections
            w.close()
        await asyncio.wait_for(server.wait_closed(), 5)


def rtu_device_handler(units, device_id=None, crc_error_units=()):
    """Handler for ScriptedSerialDevice: a bus with the given unit IDs."""
    from modbus_utility.core.checksum import check_crc16_modbus, crc16_modbus_bytes

    def handler(req: bytes):
        if not check_crc16_modbus(req) or req[0] not in units and req[0] not in crc_error_units:
            return None
        body = bytes([req[0]]) + fake_pdu_reply(req[1:-2], device_id=device_id)
        frame = body + crc16_modbus_bytes(body)
        if req[0] in crc_error_units:
            frame = frame[:-1] + bytes([frame[-1] ^ 0xFF])
        return frame

    return handler
