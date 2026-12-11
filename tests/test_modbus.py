"""Modbus framing + client tests.

The client is checked against pymodbus' server (an independent implementation)
over real TCP sockets and over a virtual serial cable (POSIX ptys), and against
scripted faulty devices for timeouts, CRC errors, wrong-unit and garbage replies.
"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from modbus_utility.core import modbus_protocol as mp  # noqa: E402
from modbus_utility.core.checksum import crc16_modbus_bytes  # noqa: E402

try:
    import pymodbus  # noqa: F401
    import serial  # noqa: F401

    HAVE_DEPS = True
except ImportError:  # pragma: no cover
    HAVE_DEPS = False


class ProtocolTests(unittest.TestCase):
    def test_build_rtu_and_tcp(self) -> None:
        pdu = mp.build_read_pdu(3, 0, 10)
        self.assertEqual(mp.rtu_frame(1, pdu), bytes.fromhex("01030000000AC5CD"))
        self.assertEqual(mp.tcp_frame(0x1234, 1, pdu), bytes.fromhex("123400000006010300 00000A".replace(" ", "")))

    def test_request_validation(self) -> None:
        for args in ((5, 0, 1), (3, 0, 0), (3, 0, 126), (1, 0, 2001), (3, 65535, 2), (3, -1, 1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                mp.build_read_pdu(*args)
        mp.build_read_pdu(1, 0, 2000)
        mp.build_read_pdu(3, 65535, 1)

    def test_unit_ranges(self) -> None:
        mp.validate_unit(247, "rtu")
        mp.validate_unit(255, "tcp")
        mp.validate_unit(0, "tcp")
        for unit, framing in ((0, "rtu"), (248, "rtu"), (256, "tcp")):
            with self.assertRaises(ValueError):
                mp.validate_unit(unit, framing)

    def test_expected_lengths(self) -> None:
        self.assertIsNone(mp.expected_rtu_length(b"\x01"))
        self.assertIsNone(mp.expected_rtu_length(b"\x01\x03"))
        self.assertEqual(mp.expected_rtu_length(b"\x01\x03\x04"), 9)
        self.assertEqual(mp.expected_rtu_length(b"\x01\x83"), 5)
        self.assertEqual(mp.expected_rtu_length(b"\x01\x06"), 8)
        self.assertEqual(mp.expected_tcp_length(bytes.fromhex("000100000005")), 11)

    def _rtu(self, body_hex: str) -> bytes:
        body = bytes.fromhex(body_hex)
        return body + crc16_modbus_bytes(body)

    def test_parse_rtu_ok_and_decode(self) -> None:
        resp = mp.parse_rtu(self._rtu("010304000A0102"), 1, 3)
        self.assertEqual(mp.decode_read(resp, 2), [10, 258])
        bits = mp.parse_rtu(self._rtu("01010105"), 1, 1)
        self.assertEqual(mp.decode_read(bits, 3), [1, 0, 1])

    def test_parse_rtu_errors(self) -> None:
        good = self._rtu("010302000A")
        with self.assertRaises(mp.CrcError):
            mp.parse_rtu(good[:-1] + bytes([good[-1] ^ 1]), 1, 3)
        with self.assertRaises(mp.UnitMismatch):
            mp.parse_rtu(self._rtu("020302000A"), 1, 3)
        with self.assertRaises(mp.InvalidResponse):
            mp.parse_rtu(self._rtu("010402000A"), 1, 3)
        with self.assertRaises(mp.InvalidResponse):
            mp.parse_rtu(b"\x01\x03", 1, 3)
        with self.assertRaises(mp.ModbusExceptionResponse) as ctx:
            mp.parse_rtu(self._rtu("018302"), 1, 3)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("Illegal data address", str(ctx.exception))

    def test_parse_tcp(self) -> None:
        frame = bytes.fromhex("0007000000070103 04 0001 0002".replace(" ", ""))
        self.assertEqual(mp.decode_read(mp.parse_tcp(frame, 7, 1, 3), 2), [1, 2])
        with self.assertRaises(mp.InvalidResponse):
            mp.parse_tcp(frame, 8, 1, 3)
        with self.assertRaises(mp.UnitMismatch):
            mp.parse_tcp(frame, 7, 2, 3)
        bad_proto = frame[:2] + b"\x00\x01" + frame[4:]
        with self.assertRaises(mp.InvalidResponse):
            mp.parse_tcp(bad_proto, 7, 1, 3)

    def test_decode_count_mismatch(self) -> None:
        resp = mp.parse_rtu(self._rtu("010302000A"), 1, 3)
        with self.assertRaises(mp.InvalidResponse):
            mp.decode_read(resp, 2)

    def test_silent_interval(self) -> None:
        self.assertAlmostEqual(mp.rtu_silent_interval(9600), 3.5 * 11 / 9600)
        self.assertEqual(mp.rtu_silent_interval(115200), 0.00175)


@unittest.skipUnless(HAVE_DEPS, "needs the project venv")
class TcpClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_against_pymodbus_server(self) -> None:
        from fakes import HOLDING, modbus_tcp_server

        from modbus_utility.config.settings import TcpSettings
        from modbus_utility.core.modbus_client import ModbusClient
        from modbus_utility.core.raw_tcp import TcpLink

        async with modbus_tcp_server() as port:
            link = TcpLink(TcpSettings(host="127.0.0.1", port=port))
            await link.open()
            try:
                client = ModbusClient(link, "tcp", timeout=1.0)
                r = await client.read(1, 3, 0, 10)
                self.assertTrue(r.ok, r.message)
                self.assertEqual(r.values, HOLDING[:10])
                self.assertEqual(r.request[6], 1)
                r = await client.read(17, 4, 2, 3)
                self.assertEqual(r.values, [7, 7, 7])
                r = await client.read(1, 1, 0, 3)
                self.assertEqual(r.values, [1, 0, 1])
                r = await client.read(1, 3, 100, 5)  # outside the datablock
                self.assertEqual(r.status, "exception")
                self.assertTrue(r.device_responded)
                self.assertEqual(r.exception_code, 2)
                tids = {int.from_bytes((await client.read(1, 3, 0, 1)).request[:2], "big") for _ in range(3)}
                self.assertEqual(len(tids), 3, "transaction ids must increase")
                self.assertGreater(link.stats.tx_bytes, 0)
                self.assertGreater(link.stats.rx_bytes, 0)
            finally:
                await link.close()

    async def test_stale_reply_with_old_transaction_id_is_skipped(self) -> None:
        from modbus_utility.config.settings import TcpSettings
        from modbus_utility.core.modbus_client import ModbusClient
        from modbus_utility.core.raw_tcp import TcpLink

        async def handle(reader, writer):
            req = await reader.read(12)
            tid = int.from_bytes(req[:2], "big")
            stale = mp.tcp_frame(tid - 1 if tid else 0xFFFF, 1, bytes.fromhex("0302FFFF"))
            good = mp.tcp_frame(tid, 1, bytes.fromhex("0302002A"))
            writer.write(stale + good)
            await writer.drain()
            await asyncio.sleep(0.5)
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            link = TcpLink(TcpSettings(host="127.0.0.1", port=port))
            await link.open()
            r = await ModbusClient(link, "tcp", timeout=1.0).read(1, 3, 0, 1)
            await link.close()
        self.assertTrue(r.ok, r.message)
        self.assertEqual(r.values, [42])

    async def test_silent_tcp_device_times_out(self) -> None:
        from modbus_utility.config.settings import TcpSettings
        from modbus_utility.core.modbus_client import ModbusClient
        from modbus_utility.core.raw_tcp import TcpLink

        async def handle(reader, writer):
            await reader.read(100)
            await asyncio.sleep(1)
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        async with server:
            link = TcpLink(TcpSettings(host="127.0.0.1", port=server.sockets[0].getsockname()[1]))
            await link.open()
            r = await ModbusClient(link, "tcp", timeout=0.3).read(1, 3, 0, 1)
            await link.close()
        self.assertEqual(r.status, "timeout")
        self.assertFalse(r.device_responded)
        self.assertGreaterEqual(r.elapsed_ms, 290)


@unittest.skipUnless(HAVE_DEPS and os.name == "posix", "needs pty-based virtual serial ports")
class RtuClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from fakes import VirtualSerialCable

        from modbus_utility.config.settings import SerialSettings
        from modbus_utility.core.modbus_client import ModbusClient
        from modbus_utility.core.raw_serial import SerialLink

        self.cable = VirtualSerialCable()
        self.link = SerialLink(SerialSettings(port=self.cable.port_a, baudrate=19200, read_timeout=0.3))
        await self.link.open()
        self.client = ModbusClient(self.link, "rtu", timeout=0.3, baudrate=19200)
        self.device = None

    async def asyncTearDown(self) -> None:
        await self.link.close()
        if self.device:
            self.device.close()
        self.cable.close()

    def scripted(self, handler):
        from fakes import ScriptedSerialDevice

        self.device = ScriptedSerialDevice(self.cable.port_b, handler)

    @staticmethod
    def reply(body_hex: str) -> bytes:
        body = bytes.fromhex(body_hex)
        return body + crc16_modbus_bytes(body)

    async def test_ok(self) -> None:
        self.scripted(lambda req: self.reply("05030400010002") if req[0] == 5 else None)
        r = await self.client.read(5, 3, 0, 2)
        self.assertTrue(r.ok, r.message)
        self.assertEqual(r.values, [1, 2])
        self.assertEqual(self.device.requests[0], mp.rtu_frame(5, mp.build_read_pdu(3, 0, 2)))

    async def test_timeout(self) -> None:
        self.scripted(lambda req: None)
        r = await self.client.read(9, 3, 0, 1)
        self.assertEqual(r.status, "timeout")

    async def test_crc_error(self) -> None:
        self.scripted(lambda req: self.reply("010302000A")[:-1] + b"\x00")
        r = await self.client.read(1, 3, 0, 1)
        self.assertEqual(r.status, "crc-error")
        self.assertFalse(r.device_responded)
        self.assertEqual(len(r.response), 7, "raw bytes must be preserved")

    async def test_wrong_unit(self) -> None:
        self.scripted(lambda req: self.reply("020302000A"))
        r = await self.client.read(1, 3, 0, 1)
        self.assertEqual(r.status, "wrong-unit")

    async def test_exception(self) -> None:
        self.scripted(lambda req: self.reply("018302"))
        r = await self.client.read(1, 3, 0, 1)
        self.assertEqual((r.status, r.exception_code), ("exception", 2))
        self.assertTrue(r.device_responded)

    async def test_stale_input_is_discarded_and_reported(self) -> None:
        self.scripted(lambda req: self.reply("010302002A"))
        self.link._on_data(b"\xde\xad")  # leftover noise in the receive buffer
        r = await self.client.read(1, 3, 0, 1)
        self.assertTrue(r.ok, r.message)
        self.assertEqual(r.discarded, b"\xde\xad")


@unittest.skipUnless(HAVE_DEPS and os.name == "posix", "needs pty-based virtual serial ports")
class RtuAgainstPymodbusTests(unittest.IsolatedAsyncioTestCase):
    async def test_baud_rate_change_on_open_port(self) -> None:
        from fakes import HOLDING, modbus_rtu_server

        from modbus_utility.config.settings import SerialSettings
        from modbus_utility.core.modbus_client import ModbusClient
        from modbus_utility.core.raw_serial import SerialLink
        from modbus_utility.core.transport import LinkError

        async with modbus_rtu_server() as (port, _cable):
            settings = SerialSettings(port=port, baudrate=9600)
            link = SerialLink(settings)
            await link.open()
            try:
                client = ModbusClient(link, "rtu", timeout=1.0, baudrate=9600)
                for baud in (4800, 115200, 19200):
                    await link.set_baudrate(baud)  # pyserial reconfigures the open port
                    client.baudrate = baud
                    self.assertEqual(link._serial.baudrate, baud)
                    self.assertIn(str(baud), link.description)
                    r = await client.read(1, 3, 0, 2)  # pty ignores the speed: the port must still work
                    self.assertTrue(r.ok, r.message)
                    self.assertEqual(r.values, HOLDING[:2])
                with self.assertRaises(LinkError):
                    await link.set_baudrate(10)
                self.assertEqual(settings.baudrate, 9600, "caller's settings are not modified")
            finally:
                await link.close()
        with self.assertRaises(LinkError):
            await link.set_baudrate(9600)  # closed

    async def test_reads(self) -> None:
        from fakes import HOLDING, modbus_rtu_server

        from modbus_utility.config.settings import SerialSettings
        from modbus_utility.core.modbus_client import ModbusClient
        from modbus_utility.core.raw_serial import SerialLink

        async with modbus_rtu_server() as (port, _cable):
            link = SerialLink(SerialSettings(port=port, baudrate=19200))
            await link.open()
            try:
                client = ModbusClient(link, "rtu", timeout=1.0, baudrate=19200)
                for unit in (1, 17, 247):
                    r = await client.read(unit, 3, 0, 8)
                    self.assertTrue(r.ok, f"unit {unit}: {r.message}")
                    self.assertEqual(r.values, HOLDING[:8])
                r = await client.read(1, 1, 0, 3)
                self.assertEqual(r.values, [1, 0, 1])
            finally:
                await link.close()


if __name__ == "__main__":
    unittest.main()
