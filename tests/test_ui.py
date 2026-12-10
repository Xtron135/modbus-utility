"""Headless TUI tests using Textual's pilot. Needs the locked venv (textual installed)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import textual  # noqa: F401
except ImportError:  # pragma: no cover
    textual = None

if textual is not None:
    from textual.widgets import Input, OptionList, Select

    from modbus_utility.config.paths import DataPaths
    from modbus_utility.core.modes import CommunicationMode
    from modbus_utility.core.serial_ports import SerialPortInfo
    from modbus_utility.ui.app import ModbusUtilityApp
    from modbus_utility.ui.configuration import ConfigurationScreen
    from modbus_utility.ui.main_menu import MainMenuScreen
    from modbus_utility.ui.widgets import EventLog, HelpScreen, PlannedFeatureScreen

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
            for key in ("f3", "f4", "f6", "f7"):
                await pilot.press(key)
                await pilot.pause()
                self.assertIsInstance(app.screen, PlannedFeatureScreen, key)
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

    async def test_corrupt_settings_reported_in_event_log(self) -> None:
        self.paths.ensure().settings_file.write_text("garbage")
        app = ModbusUtilityApp(self.paths)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertTrue(any(e.level == "warn" for e in app.events))


if __name__ == "__main__":
    unittest.main()
