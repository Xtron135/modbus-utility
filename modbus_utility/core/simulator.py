"""Simulation / mock mode: virtual devices behind an in-process Link.

Start the app with ``--simulate`` (``run.sh --simulate``) to try every page
without hardware. All five modes then connect to a simulated bus instead of a
real port or socket:

* MODBUS RTU / MODBUS TCP - three virtual devices answer:

  ====  ===========  ==============================================================
  Unit  Name         Unit ID change procedure (matches profiles/examples)
  ====  ===========  ==============================================================
  1     SIM-METER    FC06 new ID to holding register 256 (applied at once)
  5     SIM-SECURE   FC06 password 0x1234 to register 512 (unlock), FC06 new ID to
                     513, FC06 1 to 514 (save) - applied after save
  17    SIM-VENDOR   vendor packet ``[ID] 41 "1234" [NEW_ID] [CRC16]``
  ====  ===========  ==============================================================

  Holding/input registers 0-1023 exist on every device (register 256 / 513
  read back the Unit ID); FC43/14 returns a device identification.
* RAW RS485 / RS232 / TCP - an echo device returns every packet unchanged.

The simulator only emulates protocol behaviour; it says nothing about real
devices' timing, wiring or vendor procedures.
"""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass, field, replace

from .checksum import check_crc16_modbus, crc16_modbus_bytes
from .transport import Link, LinkError

SIM_LATENCY = 0.008  # seconds between request and reply
REGISTER_COUNT = 1024


@dataclass
class SimDevice:
    unit: int
    name: str
    kind: str                      # meter | secure | vendor
    holding: dict[int, int] = field(default_factory=dict)
    unlocked: bool = False
    pending_id: int | None = None
    password: int = 0x1234
    vendor_password: bytes = b"1234"
    #: RTU only: the device only understands requests sent at this baud rate
    baudrate: int = 9600
    #: functions the device ignores completely (no reply, not even an exception)
    silent_functions: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        for addr in range(REGISTER_COUNT):
            self.holding.setdefault(addr, (self.unit * 100 + addr) & 0xFFFF if addr < 10 else 0)

    def read_register(self, addr: int) -> int:
        if self.kind == "meter" and addr == 256:
            return self.unit
        if self.kind == "secure" and addr == 513:
            return self.unit
        return self.holding[addr]


class SimBus:
    """Modbus request handler for the virtual devices (shared by RTU and TCP)."""

    def __init__(self) -> None:
        self.devices = [SimDevice(1, "SIM-METER", "meter"), SimDevice(5, "SIM-SECURE", "secure"),
                        SimDevice(17, "SIM-VENDOR", "vendor")]

    def find(self, unit: int) -> SimDevice | None:
        for dev in self.devices:
            if dev.unit == unit:
                return dev
        return None

    def handle(self, unit: int, pdu: bytes, baudrate: int | None = None) -> tuple[int, bytes] | None:
        """Process one request. Returns (reply unit, reply PDU) or None for no reply.

        ``baudrate`` (RTU): devices configured for another speed do not hear the request.
        """
        if not pdu:
            return None
        targets = [d for d in self.devices if (unit == 0 or d.unit == unit)
                   and (baudrate is None or d.baudrate == baudrate) and pdu[0] not in d.silent_functions]
        reply = None
        for dev in list(targets):
            result = self._device(dev, pdu)
            if unit != 0 and result is not None:
                reply = (unit, result)
        return reply  # broadcasts (unit 0) never answer

    def _device(self, dev: SimDevice, pdu: bytes) -> bytes | None:
        fc = pdu[0]

        def exc(code: int) -> bytes:
            return bytes([fc | 0x80, code])

        if fc in (3, 4) and len(pdu) == 5:
            addr, count = struct.unpack(">HH", pdu[1:5])
            if not 1 <= count <= 125:
                return exc(3)
            if addr + count > REGISTER_COUNT:
                return exc(2)
            values = [dev.read_register(a) for a in range(addr, addr + count)]
            return bytes([fc, count * 2]) + struct.pack(f">{count}H", *values)
        if fc in (1, 2) and len(pdu) == 5:
            addr, count = struct.unpack(">HH", pdu[1:5])
            if not 1 <= count <= 2000:
                return exc(3)
            if addr + count > REGISTER_COUNT:
                return exc(2)
            nbytes = (count + 7) // 8
            return bytes([fc, nbytes]) + bytes(nbytes)
        if fc == 6 and len(pdu) == 5:
            addr, value = struct.unpack(">HH", pdu[1:5])
            if addr >= REGISTER_COUNT:
                return exc(2)
            return self._write(dev, addr, value, pdu)
        if fc == 16 and len(pdu) >= 6:
            addr, count, nbytes = struct.unpack(">HHB", pdu[1:6])
            data = pdu[6:]
            if nbytes != len(data) or nbytes != count * 2 or not 1 <= count <= 123:
                return exc(3)
            if addr + count > REGISTER_COUNT:
                return exc(2)
            for i in range(count):
                reply = self._write(dev, addr + i, int.from_bytes(data[2 * i:2 * i + 2], "big"), pdu)
                if reply and reply[0] & 0x80:
                    return bytes([fc | 0x80, reply[1]])
            return pdu[:5]
        if fc == 0x2B and len(pdu) >= 4 and pdu[1] == 0x0E:
            objects = [b"ModbusUtility-Sim", dev.name.encode(), b"1.0"]
            body = bytes([0x2B, 0x0E, pdu[2], 0x01, 0x00, 0x00, len(objects)])
            for i, value in enumerate(objects):
                body += bytes([i, len(value)]) + value
            return body
        if fc == 0x41 and dev.kind == "vendor":
            if len(pdu) != 6:
                return bytes([0x41, 0x02])
            if pdu[1:5] != dev.vendor_password:
                return bytes([0x41, 0x01])  # vendor status 01 = wrong password
            new_id = pdu[5]
            if not 1 <= new_id <= 247:
                return bytes([0x41, 0x03])
            reply = bytes([0x41, 0x00, new_id])
            self._move(dev, new_id)
            return reply
        return exc(1)

    def _write(self, dev: SimDevice, addr: int, value: int, pdu: bytes) -> bytes:
        fc = pdu[0]
        if dev.kind == "meter" and addr == 256:
            if not 1 <= value <= 247:
                return bytes([fc | 0x80, 3])
            self._move(dev, value)
            return pdu[:5]
        if dev.kind == "secure" and addr in (512, 513, 514):
            if addr == 512:
                dev.unlocked = value == dev.password
                return pdu[:5] if dev.unlocked else bytes([fc | 0x80, 3])
            if not dev.unlocked:
                return bytes([fc | 0x80, 1])  # locked: refuse configuration
            if addr == 513:
                if not 1 <= value <= 247:
                    return bytes([fc | 0x80, 3])
                dev.pending_id = value
                return pdu[:5]
            if value == 1 and dev.pending_id is not None:
                self._move(dev, dev.pending_id)
                dev.pending_id, dev.unlocked = None, False
            return pdu[:5]
        dev.holding[addr] = value
        return pdu[:5]

    def _move(self, dev: SimDevice, new_id: int) -> None:
        dev.unit = new_id


