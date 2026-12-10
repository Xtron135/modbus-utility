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
