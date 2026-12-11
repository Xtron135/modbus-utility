"""Checksums used by Modbus and vendor protocols."""

from __future__ import annotations


def _make_crc16_table() -> tuple[int, ...]:
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        table.append(crc)
    return tuple(table)


_CRC16_TABLE = _make_crc16_table()


def crc16_modbus(data: bytes) -> int:
    """CRC-16/MODBUS (poly 0xA001 reflected, init 0xFFFF). Returns the integer CRC.

    On the wire the CRC is sent LOW byte first: use :func:`crc16_modbus_bytes`.
    """
    crc = 0xFFFF
    for b in data:
        crc = (crc >> 8) ^ _CRC16_TABLE[(crc ^ b) & 0xFF]
    return crc


def crc16_modbus_bytes(data: bytes) -> bytes:
    """CRC-16/MODBUS as the two bytes appended to an RTU frame (little-endian)."""
    return crc16_modbus(data).to_bytes(2, "little")


def check_crc16_modbus(frame: bytes) -> bool:
    """True if the last two bytes of ``frame`` are a valid Modbus CRC of the rest."""
    return len(frame) >= 3 and crc16_modbus_bytes(frame[:-2]) == frame[-2:]


# --------------------------------------------------------------------------- vendor checksums
def _crc16_poly(data: bytes, poly: int, init: int) -> int:
    """Non-reflected CRC-16 (MSB first), e.g. CCITT-FALSE / XMODEM."""
    crc = init
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def crc8(data: bytes, poly: int = 0x07, init: int = 0x00) -> int:
    """CRC-8 (MSB first). Default poly 0x07 = CRC-8/SMBUS."""
    crc = init
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def lrc(data: bytes) -> int:
    """Modbus ASCII LRC: two's complement of the 8-bit sum."""
    return (-sum(data)) & 0xFF


#: name -> (function returning the checksum BYTES, description).
#: Only these predefined algorithms can be referenced by templates/profiles.
CHECKSUMS: dict[str, tuple] = {
    "crc16_modbus": (crc16_modbus_bytes, "CRC-16/MODBUS, low byte first (standard RTU)"),
    "crc16_modbus_be": (lambda d: crc16_modbus(d).to_bytes(2, "big"), "CRC-16/MODBUS, high byte first"),
    "crc16_ccitt": (lambda d: _crc16_poly(d, 0x1021, 0xFFFF).to_bytes(2, "big"),
                    "CRC-16/CCITT-FALSE (poly 1021, init FFFF), high byte first"),
    "crc16_xmodem": (lambda d: _crc16_poly(d, 0x1021, 0x0000).to_bytes(2, "big"),
                     "CRC-16/XMODEM (poly 1021, init 0000), high byte first"),
    "crc8": (lambda d: bytes([crc8(d)]), "CRC-8/SMBUS (poly 07, init 00)"),
    "sum8": (lambda d: bytes([sum(d) & 0xFF]), "8-bit sum of bytes"),
    "lrc": (lambda d: bytes([lrc(d)]), "LRC: two's complement of the 8-bit sum (Modbus ASCII)"),
    "xor8": (lambda d: bytes([_xor(d)]), "XOR of all bytes"),
    "sum16_be": (lambda d: (sum(d) & 0xFFFF).to_bytes(2, "big"), "16-bit sum, high byte first"),
    "sum16_le": (lambda d: (sum(d) & 0xFFFF).to_bytes(2, "little"), "16-bit sum, low byte first"),
}


def _xor(data: bytes) -> int:
    value = 0
    for b in data:
        value ^= b
    return value


def compute_checksum(name: str, data: bytes) -> bytes:
    try:
        func = CHECKSUMS[name][0]
    except KeyError:
        raise ValueError(f"unknown checksum '{name}' (known: {', '.join(CHECKSUMS)})") from None
    return func(bytes(data))
