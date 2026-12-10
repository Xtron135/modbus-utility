"""Scanner tests: engine, strategies, multi-host TCP, device identification, export."""

from __future__ import annotations

import asyncio
import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from modbus_utility.config.settings import ScanSettings, TcpSettings  # noqa: E402
from modbus_utility.core import modbus_protocol as mp  # noqa: E402
from modbus_utility.core.ip_ranges import HostListError, parse_hosts  # noqa: E402

try:
    import serial  # noqa: F401

    HAVE_DEPS = True
except ImportError:  # pragma: no cover
    HAVE_DEPS = False


class HostParsingTests(unittest.TestCase):
    def test_forms(self) -> None:
        self.assertEqual(parse_hosts("192.168.1.10"), ["192.168.1.10"])
        self.assertEqual(parse_hosts("192.168.1.10-12"), ["192.168.1.10", "192.168.1.11", "192.168.1.12"])
        self.assertEqual(parse_hosts("10.0.0.254-10.0.1.1"), ["10.0.0.254", "10.0.0.255", "10.0.1.0", "10.0.1.1"])
        self.assertEqual(parse_hosts("10.0.0.0/30"), ["10.0.0.1", "10.0.0.2"])
        self.assertEqual(parse_hosts("10.0.0.7/32"), ["10.0.0.7"])
        self.assertEqual(parse_hosts("plc-1.local, 10.0.0.1;10.0.0.1\n10.0.0.2"), ["plc-1.local", "10.0.0.1", "10.0.0.2"])
        self.assertEqual(parse_hosts("  "), [])

    def test_errors(self) -> None:
        for bad in ("192.168.1.300", "10.0.0.9-3", "10.0.0.0/8", "bad host!", "1.2.3.4-1.2.3.999", "10.0.0.0/33"):
            with self.subTest(bad=bad), self.assertRaises(HostListError):
                parse_hosts(bad)
        with self.assertRaises(HostListError):
            parse_hosts("10.0.0.1-200, 10.0.1.1-200, 10.0.2.1-200, 10.0.3.1-200, 10.0.4.1-200, 10.0.5.1-200")


class DeviceIdTests(unittest.TestCase):
    def test_decode(self) -> None:
        pdu = bytes([0x2B, 0x0E, 1, 1, 0, 0, 3, 0, 4]) + b"ACME" + bytes([1, 2]) + b"X1" + bytes([2, 3]) + b"1.0"
        objects = mp.decode_device_id(pdu)
        self.assertEqual(objects, {0: b"ACME", 1: b"X1", 2: b"1.0"})
        self.assertEqual(mp.format_device_id(objects), "ACME / X1 / 1.0")
        self.assertEqual(mp.format_device_id({0: b"A\x00B"}), "A\\x00B")

    def test_truncated(self) -> None:
        with self.assertRaises(mp.InvalidResponse):
            mp.decode_device_id(bytes([0x2B, 0x0E, 1, 1, 0, 0, 1, 0, 9]) + b"short")
        with self.assertRaises(mp.InvalidResponse):
            mp.decode_device_id(b"\x03\x02\x00\x01")
        self.assertEqual(mp.build_device_id_pdu(), bytes.fromhex("2B0E0100"))


class EstimateTests(unittest.TestCase):
    def test_estimate(self) -> None:
        from modbus_utility.core.device_scanner import estimate_seconds, unit_range

        s = ScanSettings(timeout=0.5, retries=2, delay=0.0)
        self.assertEqual(estimate_seconds(s, 247)[1], 247 * 3 * 0.5)
        s.strategy = "quick"
        self.assertEqual(estimate_seconds(s, 10)[1], 5.0)
        self.assertEqual(len(unit_range(ScanSettings(), "rtu")), 247)
        with self.assertRaises(ValueError):
            unit_range(ScanSettings(start_unit=0), "rtu")
        self.assertEqual(len(unit_range(ScanSettings(start_unit=0, end_unit=255), "tcp")), 256)

    def test_settings_validation(self) -> None:
        self.assertEqual(ScanSettings().validate(), [])
        for bad in (ScanSettings(start_unit=10, end_unit=5), ScanSettings(retries=11), ScanSettings(function=6),
                    ScanSettings(count=126), ScanSettings(function=1, count=2001), ScanSettings(address=65535, count=2),
                    ScanSettings(strategy="x"), ScanSettings(timeout=0), ScanSettings(delay=-1)):
            self.assertTrue(bad.validate(), bad)


