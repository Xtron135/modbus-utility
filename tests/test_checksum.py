"""CRC-16/MODBUS against published reference vectors."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modbus_utility.core.checksum import check_crc16_modbus, crc16_modbus, crc16_modbus_bytes  # noqa: E402


class Crc16Tests(unittest.TestCase):
    def test_check_value(self) -> None:
        # CRC-16/MODBUS catalogue check value for ASCII "123456789"
        self.assertEqual(crc16_modbus(b"123456789"), 0x4B37)

    def test_known_frames(self) -> None:
        # Read holding registers unit 1, address 0, count 10 -> CRC C5 CD (low byte first)
        self.assertEqual(crc16_modbus_bytes(bytes.fromhex("01030000000A")), bytes.fromhex("C5CD"))
        self.assertEqual(crc16_modbus_bytes(bytes.fromhex("110300 6B0003".replace(" ", ""))), bytes.fromhex("7687"))

    def test_check(self) -> None:
        self.assertTrue(check_crc16_modbus(bytes.fromhex("01030000000AC5CD")))
        self.assertFalse(check_crc16_modbus(bytes.fromhex("01030000000AC5CE")))
        self.assertFalse(check_crc16_modbus(b"\x01"))

    def test_empty(self) -> None:
        self.assertEqual(crc16_modbus(b""), 0xFFFF)


if __name__ == "__main__":
    unittest.main()
