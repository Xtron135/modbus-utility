"""Connection manager, links and connection-profile tests."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from modbus_utility.config.connection_profiles import (  # noqa: E402
    ConnectionProfile,
    ConnectionProfileStore,
    ProfileError,
    slugify,
)
from modbus_utility.config.settings import SerialSettings, TcpSettings  # noqa: E402
from modbus_utility.core.modes import CommunicationMode as M  # noqa: E402

try:
    import serial  # noqa: F401

    HAVE_DEPS = True
except ImportError:  # pragma: no cover
    HAVE_DEPS = False


@unittest.skipUnless(HAVE_DEPS, "needs the project venv")
class ManagerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        from modbus_utility.core.connection_manager import ConnectionManager

        self.cm = ConnectionManager()
        self.states: list[str] = []
        self.cm.add_state_listener(lambda c: self.states.append(c.state.value))
        self.traffic = []
        self.cm.add_traffic_listener(self.traffic.append)

    async def asyncTearDown(self) -> None:
        await self.cm.disconnect()

    async def test_modbus_tcp_connect_read_disconnect(self) -> None:
        from fakes import modbus_tcp_server

        async with modbus_tcp_server() as port:
            notes = await self.cm.connect(M.MODBUS_TCP, TcpSettings(host="127.0.0.1", port=port))
            self.assertTrue(self.cm.connected)
            self.assertTrue(any("connected to 127.0.0.1" in n for n in notes))
            r = await self.cm.modbus.read(1, 3, 0, 2)
            self.assertTrue(r.ok)
            self.assertEqual([t.direction for t in self.traffic], ["TX", "RX"])
            self.assertEqual(self.traffic[0].data, r.request)
            self.assertTrue(await self.cm.disconnect())
            self.assertFalse(await self.cm.disconnect())
        self.assertEqual(self.states, ["connecting", "connected", "disconnecting", "disconnected"])
        self.assertIsNone(self.cm.modbus)

    async def test_refused(self) -> None:
        from fakes import free_tcp_port

        from modbus_utility.core.transport import LinkError

        with self.assertRaises(LinkError) as ctx:
            await self.cm.connect(M.RAW_TCP, TcpSettings(host="127.0.0.1", port=free_tcp_port()))
        self.assertIn("refused", str(ctx.exception))
        self.assertEqual(self.cm.state.value, "disconnected")
        self.assertIn("refused", self.cm.last_error)

    async def test_unresolvable_host(self) -> None:
        from modbus_utility.core.transport import LinkError

        with self.assertRaises(LinkError):
            await self.cm.connect(M.RAW_TCP, TcpSettings(host="no-such-host.invalid", port=502, connect_timeout=2))

    async def test_invalid_settings_rejected(self) -> None:
        from modbus_utility.core.transport import LinkError

        with self.assertRaises(LinkError):
            await self.cm.connect(M.MODBUS_TCP, TcpSettings(port=0))
        with self.assertRaises(LinkError):
            await self.cm.connect(M.MODBUS_RTU, SerialSettings(port=""))

    async def test_second_connect_refused_while_connected(self) -> None:
        from modbus_utility.core.connection_manager import AlreadyConnectedError

        await self.cm.connect(M.RAW_RS232, SerialSettings(port="loop://"))
        with self.assertRaises(AlreadyConnectedError):
            await self.cm.connect(M.RAW_RS232, SerialSettings(port="loop://"))

    async def test_loopback_raw_serial_echo(self) -> None:
        await self.cm.connect(M.RAW_RS232, SerialSettings(port="loop://", baudrate=115200))
        self.assertIsNone(self.cm.modbus, "raw modes have no Modbus client")
        await self.cm.link.write(b"hello\r\n")
        got = b""
        for _ in range(20):
            got += await self.cm.link.read_some(0.1)
            if len(got) >= 7:
                break
        self.assertEqual(got, b"hello\r\n")
        self.assertEqual(self.cm.link.stats.rx_bytes, 7)

    async def test_remote_close_reports_lost(self) -> None:
        async def handle(reader, writer):
            await asyncio.sleep(0.1)
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            await self.cm.connect(M.RAW_TCP, TcpSettings(host="127.0.0.1", port=port))
            for _ in range(30):
                if self.cm.state.value == "lost":
                    break
                await asyncio.sleep(0.05)
        self.assertEqual(self.cm.state.value, "lost")
        self.assertIn("closed", self.cm.last_error)
        self.assertTrue(await self.cm.disconnect())  # clears the lost state
        self.assertEqual(self.cm.state.value, "disconnected")

    @unittest.skipUnless(os.name == "posix", "pty")
    async def test_serial_port_cannot_be_opened_twice(self) -> None:
        from fakes import VirtualSerialCable

        from modbus_utility.core.raw_serial import SerialLink
        from modbus_utility.core.transport import PORT_REGISTRY, PortBusyError

        cable = VirtualSerialCable()
        try:
            await self.cm.connect(M.MODBUS_RTU, SerialSettings(port=cable.port_a))
            other = SerialLink(SerialSettings(port=cable.port_a))
            with self.assertRaises(PortBusyError):
                await other.open()
            await self.cm.disconnect()
            self.assertFalse(PORT_REGISTRY.in_use(cable.port_a))
            await other.open()  # free again after disconnect
            await other.close()
        finally:
            cable.close()

    @unittest.skipUnless(os.name == "posix", "pty")
    async def test_os_level_exclusive_lock(self) -> None:
        """Another program (simulated by a raw pyserial handle) holding the port -> PortBusyError."""
        import serial as pyserial

        from fakes import VirtualSerialCable

        from modbus_utility.core.raw_serial import SerialLink
        from modbus_utility.core.transport import PortBusyError

        cable = VirtualSerialCable()
        holder = pyserial.Serial(cable.port_a, exclusive=True)
        try:
            with self.assertRaises(PortBusyError):
                await SerialLink(SerialSettings(port=cable.port_a)).open()
        finally:
            holder.close()
            cable.close()

    @unittest.skipUnless(os.name == "posix", "pty")
    async def test_lost_serial_port_is_released_immediately(self) -> None:
        """After an unplug (lost link) the port must be reopenable without waiting."""
        from fakes import VirtualSerialCable

        from modbus_utility.core.raw_serial import SerialLink
        from modbus_utility.core.transport import PORT_REGISTRY

        cable = VirtualSerialCable()
        try:
            await self.cm.connect(M.MODBUS_RTU, SerialSettings(port=cable.port_a))
            self.cm.link._on_lost("serial port error: unplugged")
            self.assertEqual(self.cm.state.value, "lost")
            self.assertFalse(PORT_REGISTRY.in_use(cable.port_a))
            again = SerialLink(SerialSettings(port=cable.port_a))
            await asyncio.sleep(0.1)  # background close of the old handle (releases the OS lock)
            await again.open()
            await again.close()
        finally:
            cable.close()

    async def test_missing_serial_port(self) -> None:
        from modbus_utility.core.transport import LinkError

        with self.assertRaises(LinkError) as ctx:
            await self.cm.connect(M.RAW_RS485, SerialSettings(port="/dev/does-not-exist-123"))
        self.assertIn("cannot open", str(ctx.exception))

    @unittest.skipUnless(os.name == "posix", "pty")
    async def test_rs485_rts_falls_back_to_software_on_pty(self) -> None:
        from fakes import VirtualSerialCable

        cable = VirtualSerialCable()
        try:
            notes = await self.cm.connect(M.RAW_RS485, SerialSettings(port=cable.port_a, rs485_direction="rts_high_tx"))
            self.assertTrue(any("RS485 direction" in n for n in notes), notes)
        except Exception as exc:  # a pty may refuse RTS entirely: must then be a clear LinkError
            from modbus_utility.core.transport import LinkError

            self.assertIsInstance(exc, LinkError)
        finally:
            await self.cm.disconnect()
            cable.close()


@unittest.skipUnless(HAVE_DEPS, "needs the project venv")
class SoftwareRtsTests(unittest.TestCase):
    """RTS toggling around writes when the driver has no RS485 mode (no hardware needed)."""

    def test_rts_sequence(self) -> None:
        from modbus_utility.core.raw_serial import SerialLink

        events: list[str] = []

        class FakeSerial:
            def __init__(self) -> None:
                self._rts = False

            @property
            def rts(self) -> bool:
                return self._rts

            @rts.setter
            def rts(self, value: bool) -> None:
                self._rts = value
                events.append(f"rts={int(value)}")

            def write(self, data: bytes) -> int:
                events.append(f"write {len(data)}")
                return len(data)

            def flush(self) -> None:
                events.append("flush")

        for level, expect in ((True, ["rts=1", "write 3", "flush", "rts=0"]),
                              (False, ["rts=0", "write 3", "flush", "rts=1"])):
            events.clear()
            link = SerialLink(SerialSettings(port="X"))
            link._serial = FakeSerial()
            link._software_rts = level
            link._write_blocking(b"abc")
            self.assertEqual(events, expect)


class ProfileStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ConnectionProfileStore(Path(self.tmp.name) / "connections")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_list_load_delete(self) -> None:
        rtu = ConnectionProfile("Plant A - line 2", M.MODBUS_RTU, SerialSettings(port="COM4", baudrate=19200, parity="E"))
        tcp = ConnectionProfile("gateway", M.MODBUS_TCP, TcpSettings(host="10.0.0.9", port=502))
        self.store.save(rtu)
        self.store.save(tcp)
        profiles, problems = self.store.list()
        self.assertEqual([p.name for p in profiles], ["gateway", "Plant A - line 2"])
        self.assertEqual(problems, [])
        loaded, warnings = self.store.load("Plant A - line 2")
        self.assertEqual((loaded.mode, loaded.settings), (M.MODBUS_RTU, rtu.settings))
        self.assertEqual(warnings, [])
        self.store.delete("gateway")
        self.assertFalse(self.store.exists("gateway"))
        with self.assertRaises(ProfileError):
            self.store.delete("gateway")

    def test_no_silent_overwrite(self) -> None:
        p = ConnectionProfile("x", M.RAW_TCP, TcpSettings(port=4001))
        self.store.save(p)
        with self.assertRaises(ProfileError):
            self.store.save(p)
        p.settings = TcpSettings(port=4002)
        self.store.save(p, overwrite=True)
        self.assertEqual(self.store.load("x")[0].settings.port, 4002)

    def test_names(self) -> None:
        for bad in ("", "   ", "a/b", "../etc", "x" * 65):
            with self.subTest(bad=bad), self.assertRaises(ProfileError):
                self.store.save(ConnectionProfile(bad, M.RAW_TCP, TcpSettings()))
        self.assertEqual(slugify("Plant A - line 2"), "plant_a_-_line_2")
        self.assertEqual(self.store.path_for("Ünïcode ok").parent, self.store.directory)

    def test_invalid_settings_not_saved(self) -> None:
        with self.assertRaises(ProfileError):
            self.store.save(ConnectionProfile("bad", M.MODBUS_TCP, TcpSettings(port=0)))

    def test_broken_files_are_reported_not_fatal(self) -> None:
        self.store.save(ConnectionProfile("good", M.RAW_TCP, TcpSettings()))
        d = self.store.directory
        (d / "junk.json").write_text("{nope")
        (d / "other.json").write_text(json.dumps({"format": "something-else"}))
        (d / "mode.json").write_text(json.dumps({"format": "modbus-utility/connection-profile", "version": 1,
                                                 "name": "m", "mode": "warp_drive", "settings": {}}))
        profiles, problems = self.store.list()
        self.assertEqual([p.name for p in profiles], ["good"])
        self.assertEqual(len(problems), 3)

    def test_bad_values_fall_back_with_warning(self) -> None:
        d = self.store.directory
        d.mkdir(parents=True)
        (d / "w.json").write_text(json.dumps({"format": "modbus-utility/connection-profile", "version": 2,
                                              "name": "w", "mode": "modbus_rtu",
                                              "settings": {"port": "COM1", "baudrate": "x"}}))
        profile, warnings = self.store.load("w")
        self.assertEqual(profile.settings.port, "COM1")
        self.assertEqual(profile.settings.baudrate, 9600)
        self.assertEqual(len(warnings), 2)  # newer version + bad baudrate


if __name__ == "__main__":
    unittest.main()