def _rtu_length(buf: bytes) -> int | None:
    """Length of a complete RTU *request* at the start of buf (None = need more / unknown)."""
    if len(buf) < 2:
        return None
    fc = buf[1]
    if fc in (1, 2, 3, 4, 5, 6):
        return 8
    if fc in (15, 16):
        return 9 + buf[6] if len(buf) >= 7 else None
    if fc == 0x2B:
        return 7
    if fc == 0x41:
        return 9
    return None


class SimulatedLink(Link):
    """In-process Link to the simulated bus ('rtu', 'tcp') or an echo device ('echo')."""

    #: one bus per process so IDs changed in one connection persist for the session
    shared_bus: SimBus | None = None

    def __init__(self, kind: str, label: str = "", settings=None) -> None:
        super().__init__()
        if kind not in ("rtu", "tcp", "echo"):
            raise ValueError("kind must be rtu, tcp or echo")
        self.kind = kind
        self.label = label
        #: SerialSettings copy for serial kinds (the baud rate decides which devices hear us)
        self.settings = replace(settings) if settings is not None and hasattr(settings, "baudrate") else None
        if SimulatedLink.shared_bus is None:
            SimulatedLink.shared_bus = SimBus()
        self.bus = SimulatedLink.shared_bus
        self._pending = bytearray()
        self.notes = ["SIMULATION MODE - no real device is connected"]

    @property
    def description(self) -> str:
        what = {"rtu": "Modbus RTU bus", "tcp": "Modbus TCP server", "echo": "echo device"}[self.kind]
        label = self.settings.summary() if self.settings is not None else self.label
        return f"SIMULATED {what}" + (f" ({label})" if label else "")

    @property
    def baudrate(self) -> int | None:
        return self.settings.baudrate if self.settings is not None else None

    async def _set_baudrate_impl(self, baudrate: int) -> None:
        if self.settings is None:
            raise LinkError("this link has no baud rate")
        self.settings.baudrate = baudrate

    async def _open_impl(self) -> None:
        self._pending.clear()

    async def _close_impl(self) -> None:
        self._pending.clear()

    async def _write_impl(self, data: bytes) -> None:
        loop = asyncio.get_running_loop()
        if self.kind == "echo":
            loop.call_later(SIM_LATENCY, self._deliver, bytes(data))
            return
        self._pending.extend(data)
        for reply in self._process():
            loop.call_later(SIM_LATENCY, self._deliver, reply)

    def _deliver(self, data: bytes) -> None:
        if self.is_open:
            self._on_data(data)

    def _process(self) -> list[bytes]:
        replies = []
        buf = self._pending
        while buf:
            if self.kind == "tcp":
                if len(buf) < 7:
                    break
                length = int.from_bytes(buf[4:6], "big")
                if buf[2:4] != b"\x00\x00" or not 2 <= length <= 260:
                    buf.clear()  # not Modbus TCP: a real server would drop the connection or ignore it
                    break
                if len(buf) < 6 + length:
                    break
                frame = bytes(buf[:6 + length])
                del buf[:6 + length]
                result = self.bus.handle(frame[6], frame[7:])
                if result is not None:
                    unit, pdu = result
                    replies.append(frame[0:2] + struct.pack(">HHB", 0, len(pdu) + 1, unit) + pdu)
                continue
            need = _rtu_length(buf)
            if need is None:
                if len(buf) >= 2 and buf[1] not in (1, 2, 3, 4, 5, 6, 15, 16, 0x2B, 0x41):
                    need = len(buf)  # unknown function: take the whole write as one frame
                else:
                    break
            if len(buf) < need:
                break
            frame = bytes(buf[:need])
            del buf[:need]
            if not check_crc16_modbus(frame):
                continue  # devices ignore frames with a bad CRC
            result = self.bus.handle(frame[0], frame[1:-2], self.baudrate)
            if result is not None:
                unit, pdu = result
                body = bytes([unit]) + pdu
                replies.append(body + crc16_modbus_bytes(body))
        return replies


def reset_simulation() -> None:
    """Restore the virtual devices to their initial Unit IDs (tests, 'reset' action)."""
    SimulatedLink.shared_bus = SimBus()
