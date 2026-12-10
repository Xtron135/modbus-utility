"""Tests for settings validation and persistence (stdlib only)."""

from __future__ import annotations

import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modbus_utility.config.paths import DataPaths, default_data_dir  # noqa: E402
from modbus_utility.config.settings import (  # noqa: E402
    AppSettings,
    SerialSettings,
    SettingsStore,
    TcpSettings,
    is_valid_host,
)
from modbus_utility.core.modes import CommunicationMode  # noqa: E402

logging.getLogger("modbus_utility").addHandler(logging.NullHandler())


class ValidationTests(unittest.TestCase):
    def test_serial_defaults_valid(self) -> None:
        self.assertEqual(SerialSettings().validate(), [])

    def test_serial_invalid_values(self) -> None:
        s = SerialSettings(baudrate=10, bytesize=9, parity="X", stopbits=3.0, read_timeout=0, rs485_direction="?")
        self.assertEqual(len(s.validate()), 6)

    def test_one_and_half_stop_bits_needs_five_data_bits(self) -> None:
        self.assertTrue(SerialSettings(stopbits=1.5, bytesize=8).validate())
        self.assertFalse(SerialSettings(stopbits=1.5, bytesize=5).validate())

    def test_tcp(self) -> None:
        self.assertEqual(TcpSettings().validate(), [])
        self.assertTrue(TcpSettings(port=0).validate())
        self.assertTrue(TcpSettings(port=70000).validate())
        self.assertTrue(TcpSettings(host="").validate())
        self.assertTrue(TcpSettings(connect_timeout=-1).validate())

    def test_hosts(self) -> None:
        for good in ("192.168.1.10", "10.0.0.1", "plc-01.local", "fe80::1", "localhost"):
            self.assertTrue(is_valid_host(good), good)
        for bad in ("", "192.168.1.300", "bad host", "-x.com", "a..b"):
            self.assertFalse(is_valid_host(bad), bad)

    def test_summaries(self) -> None:
        self.assertEqual(SerialSettings(port="COM3", baudrate=19200, parity="E").summary(), "COM3  19200 8E1")
        self.assertEqual(TcpSettings(host="fe80::1", port=502).summary(), "[fe80::1]:502")


class ModeTests(unittest.TestCase):
    def test_five_modes_in_menu_order(self) -> None:
        self.assertEqual([m.info.number for m in CommunicationMode], [1, 2, 3, 4, 5])
        self.assertEqual(sum(m.is_serial for m in CommunicationMode), 3)
        self.assertEqual(CommunicationMode.from_key("raw_tcp"), CommunicationMode.RAW_TCP)

    def test_defaults_per_mode(self) -> None:
        settings = AppSettings()
        self.assertIsInstance(settings.for_mode(CommunicationMode.MODBUS_RTU), SerialSettings)
        self.assertEqual(settings.for_mode(CommunicationMode.MODBUS_TCP).port, 502)  # type: ignore[union-attr]
        self.assertEqual(settings.for_mode(CommunicationMode.RAW_TCP).port, 4001)  # type: ignore[union-attr]


class PersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "settings.json"
        self.store = SettingsStore(self.path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_missing_file_gives_defaults(self) -> None:
        settings, warnings = self.store.load()
        self.assertEqual(settings.modes, {})
        self.assertEqual(warnings, [])

    def test_round_trip(self) -> None:
        s = AppSettings(last_mode="modbus_rtu")
        s.modes["modbus_rtu"] = SerialSettings(port="/dev/ttyUSB0", baudrate=19200, parity="E")
        s.modes["modbus_tcp"] = TcpSettings(host="10.0.0.5", port=1502)
        self.store.save(s)
        loaded, warnings = self.store.load()
        self.assertEqual(warnings, [])
        self.assertEqual(loaded.last_mode, "modbus_rtu")
        self.assertEqual(loaded.modes["modbus_rtu"], s.modes["modbus_rtu"])
        self.assertEqual(loaded.modes["modbus_tcp"], s.modes["modbus_tcp"])
        self.assertEqual(list(Path(self.tmp.name).glob(".settings-*")), [], "temp file left behind")

    def test_refuses_to_save_invalid(self) -> None:
        s = AppSettings()
        s.modes["modbus_tcp"] = TcpSettings(port=0)
        with self.assertRaises(ValueError):
            self.store.save(s)
        self.assertFalse(self.path.exists())

    def test_corrupt_file_is_backed_up(self) -> None:
        self.path.write_text("{not json")
        settings, warnings = self.store.load()
        self.assertEqual(settings.modes, {})
        self.assertTrue(warnings)
        self.assertEqual(len(list(Path(self.tmp.name).glob("settings.json.corrupt-*"))), 1)

    def test_bad_values_fall_back_per_mode(self) -> None:
        self.path.write_text(json.dumps({
            "schema_version": 1,
            "last_mode": "nonsense",
            "modes": {
                "modbus_rtu": {"port": "COM4", "baudrate": "fast"},
                "modbus_tcp": {"host": "192.168.1.300", "port": 502},
                "raw_tcp": {"host": "10.1.1.1", "port": 4001, "connect_timeout": 2, "extra_key": 1},
                "future_mode": {},
            },
        }))
        settings, warnings = self.store.load()
        self.assertIsNone(settings.last_mode)
        self.assertEqual(settings.modes["modbus_rtu"].port, "COM4")  # type: ignore[union-attr]
        self.assertEqual(settings.modes["modbus_rtu"].baudrate, 9600)  # type: ignore[union-attr]
        self.assertEqual(settings.modes["modbus_tcp"], TcpSettings(port=502))
        self.assertEqual(settings.modes["raw_tcp"].connect_timeout, 2.0)  # type: ignore[union-attr]
        self.assertNotIn("future_mode", settings.modes)
        self.assertGreaterEqual(len(warnings), 4)


class DataPathTests(unittest.TestCase):
    def test_override_env(self) -> None:
        self.assertEqual(default_data_dir({"MODBUS_UTILITY_HOME": "/data/mu"}, "linux"), Path("/data/mu"))

    def test_platform_defaults(self) -> None:
        self.assertEqual(default_data_dir({"APPDATA": r"C:\Users\x\AppData\Roaming"}, "win32").name, "ModbusUtility")
        self.assertEqual(default_data_dir({"XDG_DATA_HOME": "/x"}, "linux"), Path("/x/modbus-utility"))

    def test_ensure_creates_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = DataPaths(Path(tmp) / "mu").ensure()
            self.assertTrue(paths.profiles_dir.is_dir())
            self.assertTrue(paths.logs_dir.is_dir())

    def test_user_data_not_in_source_tree(self) -> None:
        src = Path(__file__).resolve().parents[1] / "modbus_utility"
        data = default_data_dir({}, sys.platform).resolve()
        self.assertFalse(str(data).startswith(str(src)))


if __name__ == "__main__":
    unittest.main()
