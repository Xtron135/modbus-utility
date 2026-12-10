"""Modbus RTU / TCP framing and PDU encoding (no I/O).

Implemented here rather than through pymodbus' client so the application keeps
full control of the raw bytes: every transaction records the exact TX/RX
frames, CRC errors, garbage and wrong-unit replies are reported precisely
(needed by the scanner), and the same serial port handle can later carry
vendor-specific non-Modbus packets (Unit ID change procedures).
pymodbus is used as an independent reference server in the test suite.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

from .checksum import check_crc16_modbus, crc16_modbus_bytes


class FunctionCode(IntEnum):
    READ_COILS = 0x01
    READ_DISCRETE_INPUTS = 0x02
    READ_HOLDING_REGISTERS = 0x03
    READ_INPUT_REGISTERS = 0x04
    WRITE_SINGLE_COIL = 0x05
    WRITE_SINGLE_REGISTER = 0x06
    WRITE_MULTIPLE_COILS = 0x0F
    WRITE_MULTIPLE_REGISTERS = 0x10


READ_FUNCTIONS = {
    FunctionCode.READ_COILS: ("Read Coils", 2000),
    FunctionCode.READ_DISCRETE_INPUTS: ("Read Discrete Inputs", 2000),
    FunctionCode.READ_HOLDING_REGISTERS: ("Read Holding Registers", 125),
    FunctionCode.READ_INPUT_REGISTERS: ("Read Input Registers", 125),
}

EXCEPTION_NAMES = {
    0x01: "Illegal function",
    0x02: "Illegal data address",
    0x03: "Illegal data value",
    0x04: "Server device failure",
    0x05: "Acknowledge",
    0x06: "Server device busy",
    0x08: "Memory parity error",
    0x0A: "Gateway path unavailable",
    0x0B: "Gateway target device failed to respond",
}

RTU_UNIT_RANGE = (1, 247)
TCP_UNIT_RANGE = (0, 255)


# --------------------------------------------------------------------------- errors
class ModbusProtocolError(Exception):
    """Base class for a bad/unexpected response."""

    status = "invalid"


class CrcError(ModbusProtocolError):
    status = "crc-error"


class InvalidResponse(ModbusProtocolError):
    status = "invalid"


class UnitMismatch(ModbusProtocolError):
    status = "wrong-unit"


class ModbusExceptionResponse(ModbusProtocolError):
    """The device answered with a Modbus exception (it IS a confirmed response)."""

    status = "exception"

    def __init__(self, function: int, code: int) -> None:
        self.function = function
        self.code = code
        super().__init__(f"Modbus exception {code:02X}h ({EXCEPTION_NAMES.get(code, 'unknown')}) "
                         f"for function {function:02X}h")


# --------------------------------------------------------------------------- requests
def validate_unit(unit: int, framing: str) -> None:
    lo, hi = RTU_UNIT_RANGE if framing == "rtu" else TCP_UNIT_RANGE
    if not isinstance(unit, int) or not lo <= unit <= hi:
        raise ValueError(f"Unit ID must be {lo}-{hi} for Modbus {framing.upper()}")


def build_read_pdu(function: int, address: int, count: int) -> bytes:
    """PDU for function 01-04."""
    if function not in READ_FUNCTIONS:
        raise ValueError(f"unsupported read function {function}")
    limit = READ_FUNCTIONS[FunctionCode(function)][1]
    if not 0 <= address <= 0xFFFF:
        raise ValueError("address must be 0-65535")
    if not 1 <= count <= limit:
        raise ValueError(f"count must be 1-{limit} for function {function:02d}")
    if address + count > 0x10000:
        raise ValueError("address + count exceeds 65536")
    return struct.pack(">BHH", function, address, count)


# ----- Read Device Identification (FC 0x2B / MEI 0x0E) -----
DEVICE_ID_OBJECTS = {
    0x00: "VendorName",
    0x01: "ProductCode",
    0x02: "MajorMinorRevision",
    0x03: "VendorUrl",
    0x04: "ProductName",
    0x05: "ModelName",
    0x06: "UserApplicationName",
}


def build_device_id_pdu(read_code: int = 1, object_id: int = 0) -> bytes:
    """FC43/14 request. read_code 1 = basic, 2 = regular, 3 = extended, 4 = one object."""
    if read_code not in (1, 2, 3, 4) or not 0 <= object_id <= 255:
        raise ValueError("invalid device identification request")
    return bytes([0x2B, 0x0E, read_code, object_id])


def decode_device_id(pdu: bytes) -> dict[int, bytes]:
    """Objects of a FC43/14 response PDU (function byte included)."""
    if len(pdu) < 7 or pdu[0] != 0x2B or pdu[1] != 0x0E:
        raise InvalidResponse("not a device identification response")
    count = pdu[6]
    pos = 7
    objects: dict[int, bytes] = {}
    for _ in range(count):
        if pos + 2 > len(pdu):
            raise InvalidResponse("truncated device identification object list")
        obj_id, length = pdu[pos], pdu[pos + 1]
        value = pdu[pos + 2: pos + 2 + length]
        if len(value) != length:
            raise InvalidResponse("truncated device identification object")
        objects[obj_id] = value
        pos += 2 + length
    return objects


def format_device_id(objects: dict[int, bytes]) -> str:
    """'Vendor / Product / Rev' style summary, non-printable bytes escaped."""
    parts = []
    for obj_id in sorted(objects):
        text = objects[obj_id].decode("latin-1")
        text = "".join(ch if ch.isprintable() else f"\\x{ord(ch):02x}" for ch in text).strip()
        if text:
            parts.append(text)
    return " / ".join(parts)


def rtu_frame(unit: int, pdu: bytes) -> bytes:
    body = bytes([unit]) + pdu
    return body + crc16_modbus_bytes(body)


def tcp_frame(transaction_id: int, unit: int, pdu: bytes) -> bytes:
    return struct.pack(">HHHB", transaction_id & 0xFFFF, 0, len(pdu) + 1, unit) + pdu


# --------------------------------------------------------------------------- responses
def expected_rtu_length(buf: bytes) -> int | None:
    """Total RTU response length once enough header bytes arrived, else None.

    Returns None when the length cannot be known yet (or the function code is
    one whose length is not derivable); callers then rely on the inter-frame gap.
    """
    if len(buf) < 2:
        return None
    fc = buf[1]
    if fc & 0x80:
        return 5
    if fc in (1, 2, 3, 4, 0x0C, 0x11, 0x14, 0x15, 0x17):
        return 3 + buf[2] + 2 if len(buf) >= 3 else None
    if fc in (5, 6, 0x0F, 0x10):
        return 8
    if fc == 0x07:
        return 5
    return None


def expected_tcp_length(buf: bytes) -> int | None:
    if len(buf) < 6:
        return None
    return 6 + int.from_bytes(buf[4:6], "big")


@dataclass(frozen=True)
class ModbusResponse:
    unit: int
    function: int
    pdu: bytes  # function code + data


def parse_rtu(frame: bytes, unit: int, function: int) -> ModbusResponse:
    """Validate an RTU response frame. Raises a ModbusProtocolError subclass."""
    if len(frame) < 5:
        raise InvalidResponse(f"frame too short ({len(frame)} bytes)")
    if not check_crc16_modbus(frame):
        raise CrcError("CRC check failed")
    if frame[0] != unit:
        raise UnitMismatch(f"reply from unit {frame[0]}, expected {unit}")
    return _check_pdu(ModbusResponse(frame[0], frame[1], frame[1:-2]), function)


def parse_tcp(frame: bytes, transaction_id: int, unit: int, function: int) -> ModbusResponse:
    if len(frame) < 9:
        raise InvalidResponse(f"frame too short ({len(frame)} bytes)")
    tid, proto, length, rx_unit = struct.unpack(">HHHB", frame[:7])
    if proto != 0:
        raise InvalidResponse(f"protocol id {proto} is not Modbus (0)")
    if length != len(frame) - 6:
        raise InvalidResponse(f"MBAP length {length} does not match frame ({len(frame) - 6})")
    if tid != transaction_id & 0xFFFF:
        raise InvalidResponse(f"transaction id {tid}, expected {transaction_id & 0xFFFF}")
    if rx_unit != unit:
        raise UnitMismatch(f"reply from unit {rx_unit}, expected {unit}")
    return _check_pdu(ModbusResponse(rx_unit, frame[7], frame[7:]), function)


def _check_pdu(resp: ModbusResponse, function: int) -> ModbusResponse:
    if resp.function == function | 0x80:
        if len(resp.pdu) != 2:
            raise InvalidResponse("malformed exception response")
        raise ModbusExceptionResponse(function, resp.pdu[1])
    if resp.function != function:
        raise InvalidResponse(f"function {resp.function:02X}h in reply, expected {function:02X}h")
    return resp


def decode_read(resp: ModbusResponse, count: int) -> list[int]:
    """Values of a 01-04 response: bits (0/1) or 16-bit registers."""
    if len(resp.pdu) < 2 or resp.pdu[1] != len(resp.pdu) - 2:
        raise InvalidResponse("byte count does not match data length")
    data = resp.pdu[2:]
    if resp.function in (1, 2):
        if len(data) != (count + 7) // 8:
            raise InvalidResponse(f"{len(data)} data bytes for {count} bits")
        return [(data[i // 8] >> (i % 8)) & 1 for i in range(count)]
    if len(data) != 2 * count:
        raise InvalidResponse(f"{len(data)} data bytes for {count} registers")
    return list(struct.unpack(f">{count}H", data))


def char_time(baudrate: int, bits_per_char: int = 11) -> float:
    """Seconds per character on the wire (start + 8 data + parity/stop = 11 bits)."""
    return bits_per_char / max(baudrate, 1)


def rtu_silent_interval(baudrate: int) -> float:
    """3.5 character times; fixed 1.75 ms above 19200 baud (Modbus spec)."""
    return 0.00175 if baudrate > 19200 else 3.5 * char_time(baudrate)