@unittest.skipUnless(HAVE_DEPS, "needs the project venv")
class TcpScanTests(unittest.IsolatedAsyncioTestCase):
    async def test_listed_units_and_device_id(self) -> None:
        from fakes import fake_tcp_device

        from modbus_utility.core.device_scanner import DeviceScanner

        seen = []
        progress = []
        async with fake_tcp_device(units=(2, 7), device_id={0: b"ACME", 1: b"PM-100"}) as port:
            scanner = DeviceScanner(ScanSettings(start_unit=1, end_unit=8, timeout=0.08, retries=1,
                                                 delay=0, read_device_id=True),
                                    on_result=seen.append, on_progress=lambda s: progress.append(s.done))
            summary = await scanner.scan_hosts(["127.0.0.1"], TcpSettings(port=port))
        self.assertEqual([r.unit for r in seen if r.confirmed], [2, 7])
        self.assertEqual((summary.confirmed, summary.no_response, summary.done), (2, 6, 8))
        self.assertEqual(seen[1].device_info, "ACME / PM-100")
        self.assertEqual(seen[0].attempts, 2, "standard strategy retries silent IDs")
        self.assertEqual(seen[1].attempts, 1)
        self.assertEqual(progress[-1], 8)
        self.assertEqual(summary.notes, [])

    async def test_device_ignoring_unit_id_is_flagged(self) -> None:
        from fakes import fake_tcp_device

        from modbus_utility.core.device_scanner import DeviceScanner

        async with fake_tcp_device(mode="all") as port:
            summary = await DeviceScanner(ScanSettings(start_unit=1, end_unit=10, timeout=0.1, delay=0)) \
                .scan_hosts(["127.0.0.1"], TcpSettings(port=port))
        self.assertEqual(summary.confirmed, 10)
        self.assertTrue(any("ONE device" in n and "identical" in n for n in summary.notes), summary.notes)

    async def test_gateway_exception_is_not_a_device(self) -> None:
        from fakes import fake_tcp_device

        from modbus_utility.core.device_scanner import NO_RESPONSE, DeviceScanner

        results = []
        async with fake_tcp_device(units=(3,), mode="gateway") as port:
            summary = await DeviceScanner(ScanSettings(start_unit=1, end_unit=4, timeout=0.1, retries=0, delay=0),
                                          on_result=results.append).scan_hosts(["127.0.0.1"], TcpSettings(port=port))
        self.assertEqual(summary.confirmed, 1)
        self.assertEqual(results[0].status, NO_RESPONSE)
        self.assertIn("gateway exception 0Bh", results[0].error)
        self.assertTrue(any("gateway" in n for n in summary.notes))

    async def test_multi_host_with_unreachable_host(self) -> None:
        from fakes import fake_tcp_device

        from modbus_utility.core.device_scanner import ERROR, DeviceScanner

        results = []
        async with fake_tcp_device(units=(1,)) as port:
            scanner = DeviceScanner(ScanSettings(start_unit=1, end_unit=3, timeout=0.08, retries=0, delay=0),
                                    on_result=results.append)
            # 127.0.0.2 is loopback too on Linux but nothing listens on that port there? Use a refused port instead.
            summary = await scanner.scan_hosts(["127.0.0.1", "localhost"], TcpSettings(port=port, connect_timeout=1))

            async def refuse(settings):
                from modbus_utility.core.transport import LinkError

                raise LinkError(f"connection to {settings.summary()} refused")

            results2 = []
            s2 = await DeviceScanner(ScanSettings(start_unit=1, end_unit=3, timeout=0.08, retries=0, delay=0),
                                     on_result=results2.append).scan_hosts(["10.9.9.9"], TcpSettings(port=port),
                                                                           connect=refuse)
        self.assertEqual(summary.done, 6)
        self.assertEqual({r.host.split(":")[0] for r in results}, {"127.0.0.1", "localhost"})
        self.assertEqual(s2.done, 3, "an unreachable host counts all its IDs as done")
        self.assertEqual(results2[0].status, ERROR)
        self.assertEqual(s2.errors, 1)

    async def test_stop(self) -> None:
        from fakes import fake_tcp_device

        from modbus_utility.core.device_scanner import DeviceScanner

        async with fake_tcp_device(units=()) as port:
            scanner = DeviceScanner(ScanSettings(start_unit=1, end_unit=247, timeout=0.05, retries=0, delay=0))
            scanner.on_result = lambda r: scanner.stop() if r.unit == 3 else None
            summary = await scanner.scan_hosts(["127.0.0.1"], TcpSettings(port=port))
        self.assertTrue(summary.stopped)
        self.assertEqual(summary.done, 3)

    async def test_scan_through_active_connection(self) -> None:
        from fakes import modbus_tcp_server

        from modbus_utility.core.connection_manager import ConnectionManager
        from modbus_utility.core.device_scanner import DeviceScanner
        from modbus_utility.core.modes import CommunicationMode as M

        cm = ConnectionManager()
        async with modbus_tcp_server() as port:
            await cm.connect(M.MODBUS_TCP, TcpSettings(host="127.0.0.1", port=port))
            results = []
            summary = await DeviceScanner(ScanSettings(start_unit=16, end_unit=18, timeout=0.2, delay=0),
                                          on_result=results.append).scan_client(cm.modbus)
            await cm.disconnect()
        # pymodbus answers 17 with data; for unknown IDs it returns exception 04 (server failure)
        by_unit = {r.unit: r for r in results}
        self.assertEqual(by_unit[17].status, "responding")
        self.assertEqual(by_unit[17].details, "regs 100")
        self.assertEqual(summary.done, 3)


