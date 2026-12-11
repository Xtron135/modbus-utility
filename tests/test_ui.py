"""Headless TUI tests using Textual's pilot. Needs the locked venv (textual installed)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import textual  # noqa: F401
except ImportError:  # pragma: no cover
    textual = None

if textual is not None:
    from textual.widgets import Checkbox, Input, OptionList, Select

    from modbus_utility.config.paths import DataPaths
    from modbus_utility.core.modes import CommunicationMode
    from modbus_utility.core.serial_ports import SerialPortInfo
    from modbus_utility.ui.app import ModbusUtilityApp
    from modbus_utility.ui.configuration import ConfigurationScreen
    from modbus_utility.ui.main_menu import MainMenuScreen
    from modbus_utility.ui.widgets import EventLog, HelpScreen

FAKE_PORTS = [
    SerialPortInfo("/dev/ttyUSB0", "USB-RS485 adapter", "USB VID:PID=0403:6001"),
    SerialPortInfo("/dev/ttyUSB1", "n/a", ""),
]


@unittest.skipIf(textual is None, "textual not installed - run inside .venv")
class TuiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = DataPaths(Path(self.tmp.name))
        patcher = mock.patch("modbus_utility.ui.configuration.list_serial_ports", return_value=FAKE_PORTS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def settings_json(self) -> dict:
        return json.loads(self.paths.settings_file.read_text())

    async def test_main_menu_lists_five_modes(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, MainMenuScreen)
            self.assertEqual(app.title, "MODBUS UTILITY")
            options = app.screen.query_one("#mode-list", OptionList)
            self.assertEqual(options.option_count, 5)
            self.assertTrue(app.events and "ready" in app.events[0].message)
            self.assertGreaterEqual(app.screen.query_one(EventLog)._shown, 1)

    async def test_tcp_config_save_and_reload(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            screen = app.screen
            self.assertIsInstance(screen, ConfigurationScreen)
            self.assertEqual(screen.mode, CommunicationMode.MODBUS_TCP)
            host = screen.query_one("#host", Input)
            host.value = ""
            host.focus()
            await pilot.press(*"10.0.0.50")  # typing 'q' etc. in inputs must not quit
            screen.query_one("#port", Input).value = "1502"
            await pilot.press("ctrl+s")
            await pilot.pause()
        data = self.settings_json()
        self.assertEqual(data["last_mode"], "modbus_tcp")
        self.assertEqual(data["modes"]["modbus_tcp"]["host"], "10.0.0.50")
        self.assertEqual(data["modes"]["modbus_tcp"]["port"], 1502)

        app2 = ModbusUtilityApp(self.paths)  # restart: settings persist
        async with app2.run_test(size=(120, 40)) as pilot:
            await pilot.press("f2")
            await pilot.pause()
            self.assertEqual(app2.screen.mode, CommunicationMode.MODBUS_TCP)
            self.assertEqual(app2.screen.query_one("#host", Input).value, "10.0.0.50")

    async def test_invalid_tcp_input_not_saved(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("5")
            await pilot.pause()
            app.screen.query_one("#port", Input).value = "70000"
            await pilot.press("ctrl+s")
            await pilot.pause()
            self.assertIn("Not saved", str(app.screen.query_one("#form-message").render()))
        self.assertFalse(self.paths.settings_file.exists())

    async def test_serial_config_detects_ports_and_saves(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.press("1")
            await app.workers.wait_for_complete()
            await pilot.pause()
            screen = app.screen
            detected = screen.query_one("#port-detected", Select)
            self.assertEqual(len(screen.ports), 2)
            detected.value = "/dev/ttyUSB0"
            await pilot.pause()
            self.assertEqual(screen.query_one("#port", Input).value, "/dev/ttyUSB0")
            screen.query_one("#baudrate", Select).value = 19200
            screen.query_one("#parity", Select).value = "E"
            screen.query_one("#rs485_direction", Select).value = "rts_high_tx"
            await pilot.press("ctrl+s")
            await pilot.pause()
        rtu = self.settings_json()["modes"]["modbus_rtu"]
        self.assertEqual((rtu["port"], rtu["baudrate"], rtu["parity"], rtu["rs485_direction"]),
                         ("/dev/ttyUSB0", 19200, "E", "rts_high_tx"))

    async def test_rs232_has_no_rs485_direction(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("4")
            await pilot.pause()
            self.assertFalse(app.screen.query("#rs485_direction"))

    async def test_navigation_keys(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.press("f1")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            await pilot.press("escape")
            await pilot.press("f3")
            await pilot.pause()
            from modbus_utility.ui.scanner import ScannerScreen

            self.assertIsInstance(app.screen, ScannerScreen)
            await pilot.press("escape")
            await pilot.pause()
            pages = {"f4": "RawTerminalScreen", "f6": "ProfileManagerScreen", "f7": "HexBuilderScreen",
                     "f9": "UnitIdScreen"}
            for key, page in pages.items():
                await pilot.press(key)
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, page, key)
                await pilot.press("escape")
                await pilot.pause()
                self.assertIsInstance(app.screen, MainMenuScreen)
            await pilot.press("f10")
            await pilot.press("q")
            await pilot.pause()
        self.assertEqual(app.return_value, 0)

    async def test_narrow_terminal_layout(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(60, 30)) as pilot:
            await pilot.pause()
            self.assertTrue(app.screen.has_class("narrow"))

    async def test_every_page_opens_on_small_terminals(self) -> None:
        """80x24 (classic terminal / SSH) and 60x20: every page must open and close without errors."""
        for size in ((80, 24), (60, 20)):
            app = ModbusUtilityApp(self.paths)
            async with app.run_test(size=size) as pilot:
                for key in ("f2", "f3", "f4", "f6", "f7", "f9", "f1"):
                    await pilot.press(key)
                    await pilot.pause()
                    self.assertNotEqual(type(app.screen).__name__, "MainMenuScreen", (size, key))
                    await pilot.press("escape")
                    await pilot.pause()
                    while len(app.screen_stack) > 2:
                        app.pop_screen()
                        await pilot.pause()
                self.assertIsInstance(app.screen, MainMenuScreen)

    async def test_corrupt_settings_reported_in_event_log(self) -> None:
        self.paths.ensure().settings_file.write_text("garbage")
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertTrue(any(e.level == "warn" for e in app.events))



@unittest.skipIf(textual is None, "textual not installed - run inside .venv")
class ConnectionUiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = DataPaths(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def _open_tcp_page(self, pilot, app, port: int) -> None:
        await pilot.press("2")
        await pilot.pause()
        app.screen.query_one("#host", Input).value = "127.0.0.1"
        app.screen.query_one("#port", Input).value = str(port)

    async def _wait(self, pilot, predicate, tries: int = 40) -> None:
        for _ in range(tries):
            if predicate():
                return
            await pilot.pause(0.05)

    async def test_connect_test_read_disconnect(self) -> None:
        from fakes import modbus_tcp_server

        from modbus_utility.ui.widgets import ConnectionStatus, TrafficMonitor

        async with modbus_tcp_server() as port:
            app = ModbusUtilityApp(self.paths)
            async with app.run_test(size=(130, 45)) as pilot:
                await self._open_tcp_page(pilot, app, port)
                await pilot.press("f8")
                await self._wait(pilot, lambda: app.connection.connected)
                self.assertTrue(app.connection.connected)
                await pilot.pause(0.3)
                self.assertIn("CONNECTED", str(app.screen.query_one(ConnectionStatus).render()))
                app.screen.query_one("#test-count", Input).value = "3"
                await pilot.press("ctrl+t")
                await self._wait(pilot, lambda: "Status" in str(app.screen.query_one("#test-result").render()))
                result = str(app.screen.query_one("#test-result").render())
                self.assertIn("Status: OK", result)
                self.assertIn("100, 101, 102", result)
                await pilot.pause(0.3)
                self.assertGreaterEqual(len(app.screen.query_one(TrafficMonitor).lines), 2)
                await pilot.press("f10")
                await self._wait(pilot, lambda: not app.connection.connected)
                self.assertEqual(app.connection.state.value, "disconnected")
                await pilot.press("escape", "q")
                await pilot.pause()
        # connecting also remembers the settings
        data = json.loads(self.paths.settings_file.read_text())
        self.assertEqual(data["modes"]["modbus_tcp"]["port"], port)

    async def test_connect_failure_is_reported(self) -> None:
        from fakes import free_tcp_port

        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(130, 45)) as pilot:
            await self._open_tcp_page(pilot, app, free_tcp_port())
            await pilot.press("f8")
            await self._wait(pilot, lambda: "failed" in str(app.screen.query_one("#form-message").render()))
            self.assertIn("refused", str(app.screen.query_one("#form-message").render()))
            self.assertFalse(app.connection.connected)
            self.assertTrue(any(e.level == "error" and "connect failed" in e.message for e in app.events))

    async def test_test_read_requires_connection(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(130, 45)) as pilot:
            await pilot.press("1")
            await pilot.pause()
            await pilot.press("ctrl+t")
            await self._wait(pilot, lambda: "F8" in str(app.screen.query_one("#test-result").render()))
            self.assertIn("Not connected", str(app.screen.query_one("#test-result").render()))

    async def test_raw_modes_have_no_test_panel(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(130, 45)) as pilot:
            await pilot.press("5")
            await pilot.pause()
            self.assertFalse(app.screen.query("#test-row"))

    async def test_profiles_save_load_delete(self) -> None:
        from modbus_utility.ui.connection_profiles import ConnectionProfilesScreen
        from modbus_utility.ui.widgets import ConfirmScreen

        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(130, 45)) as pilot:
            await self._open_tcp_page(pilot, app, 1502)
            await pilot.press("ctrl+p")
            await pilot.pause()
            self.assertIsInstance(app.screen, ConnectionProfilesScreen)
            app.screen.query_one("#save-name", Input).value = "Bench gateway"
            await pilot.click("#save")
            await pilot.pause()
            self.assertTrue((self.paths.connections_dir / "bench_gateway.json").exists())
            await pilot.press("escape")
            await pilot.pause()
            # change the form, then load the profile back
            app.screen.query_one("#port", Input).value = "9999"
            await pilot.press("ctrl+s", "ctrl+p")
            await pilot.pause()
            await pilot.click("#load")
            await pilot.pause()
            self.assertIsInstance(app.screen, ConfigurationScreen)
            self.assertEqual(app.screen.query_one("#port", Input).value, "1502")
            # delete with confirmation
            await pilot.press("ctrl+p")
            await pilot.pause()
            await pilot.press("delete")
            await pilot.pause()
            self.assertIsInstance(app.screen, ConfirmScreen)
            await pilot.press("y")
            await pilot.pause()
            self.assertFalse((self.paths.connections_dir / "bench_gateway.json").exists())

    async def test_lost_connection_is_shown(self) -> None:
        import asyncio as aio

        async def handle(reader, writer):
            await aio.sleep(0.3)
            writer.close()

        server = await aio.start_server(handle, "127.0.0.1", 0)
        async with server:
            app = ModbusUtilityApp(self.paths)
            async with app.run_test(size=(130, 45)) as pilot:
                await pilot.press("5")
                await pilot.pause()
                app.screen.query_one("#host", Input).value = "127.0.0.1"
                app.screen.query_one("#port", Input).value = str(server.sockets[0].getsockname()[1])
                await pilot.press("f8")
                await self._wait(pilot, lambda: app.connection.state.value == "lost", tries=60)
                self.assertEqual(app.connection.state.value, "lost")
                await pilot.pause(0.3)
                from modbus_utility.ui.widgets import ConnectionStatus

                self.assertIn("LOST", str(app.screen.query_one(ConnectionStatus).render()))



@unittest.skipIf(textual is None, "textual not installed - run inside .venv")
class ScannerUiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = DataPaths(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def _wait(self, pilot, predicate, tries: int = 100) -> None:
        for _ in range(tries):
            if predicate():
                return
            await pilot.pause(0.05)

    async def test_scan_without_connection_explains(self) -> None:
        from modbus_utility.ui.scanner import ScannerScreen

        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.press("f3")
            await pilot.pause()
            self.assertIsInstance(app.screen, ScannerScreen)
            await pilot.press("ctrl+r")
            await pilot.pause()
            self.assertIn("Not connected", str(app.screen.query_one("#scan-notes").render()))

    async def test_invalid_scan_settings(self) -> None:
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.press("f3")
            await pilot.pause()
            app.screen.query_one("#end_unit", Input).value = "300"
            await pilot.press("ctrl+r")
            await pilot.pause()
            self.assertIn("Cannot start", str(app.screen.query_one("#scan-notes").render()))

    async def test_connected_scan_stop_export(self) -> None:
        from textual.widgets import DataTable

        from fakes import fake_tcp_device

        async with fake_tcp_device(units=(2, 4)) as port:
            app = ModbusUtilityApp(self.paths)
            async with app.run_test(size=(140, 45)) as pilot:
                await pilot.press("2")
                await pilot.pause()
                app.screen.query_one("#host", Input).value = "127.0.0.1"
                app.screen.query_one("#port", Input).value = str(port)
                await pilot.press("f8")
                await self._wait(pilot, lambda: app.connection.connected)
                await pilot.press("f3")
                await pilot.pause()
                scr = app.screen
                scr.query_one("#limit_range", Checkbox).value = True
                scr.query_one("#end_unit", Input).value = "6"
                scr.query_one("#auto_sweep", Checkbox).value = False
                scr.query_one("#timeout", Input).value = "50"
                scr.query_one("#delay", Input).value = "0"
                await pilot.press("ctrl+r")
                await self._wait(pilot, lambda: app.scan_summary is not None and app.scan_summary.duration_s > 0)
                await pilot.pause(0.2)
                self.assertEqual(app.scan_summary.confirmed, 2)
                table = scr.query_one("#scan-table", DataTable)
                self.assertEqual(table.row_count, 6)  # all scanned IDs
                found = scr.query_one("#found-table", DataTable)
                self.assertEqual(found.row_count, 2)  # responded devices only
                self.assertEqual([str(found.get_row_at(i)[0]) for i in range(2)], ["2", "4"])
                self.assertIn("Responded: 2", scr.query_one("#found-pane").border_title)
                await pilot.press("ctrl+e")
                await pilot.pause()
                self.assertEqual(len(list(self.paths.scans_dir.glob("scan-*.csv"))), 1)
                # long scan, then stop
                scr.query_one("#end_unit", Input).value = "247"
                await pilot.press("ctrl+r")
                await pilot.pause(0.3)
                await pilot.press("ctrl+x")
                await self._wait(pilot, lambda: scr.scanner is None)
                self.assertTrue(app.scan_summary.stopped)
                self.assertLess(app.scan_summary.done, 247)
                # settings persisted
                self.assertEqual(app.settings.scan.end_unit, 247)

    async def test_multi_host_scan_without_f8(self) -> None:
        from fakes import fake_tcp_device

        async with fake_tcp_device(units=(1,)) as port:
            app = ModbusUtilityApp(self.paths)
            app.settings.for_mode(CommunicationMode.MODBUS_TCP).port = port
            async with app.run_test(size=(140, 45)) as pilot:
                await pilot.press("f3")
                await pilot.pause()
                scr = app.screen
                scr.query_one("#tcp_hosts", Input).value = "127.0.0.1, localhost"
                scr.query_one("#limit_range", Checkbox).value = True
                scr.query_one("#end_unit", Input).value = "2"
                scr.query_one("#auto_sweep", Checkbox).value = False
                scr.query_one("#timeout", Input).value = "50"
                await pilot.press("ctrl+r")
                await self._wait(pilot, lambda: app.scan_summary is not None and app.scan_summary.duration_s > 0)
                self.assertEqual(app.scan_summary.total, 4)
                self.assertEqual(app.scan_summary.confirmed, 2)
                self.assertFalse(app.connection.connected, "multi-host scans use their own connections")


@unittest.skipIf(textual is None, "textual not installed - run inside .venv")
class SimulationUiTests(unittest.IsolatedAsyncioTestCase):
    """Stage 4-6 pages driven end to end against the built-in simulator (--simulate)."""

    def setUp(self) -> None:
        from modbus_utility.core.simulator import reset_simulation

        reset_simulation()
        self.addCleanup(reset_simulation)
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = DataPaths(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def _wait(self, pilot, predicate, tries: int = 100) -> None:
        for _ in range(tries):
            if predicate():
                return
            await pilot.pause(0.05)

    async def _connect(self, app, mode) -> None:
        self.assertTrue(await app.connect_mode(mode, app.settings.for_mode(mode)))

    async def test_scan_then_change_id_with_password(self) -> None:
        from textual.widgets import RichLog

        from modbus_utility.ui.scanner import ScannerScreen
        from modbus_utility.ui.unit_id import UnitIdScreen
        from modbus_utility.ui.widgets import ConfirmScreen

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(140, 45)) as pilot:
            await self._connect(app, CommunicationMode.MODBUS_RTU)
            self.assertIn("SIMULATED", app.connection.link.description)
            await pilot.press("f3")
            await pilot.pause()
            scanner = app.screen
            self.assertIsInstance(scanner, ScannerScreen)
            scanner.query_one("#limit_range", Checkbox).value = True
            scanner.query_one("#end_unit", Input).value = "20"
            scanner.query_one("#auto_sweep", Checkbox).value = False
            scanner.query_one("#timeout", Input).value = "50"
            await pilot.press("ctrl+r")
            await self._wait(pilot, lambda: scanner.scanner is None and app.scan_summary is not None
                             and app.scan_summary.done == 20)
            self.assertEqual(sorted(r.unit for r in app.scan_results if r.confirmed), [1, 5, 17])
            found = scanner.query_one("#found-table")
            self.assertEqual(found.row_count, 3)  # responded devices: 1, 5, 17
            found.focus()
            found.move_cursor(row=1)
            await pilot.press("ctrl+u")
            await pilot.pause()
            screen = app.screen
            self.assertIsInstance(screen, UnitIdScreen)
            self.assertEqual(screen.query_one("#current_id", Input).value, "5")
            screen.query_one("#profile", Select).value = "Example - Password unlock then save"
            await pilot.pause()
            screen.query_one("#new_id", Input).value = "17"
            screen.query_one("#password", Input).value = "1234"
            await pilot.press("ctrl+b")
            await pilot.pause()
            preview = str(screen.query_one("#uid-preview").render())
            self.assertIn("DUPLICATE", preview)  # 17 was found by the scan
            self.assertIn("** **", preview)
            self.assertNotIn("12 34", preview)
            # duplicate: cancel at the confirmation
            await pilot.press("ctrl+r")
            await self._wait(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            self.assertIn("ALREADY ANSWERS", str(app.screen.query_one("Static").render()))
            await pilot.press("n")
            await self._wait(pilot, lambda: not screen.busy)
            log = "\n".join(str(line.text) for line in screen.query_one("#uid-log", RichLog).lines)
            self.assertIn("nothing was sent", log)
            # now a free ID, confirm
            screen.query_one("#new_id", Input).value = "77"
            await pilot.press("ctrl+r")
            await self._wait(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            await pilot.press("y")
            await self._wait(pilot, lambda: not screen.busy and screen.executor is None, tries=200)
            log = "\n".join(str(line.text) for line in screen.query_one("#uid-log", RichLog).lines)
            self.assertIn("VERIFIED", log)
            self.assertEqual(screen.query_one("#current_id", Input).value, "77")
            text = app.log_file.read_text()
            self.assertIn("5 -> 77: verified", text)
            self.assertNotIn("12 34", text)  # password never logged
            self.assertNotIn("1234", text)
            for record in app.traffic:
                self.assertNotIn("12 34", record.hex())

    async def test_main_menu_scan_button_and_connect_from_scanner(self) -> None:
        from textual.widgets import Select

        from modbus_utility.ui.scanner import ScannerScreen

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            await pilot.click("#tool-scan")
            await pilot.pause()
            scanner = app.screen
            self.assertIsInstance(scanner, ScannerScreen)
            scanner.query_one("#scan-mode", Select).value = "modbus_tcp"
            await pilot.pause()
            await pilot.press("f8")
            await self._wait(pilot, lambda: app.connection.connected)
            self.assertEqual(app.connection.mode, CommunicationMode.MODBUS_TCP)
            await pilot.pause()
            self.assertIn("Connected", str(scanner.query_one("#conn-summary").render()))
            await pilot.click("#disconnect")
            await self._wait(pilot, lambda: not app.connection.connected)
            await pilot.pause()
            self.assertIn("Saved settings", str(scanner.query_one("#conn-summary").render()))
            await pilot.press("escape")
            await pilot.pause()
            await pilot.click("#tool-unit-id")
            await pilot.pause()
            self.assertEqual(type(app.screen).__name__, "UnitIdScreen")

    async def _scanner(self, app, pilot, end_unit: str):
        await self._connect(app, CommunicationMode.MODBUS_RTU)
        await pilot.press("f3")
        await pilot.pause()
        scr = app.screen
        scr.query_one("#limit_range", Checkbox).value = True
        scr.query_one("#end_unit", Input).value = end_unit
        scr.query_one("#timeout", Input).value = "50"
        scr.query_one("#retries", Input).value = "0"
        scr.query_one("#delay", Input).value = "0"
        await pilot.pause()
        return scr

    async def test_auto_sweep_finds_other_baud_and_offers_save(self) -> None:
        from textual.widgets import DataTable

        from modbus_utility.core.simulator import SimulatedLink
        from modbus_utility.ui.widgets import ConfirmScreen

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(140, 45)) as pilot:
            SimulatedLink.shared_bus.devices[0].baudrate = 19200
            SimulatedLink.shared_bus.devices[1].baudrate = 19200
            scr = await self._scanner(app, pilot, "6")
            self.assertFalse(scr.query_one("#start_unit", Input).disabled)
            await pilot.press("ctrl+r")
            await self._wait(pilot, lambda: isinstance(app.screen, ConfirmScreen), tries=200)
            self.assertIsInstance(app.screen, ConfirmScreen)
            self.assertIn("19200 baud", str(app.screen.query_one("Static").render()))
            self.assertEqual(app.connection.baudrate, 19200)
            self.assertEqual(app.scan_summary.found_steps, ["19200 baud, FC03"])
            self.assertEqual(len(app.scan_summary.tried), 16, "every combination was scanned")
            found = scr.query_one("#found-table", DataTable)
            self.assertEqual([str(found.get_row_at(i)[0]) for i in range(found.row_count)], ["1", "5"])
            self.assertEqual(str(found.get_row_at(0)[2]), "19200/FC03")
            # 6 IDs x 16 steps, minus IDs 1 + 5 not asked again at 19200 with FC04/01/02
            self.assertEqual(scr.query_one("#scan-table", DataTable).row_count, 6 * 16 - 6)
            await pilot.press("y")
            await pilot.pause()
            self.assertEqual(app.settings.for_mode(CommunicationMode.MODBUS_RTU).baudrate, 19200)
            self.assertIn("19200", app.store.path.read_text())

    async def test_devices_at_two_baud_rates(self) -> None:
        from textual.widgets import DataTable

        from modbus_utility.core.simulator import SimulatedLink
        from modbus_utility.ui.unit_id import UnitIdScreen

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(140, 45)) as pilot:
            SimulatedLink.shared_bus.devices[0].baudrate = 19200  # unit 1 at 19200, unit 5 at 9600
            scr = await self._scanner(app, pilot, "6")
            await pilot.press("ctrl+r")
            await self._wait(pilot, lambda: scr.scanner is None and app.scan_summary is not None
                             and app.scan_summary.duration_s > 0, tries=300)
            await pilot.pause(0.3)
            self.assertEqual(app.scan_summary.found_steps, ["9600 baud, FC03", "19200 baud, FC03"])
            self.assertIn("different baud rates", str(scr.query_one("#scan-notes").render()))
            self.assertEqual(app.connection.baudrate, 9600, "link back at the original baud rate")
            found = scr.query_one("#found-table", DataTable)
            rows = [(str(found.get_row_at(i)[0]), str(found.get_row_at(i)[2])) for i in range(found.row_count)]
            self.assertEqual(rows, [("5", "9600/FC03"), ("1", "19200/FC03")])
            found.focus()
            found.move_cursor(row=1)
            await pilot.press("ctrl+u")
            await self._wait(pilot, lambda: isinstance(app.screen, UnitIdScreen))
            self.assertEqual(app.connection.baudrate, 19200, "Change Unit ID switched to the device's baud rate")
            self.assertEqual(app.screen.query_one("#current_id", Input).value, "1")

    async def test_custom_prompt_after_sweep_found_nothing(self) -> None:
        from modbus_utility.core.simulator import SimulatedLink
        from modbus_utility.ui.scanner import CustomScanScreen
        from modbus_utility.ui.widgets import ConfirmScreen

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(140, 45)) as pilot:
            for dev in SimulatedLink.shared_bus.devices:
                dev.baudrate = 1200
            scr = await self._scanner(app, pilot, "2")
            await pilot.press("ctrl+r")
            await self._wait(pilot, lambda: isinstance(app.screen, CustomScanScreen), tries=300)
            self.assertIsInstance(app.screen, CustomScanScreen)
            self.assertEqual(len(app.scan_summary.tried), 16)
            self.assertEqual(app.connection.baudrate, 9600, "baud rate restored after the sweep")
            self.assertIn("Nothing answered", str(app.screen.query_one("#custom-message").render()))
            baud = app.screen.query_one("#custom_baud", Input)
            baud.focus()
            baud.value = "7"
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("not a baud rate", str(app.screen.query_one("#custom-error").render()))
            baud.value = "1200"
            await pilot.press("enter")
            await self._wait(pilot, lambda: isinstance(app.screen, ConfirmScreen), tries=300)
            self.assertIsInstance(app.screen, ConfirmScreen)
            self.assertEqual([r.unit for r in app.scan_results if r.confirmed], [1])
            self.assertEqual(app.scan_summary.steps_total, 1)
            await pilot.press("n")
            await pilot.pause()
            self.assertEqual(app.connection.baudrate, 1200, "the live link stays where the device answered")
            self.assertEqual(app.settings.for_mode(CommunicationMode.MODBUS_RTU).baudrate, 9600)
            self.assertIs(app.screen, scr)

    async def test_quit_while_sweep_runs(self) -> None:
        from modbus_utility.core.simulator import SimulatedLink

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(140, 45)) as pilot:
            SimulatedLink.shared_bus.devices[:] = []
            await self._connect(app, CommunicationMode.MODBUS_RTU)
            await pilot.press("f3")
            await pilot.pause()
            await pilot.press("ctrl+r")
            await pilot.pause(0.5)
            self.assertIsNotNone(app.screen.scanner)
            self.assertEqual(app.scan_summary.steps_total, 16)
        # leaving run_test without an exception = the cancelled scan did not touch the removed page

    async def test_options_popup_lists_function_keys(self) -> None:
        from textual.widgets import Footer

        from modbus_utility.ui.scanner import ScannerScreen
        from modbus_utility.ui.widgets import OptionsScreen

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(120, 38)) as pilot:
            await pilot.pause()
            shown = {key for key, active in app.screen.active_bindings.items() if active.binding.show}
            self.assertIn("o", shown)
            self.assertFalse([k for k in shown if k.startswith("f") and k[1:].isdigit()], shown)
            await pilot.press("o")
            await pilot.pause()
            self.assertIsInstance(app.screen, OptionsScreen)
            keys = [e[0] for e in app.screen.entries]
            self.assertEqual(keys, ["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F9", "F10"])
            await pilot.press("down", "down", "enter")  # F3 Scan
            await pilot.pause(0.3)
            self.assertIsInstance(app.screen, ScannerScreen)
            await pilot.press("f12")
            await pilot.pause()
            self.assertIn("F8", [e[0] for e in app.screen.entries], "page F-keys are listed too")
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, ScannerScreen)
            self.assertTrue(app.screen.query(Footer))

    async def test_unit_id_requires_connection(self) -> None:
        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.press("f9")
            await pilot.pause()
            app.screen.query_one("#new_id", Input).value = "3"
            await pilot.press("ctrl+b")
            await pilot.pause()
            self.assertIn("not connected", str(app.screen.query_one("#uid-preview").render()))

    async def test_profile_library_crud_import_export(self) -> None:
        from textual.widgets import DataTable, TextArea

        from modbus_utility.ui.profile_manager import (
            NamePromptScreen,
            PathPromptScreen,
            ProfileEditorScreen,
            ProfileManagerScreen,
        )
        from modbus_utility.ui.widgets import ConfirmScreen

        export_dir = Path(self.tmp.name) / "share"
        export_dir.mkdir()
        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(150, 50)) as pilot:
            await pilot.press("f6")
            await pilot.pause()
            lib = app.screen
            self.assertIsInstance(lib, ProfileManagerScreen)
            table = lib.query_one("#pm-table", DataTable)
            self.assertEqual(table.row_count, 3)  # shipped examples
            # search
            lib.query_one("#search", Input).value = "vendor"
            await pilot.pause()
            self.assertEqual(table.row_count, 1)
            lib.query_one("#search", Input).value = ""
            await pilot.pause()
            # new profile with a password, via the editor
            await pilot.press("ctrl+n")
            await pilot.pause()
            ed = app.screen
            self.assertIsInstance(ed, ProfileEditorScreen)
            ed.query_one("#name", Input).value = "Plant meter"
            ed.query_one("#manufacturer", Input).value = "ACME"
            ed.query_one("#auth", Select).value = "register_sequence"
            ed.query_one("#pw_encoding", Select).value = "hex"
            ed.query_one("#pw_length", Input).value = "2"
            ed.query_one("#pw_value", Input).value = "BEEF"
            ed.query_one("#procedure", TextArea).text = "[{]"
            await pilot.press("ctrl+s")
            await pilot.pause()
            self.assertIsInstance(app.screen, ProfileEditorScreen)  # invalid JSON -> not saved
            self.assertIn("invalid JSON", str(ed.query_one("#pe-message").render()))
            ed.query_one("#procedure", TextArea).text = (
                '[{"type": "modbus_write", "register": 10, "values": "[PASSWORD]"},'
                ' {"type": "modbus_write", "register": 11, "values": "[NEW_ID:u16]"}]')
            await pilot.press("ctrl+b")
            await pilot.pause()
            message = str(ed.query_one("#pe-message").render())
            self.assertIn("valid", message)
            self.assertNotIn("BE EF", message)
            await pilot.press("ctrl+s")
            await pilot.pause()
            self.assertIs(app.screen, lib)
            self.assertEqual(table.row_count, 4)
            saved = self.paths.profiles_dir / "Plant_meter.txt"
            self.assertIn("BEEF", saved.read_text())
            # export without password (default), then with
            lib.query_one("#search", Input).value = "plant"
            await pilot.pause()
            await pilot.press("ctrl+w")
            await pilot.pause()
            self.assertIsInstance(app.screen, PathPromptScreen)
            app.screen.query_one("#path", Input).value = str(export_dir)
            await pilot.press("enter")
            await pilot.pause()
            exported = export_dir / "Plant_meter.txt"
            self.assertTrue(exported.exists())
            self.assertNotIn("BEEF", exported.read_text())
            # duplicate
            await pilot.press("ctrl+d")
            await pilot.pause()
            self.assertIsInstance(app.screen, NamePromptScreen)
            app.screen.query_one("#name", Input).value = "Plant meter 2"
            await pilot.press("enter")
            await pilot.pause()
            self.assertTrue((self.paths.profiles_dir / "Plant_meter_2.txt").exists())
            # delete the original (confirm), then import the exported copy back
            lib.query_one("#search", Input).value = "plant meter"
            await pilot.pause()
            table.move_cursor(row=0)
            table.focus()
            await pilot.press("delete")
            await pilot.pause()
            self.assertIsInstance(app.screen, ConfirmScreen)
            await pilot.press("y")
            await pilot.pause()
            self.assertFalse(saved.exists())
            await pilot.press("ctrl+o")
            await pilot.pause()
            app.screen.query_one("#path", Input).value = str(exported)
            await pilot.press("enter")
            await pilot.pause()
            self.assertTrue(saved.exists())
            self.assertIn("Imported", str(lib.query_one("#pm-message").render()))
            # an invalid file is rejected with reasons
            bad = export_dir / "bad.txt"
            bad.write_text('{"format": "modbus-utility/device-profile", "version": 1, "name": "x", "procedure": 5}')
            await pilot.press("ctrl+o")
            await pilot.pause()
            app.screen.query_one("#path", Input).value = str(bad)
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("rejected", str(lib.query_one("#pm-message").render()))
            # examples cannot be deleted
            lib.query_one("#search", Input).value = "example"
            await pilot.pause()
            table.focus()
            await pilot.press("delete")
            await pilot.pause()
            self.assertIs(app.screen, lib)

    async def test_hex_builder_build_and_send(self) -> None:
        from textual.widgets import RichLog

        from modbus_utility.ui.command_builder import HexBuilderScreen
        from modbus_utility.ui.widgets import ConfirmScreen

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(150, 50)) as pilot:
            await pilot.press("f7")
            await pilot.pause()
            hb = app.screen
            self.assertIsInstance(hb, HexBuilderScreen)
            self.assertIn("01 06 00 00 00 02 08 0B", str(hb.query_one("#hb-packet").render()))
            hb.query_one("#template", Input).value = "[CURRENT_ID] 41 [PASSWORD] [NEW_ID] [CRC16]"
            hb.query_one("#password", Input).value = "1234"
            hb.query_one("#current_id", Input).value = "17"
            hb.query_one("#new_id", Input).value = "30"
            await pilot.pause()
            packet = str(hb.query_one("#hb-packet").render())
            self.assertIn("11 41 ** ** ** ** 1E", packet)
            hb.query_one("#template", Input).value = "[bad"
            await pilot.pause()
            self.assertIn("✖", str(hb.query_one("#hb-packet").render()))
            await pilot.press("ctrl+r")  # not built, not connected: nothing happens
            await pilot.pause()
            self.assertIs(app.screen, hb)
            await self._connect(app, CommunicationMode.MODBUS_RTU)
            hb.query_one("#template", Input).value = "[CURRENT_ID] 41 [PASSWORD] [NEW_ID] [CRC16]"
            hb.query_one("#expect", Select).value = "pattern"
            hb.query_one("#pattern", Input).value = "11 41 00 1E ..."
            await pilot.pause()
            await pilot.press("ctrl+r")
            await self._wait(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            await pilot.press("y")
            await self._wait(pilot, lambda: not hb.sending)
            log = "\n".join(str(line.text) for line in hb.query_one("#hb-log", RichLog).lines)
            self.assertIn("TX 11 41 ** ** ** **", log)
            self.assertIn("✔ matches", log)
            self.assertNotIn("31 32 33 34", log)

    async def test_raw_terminal_send_receive_views(self) -> None:
        from textual.widgets import RichLog

        from modbus_utility.ui.raw_terminal import RawTerminalScreen

        app = ModbusUtilityApp(self.paths, simulate=True)
        async with app.run_test(size=(150, 45)) as pilot:
            await self._connect(app, CommunicationMode.RAW_TCP)
            await pilot.press("f4")
            await pilot.pause()
            rt = app.screen
            self.assertIsInstance(rt, RawTerminalScreen)
            log = rt.query_one("#rt-view", RichLog)

            def lines() -> str:
                return "\n".join(str(line.text) for line in log.lines)

            rt.query_one("#tx", Input).value = "zz"
            await pilot.pause()
            self.assertIn("✖", str(rt.query_one("#tx-preview").render()))
            rt.query_one("#tx", Input).value = "3F C0 00 00"
            await pilot.press("enter")
            await self._wait(pilot, lambda: "RX [   4] 3F C0 00 00" in lines())
            self.assertIn("TX [   4] 3F C0 00 00", lines())
            rt.query_one("#view", Select).value = "float32"
            await self._wait(pilot, lambda: "RX [   4] 1.5" in lines())
            self.assertIn("RX [   4] 1.5", lines())
            rt.query_one("#tx_format", Select).value = "ascii"
            rt.query_one("#line_end", Select).value = "crlf"
            rt.query_one("#tx_checksum", Select).value = "sum8"
            rt.query_one("#tx", Input).value = "AT"
            await pilot.pause()
            self.assertIn("41 54 0D 0A AC", str(rt.query_one("#tx-preview").render()))
            await pilot.press("enter")
            rt.query_one("#view", Select).value = "ascii"
            await self._wait(pilot, lambda: "RX [   5] AT\\r\\n\\xAC" in lines())
            self.assertIn("RX [   5] AT\\r\\n\\xAC", lines())
            self.assertIn("RX 9 B / 2 pkt", str(rt.query_one("#rt-counters").render()))
            await pilot.press("up")
            self.assertEqual(rt.query_one("#tx", Input).value, "AT")
            await pilot.press("ctrl+l")
            await pilot.pause()
            self.assertEqual(lines(), "")
            self.assertIn("RX 0 B", str(rt.query_one("#rt-counters").render()))


if __name__ == "__main__":
    unittest.main()
