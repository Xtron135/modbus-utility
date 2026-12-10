"""Raw terminal core: TX encoding, RX views, packet assembly, real serial/TCP raw links."""

from __future__ import annotations

import asyncio
import os
import struct
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from modbus_utility.core.data_decoder import (
    EncodeError,
    ascii_to_hex,
    ascii_view,
    decode,
    encode_tx,
    hex_to_ascii,
)
from modbus_utility.core.raw_session import RawSession
from modbus_utility.core.transport import TrafficRecord


class EncodeTests(unittest.TestCase):
    def test_formats(self) -> None:
        self.assertEqual(encode_tx("01 03 0a FF", "hex"), b"\x01\x03\x0a\xff")
        self.assertEqual(encode_tx("0x01,0x02", "hex"), b"\x01\x02")
        self.assertEqual(encode_tx("010A", "hex"), b"\x01\x0a")
        self.assertEqual(encode_tx("AT\\r\\x00", "ascii"), b"AT\r\x00")
        self.assertEqual(encode_tx("é", "utf8"), "é".encode())
        self.assertEqual(encode_tx("é", "ascii"), b"\xe9")  # Latin-1 byte
        self.assertEqual(encode_tx("1 3 255", "decimal"), b"\x01\x03\xff")
        self.assertEqual(encode_tx("00000001 1111_0000", "binary"), b"\x01\xf0")

    def test_line_endings(self) -> None:
        self.assertEqual(encode_tx("AT", "ascii", "crlf"), b"AT\r\n")
        self.assertEqual(encode_tx("01", "hex", "cr"), b"\x01\r")
        self.assertEqual(encode_tx("", "ascii", "lf"), b"\n")

    def test_errors(self) -> None:
        bad = [("0G", "hex"), ("123", "hex"), ("256", "decimal"), ("a", "decimal"), ("0101", "binary"),
               ("012", "binary"), ("\\q", "ascii"), ("\\xZZ", "ascii"), ("€", "ascii"), ("", "hex"), ("x", "nope")]
        for text, fmt in bad:
            with self.subTest(text=text, fmt=fmt):
                with self.assertRaises(EncodeError):
                    encode_tx(text, fmt)


class DecodeTests(unittest.TestCase):
    VALUE = bytes.fromhex("AABBCCDD")

    def test_text_views(self) -> None:
        data = b"Hi\r\n\x00\\"
        self.assertEqual(decode(data, "hex"), "48 69 0D 0A 00 5C")
        self.assertEqual(decode(data, "ascii"), "Hi\\r\\n\\x00\\\\")
        self.assertEqual(decode(data, "decimal"), "72 105 13 10 0 92")
        self.assertEqual(decode(b"\x01\xf0", "binary"), "00000001 11110000")
        self.assertEqual(decode("é\n".encode(), "utf8"), "é\\n")
        self.assertIn("�", decode(b"\xff", "utf8"))

    def test_integer_views_and_orders(self) -> None:
        self.assertEqual(decode(b"\xff\x01", "uint8"), "255 1")
        self.assertEqual(decode(b"\xff\x01", "int8"), "-1 1")
        self.assertEqual(decode(b"\x12\x34", "uint16"), "4660")
        self.assertEqual(decode(b"\x12\x34", "uint16", "little"), str(0x3412))
        self.assertEqual(decode(b"\xff\xfe", "int16"), "-2")
        cases = {("big", "normal"): 0xAABBCCDD, ("little", "swapped"): 0xDDCCBBAA,
                 ("little", "normal"): 0xBBAADDCC, ("big", "swapped"): 0xCCDDAABB}
        for (bo, wo), expected in cases.items():
            with self.subTest(bo=bo, wo=wo):
                self.assertEqual(decode(self.VALUE, "uint32", bo, wo), str(expected))
        self.assertEqual(decode(struct.pack(">i", -5), "int32"), "-5")

    def test_float_views(self) -> None:
        self.assertEqual(decode(struct.pack(">f", 1.5), "float32"), "1.5")
        self.assertEqual(decode(struct.pack("<f", 1.5), "float32", "little", "swapped"), "1.5")
        be = struct.pack(">f", -12.25)
        self.assertEqual(decode(be[2:] + be[:2], "float32", "big", "swapped"), "-12.25")  # CDAB
        self.assertEqual(decode(struct.pack(">d", 3.141592653589793), "float64"), "3.141593")
        d = struct.pack(">d", 2.5)
        words = [d[i:i + 2] for i in range(0, 8, 2)]
        self.assertEqual(decode(b"".join(reversed(words)), "float64", "big", "swapped"), "2.5")
        self.assertEqual(decode(b"\x7f\xc0\x00\x00", "float32"), "NaN")
        self.assertEqual(decode(b"\x7f\x80\x00\x00", "float32"), "inf")

    def test_partial_values_are_reported(self) -> None:
        self.assertEqual(decode(b"\x00\x01\x02", "uint16"), "1 (+1 byte: 02)")
        self.assertEqual(decode(b"\x01", "float32"), "(+1 byte: 01)")

    def test_views_do_not_change_bytes(self) -> None:
        data = bytes(range(256))
        for view in ("hex", "ascii", "utf8", "decimal", "binary", "uint8", "int16", "float32", "float64"):
            decode(data, view, "little", "swapped")
        self.assertEqual(data, bytes(range(256)))
        with self.assertRaises(ValueError):
            decode(data, "int128")
        with self.assertRaises(ValueError):
            decode(data, "hex", "middle")

    def test_converters(self) -> None:
        self.assertEqual(hex_to_ascii("48 69 0D"), "Hi\\r")
        self.assertEqual(ascii_to_hex("Hi\\r"), "48 69 0D")
        self.assertEqual(ascii_view(b"\x7f"), "\\x7F")


