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