@unittest.skipUnless(HAVE_DEPS and os.name == "posix", "needs pty-based virtual serial ports")
class RtuScanTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from fakes import VirtualSerialCable

        from modbus_utility.config.settings import SerialSettings
        from modbus_utility.core.connection_manager import ConnectionManager
        from modbus_utility.core.modes import CommunicationMode as M

        self.cable = VirtualSerialCable()
        self.cm = ConnectionManager()
        await self.cm.connect(M.MODBUS_RTU, SerialSettings(port=self.cable.port_a, baudrate=19200, read_timeout=0.1))
        self.device = None

    async def asyncTearDown(self) -> None:
        await self.cm.disconnect()
        if self.device:
            self.device.close()
        self.cable.close()

    def bus(self, **kw) -> None:
        from fakes import ScriptedSerialDevice, rtu_device_handler

        self.device = ScriptedSerialDevice(self.cable.port_b, rtu_device_handler(**kw))

    async def test_bus_scan_with_crc_collision(self) -> None:
        from modbus_utility.core.device_scanner import UNVERIFIED, DeviceScanner

        self.bus(units=(3, 9), crc_error_units=(5,), device_id={0: b"Vendor", 1: b"Model"})
        results = []
        summary = await DeviceScanner(ScanSettings(start_unit=1, end_unit=10, timeout=0.1, retries=1, delay=0.005,
                                                   read_device_id=True),
                                      on_result=results.append).scan_client(self.cm.modbus)
        by_unit = {r.unit: r for r in results}
        self.assertEqual(sorted(u for u, r in by_unit.items() if r.confirmed), [3, 9])
        self.assertEqual(by_unit[3].device_info, "Vendor / Model")
        self.assertEqual(by_unit[5].status, UNVERIFIED)
        self.assertIn("crc-error", by_unit[5].error)
        self.assertEqual(by_unit[5].attempts, 2)
        self.assertEqual(summary.unverified, 1)
        self.assertTrue(any("sharing the same ID" in n for n in summary.notes))
        # exactly one request per attempt went over the wire for a silent ID
        self.assertGreaterEqual(len(self.device.requests), 10)

    async def test_thorough_needs_two_replies(self) -> None:
        from modbus_utility.core.checksum import crc16_modbus_bytes
        from modbus_utility.core.device_scanner import UNVERIFIED, DeviceScanner
        from fakes import ScriptedSerialDevice

        answered = {"n": 0}

        def flaky(req: bytes):
            if req[0] != 4:
                return None
            answered["n"] += 1
            if answered["n"] > 1:
                return None  # answers only once
            body = bytes.fromhex("0403020001")
            return body + crc16_modbus_bytes(body)

        self.device = ScriptedSerialDevice(self.cable.port_b, flaky)
        results = []
        await DeviceScanner(ScanSettings(start_unit=4, end_unit=4, timeout=0.1, retries=0, strategy="thorough",
                                         delay=0), on_result=results.append).scan_client(self.cm.modbus)
        self.assertEqual(results[0].status, UNVERIFIED)
        self.assertIn("confirmation request", results[0].error)

    async def test_quick_strategy_single_attempt(self) -> None:
        from modbus_utility.core.device_scanner import DeviceScanner

        self.bus(units=())
        results = []
        await DeviceScanner(ScanSettings(start_unit=1, end_unit=3, timeout=0.05, retries=3, strategy="quick", delay=0),
                            on_result=results.append).scan_client(self.cm.modbus)
        self.assertEqual([r.attempts for r in results], [1, 1, 1])

    async def test_rtu_rejects_unit_zero(self) -> None:
        from modbus_utility.core.device_scanner import DeviceScanner

        with self.assertRaises(ValueError):
            await DeviceScanner(ScanSettings(start_unit=0, end_unit=2)).scan_client(self.cm.modbus)

    async def test_link_lost_mid_scan(self) -> None:
        from modbus_utility.core.device_scanner import ERROR, DeviceScanner

        self.bus(units=())
        results = []
        scanner = DeviceScanner(ScanSettings(start_unit=1, end_unit=20, timeout=0.05, retries=0, delay=0),
                                on_result=results.append)

        async def pull_plug():
            await asyncio.sleep(0.2)
            self.cm.link._on_lost("serial port error: device disconnected")

        task = asyncio.create_task(pull_plug())
        summary = await scanner.scan_client(self.cm.modbus)
        await task
        self.assertEqual(summary.done, 20)
        self.assertEqual(results[-1].status, ERROR)
        self.assertIn("skipped", results[-1].details)