class SessionTests(unittest.TestCase):
    def rec(self, direction: str, data: bytes, ms: int) -> TrafficRecord:
        return TrafficRecord(datetime(2026, 1, 1) + timedelta(milliseconds=ms), direction, data)

    def test_rx_chunks_merge_within_gap(self) -> None:
        s = RawSession(rx_gap=0.05)
        s.add(self.rec("TX", b"\x01", 0))
        s.add(self.rec("RX", b"\x01\x02", 10))
        _, merged = s.add(self.rec("RX", b"\x03", 40))
        self.assertTrue(merged)
        s.add(self.rec("RX", b"\x04", 200))  # after the gap: new packet
        self.assertEqual([bytes(p.data) for p in s.packets], [b"\x01", b"\x01\x02\x03", b"\x04"])
        self.assertEqual((s.counters.tx_bytes, s.counters.rx_bytes, s.counters.tx_packets, s.counters.rx_packets),
                         (1, 4, 1, 2))
        self.assertEqual([p.seq for p in s.packets], [1, 2, 3])

    def test_buffer_limit_and_clear(self) -> None:
        s = RawSession(max_packets=10)
        for i in range(25):
            s.add(self.rec("TX", bytes([i]), i * 100))
        self.assertEqual(len(s.packets), 10)
        self.assertEqual(s.packets[0].data, bytearray([15]))
        self.assertEqual(s.counters.tx_packets, 25)
        s.set_limits(max_packets=20)
        self.assertEqual(s.packets.maxlen, 20)
        with self.assertRaises(ValueError):
            s.set_limits(max_packets=1)
        with self.assertRaises(ValueError):
            s.set_limits(rx_gap=10)
        s.clear()
        self.assertEqual(len(s.packets), 0)
        self.assertEqual(s.counters.tx_bytes, 0)

    def test_history(self) -> None:
        s = RawSession()
        for cmd in ("a", "b", "a", ""):
            s.remember(cmd)
        self.assertEqual(s.history, ["b", "a"])

    def test_masked_ranges_shift_on_merge(self) -> None:
        s = RawSession()
        s.add(TrafficRecord(datetime(2026, 1, 1), "RX", b"\x01\x02"))
        s.add(TrafficRecord(datetime(2026, 1, 1, 0, 0, 0, 1000), "RX", b"\x12\x34", "", ((0, 2),)))
        self.assertEqual(s.packets[0].masked, ((2, 4),))


class RawLinkTests(unittest.IsolatedAsyncioTestCase):
    """Raw bytes through the real link classes (pty serial cable and a TCP socket)."""

    @unittest.skipUnless(os.name == "posix", "pty")
    async def test_raw_serial_both_directions(self) -> None:
        from fakes import VirtualSerialCable
        import serial

        from modbus_utility.config.settings import SerialSettings
        from modbus_utility.core.raw_serial import SerialLink

        cable = VirtualSerialCable()
        far = serial.Serial(cable.port_b, 9600, timeout=0.5)
        link = SerialLink(SerialSettings(port=cable.port_a, baudrate=9600))
        session = RawSession(rx_gap=0.2)
        link.add_traffic_listener(session.add)
        await link.open()
        try:
            await link.write(encode_tx("AT\\r", "ascii"))
            self.assertEqual(far.read(3), b"AT\r")
            far.write(b"OK\r\n")
            far.write(bytes(range(200)))
            for _ in range(50):
                if session.counters.rx_bytes >= 204:
                    break
                await asyncio.sleep(0.02)
            rx = b"".join(bytes(p.data) for p in session.packets if p.direction == "RX")
            self.assertEqual(rx, b"OK\r\n" + bytes(range(200)))  # every byte preserved, in order
            self.assertEqual(session.counters.tx_bytes, 3)
        finally:
            await link.close()
            far.close()
            cable.close()

    async def test_raw_tcp_both_directions(self) -> None:
        from modbus_utility.config.settings import TcpSettings
        from modbus_utility.core.raw_tcp import TcpLink

        received = []
        writers = []

        async def handle(reader, writer):
            writers.append(writer)
            data = await reader.read(100)
            received.append(data)
            writer.write(b"\x02ACK\x03")
            await writer.drain()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        link = TcpLink(TcpSettings(host="127.0.0.1", port=port))
        session = RawSession()
        link.add_traffic_listener(session.add)
        await link.open()
        try:
            await link.write(encode_tx("1 2 3", "decimal"))
            for _ in range(50):
                if session.counters.rx_bytes >= 5:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(received, [b"\x01\x02\x03"])
            self.assertEqual(decode(bytes(session.packets[-1].data), "ascii"), "\\x02ACK\\x03")
        finally:
            await link.close()
            for w in writers:
                w.close()
            server.close()
            await asyncio.wait_for(server.wait_closed(), 5)


if __name__ == "__main__":
    unittest.main()