class ExportTests(unittest.TestCase):
    def test_csv(self) -> None:
        from modbus_utility.core.device_scanner import ScanResult, ScanSummary
        from modbus_utility.core.scan_export import COLUMNS, export_csv

        results = [ScanResult("", 1, "responding", 1, 12.3, 3, details="regs 5", request=b"\x01\x03",
                              response=b"\x01\x03\x02"),
                   ScanResult("", 2, "no-response", 2, None, 3, error="timeout")]
        with tempfile.TemporaryDirectory() as tmp:
            path = export_csv(results, ScanSummary(total=2, done=2, confirmed=1, no_response=1,
                                                   notes=["note A"]), Path(tmp), "RTU COM3")
            with path.open(encoding="utf-8") as fh:
                rows = list(csv.reader(fh))
        header = rows.index(COLUMNS)
        self.assertIn("note A", rows[2][0])
        self.assertEqual(rows[header + 1][:5], ["", "1", "responding", "yes", "12.3"])
        self.assertEqual(rows[header + 1][-1], "01 03 02")
        self.assertEqual(rows[header + 2][4], "")


class ScanSettingsPersistenceTests(unittest.TestCase):
    def test_round_trip_and_fallback(self) -> None:
        import json

        from modbus_utility.config.settings import AppSettings, SettingsStore

        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(Path(tmp) / "settings.json")
            s = AppSettings()
            s.scan = ScanSettings(start_unit=5, end_unit=50, strategy="thorough", tcp_hosts="10.0.0.1-5")
            store.save(s)
            loaded, warnings = store.load()
            self.assertEqual(loaded.scan, s.scan)
            self.assertEqual(warnings, [])
            data = json.loads(store.path.read_text())
            data["scan"]["end_unit"] = 1
            store.path.write_text(json.dumps(data))
            loaded, warnings = store.load()
            self.assertEqual(loaded.scan, ScanSettings())
            self.assertTrue(warnings)


if __name__ == "__main__":
    unittest.main()
