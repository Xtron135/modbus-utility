"""Device profile model, validation and .txt import/export."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modbus_utility.config.device_profiles import (
    PROFILE_FORMAT,
    AuthConfig,
    DeviceProfile,
    DeviceProfileStore,
    ProcedureStep,
    ProfileError,
    examples_dir,
    load_profile_file,
    profile_filename,
    profile_from_dict,
)
from modbus_utility.core.command_builder import PasswordSpec


def make_profile(name: str = "Meter A", password: str = "") -> DeviceProfile:
    return DeviceProfile(
        name=name, manufacturer="ACME", model="M1",
        auth=AuthConfig(method="separate", password_required=True,
                        password=PasswordSpec(encoding="hex", length=2, value=password)),
        parameters={"save_cmd": 0xA5},
        procedure=[
            ProcedureStep(type="modbus_write", name="Unlock", function=6, register=100, values="[PASSWORD]"),
            ProcedureStep(type="modbus_write", name="ID", function=6, register=101, values="[NEW_ID:u16]"),
            ProcedureStep(type="raw", name="Save", template="[CURRENT_ID] 42 [save_cmd] [CRC16]",
                          expect="pattern", pattern="?? 42 00 ..."),
            ProcedureStep(type="delay", delay_ms=500),
        ])


class ValidationTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        p = make_profile(password="1234")
        q, warnings = profile_from_dict(json.loads(p.to_text()))
        self.assertEqual(q, p)
        self.assertEqual(warnings, [])

    def test_examples_are_valid(self) -> None:
        files = sorted(examples_dir().glob("*.txt"))
        self.assertGreaterEqual(len(files), 3)
        for path in files:
            with self.subTest(path=path.name):
                profile, warnings = load_profile_file(path)
                self.assertTrue(profile.example)
                self.assertFalse(profile.has_password, "examples must not ship passwords")
                self.assertTrue(any("example" in w for w in warnings))

    def test_rejects_foreign_and_newer_files(self) -> None:
        for data, text in (([], "object"), ({"format": "other"}, "not a Modbus Utility"),
                           ({"format": PROFILE_FORMAT}, "version"),
                           ({"format": PROFILE_FORMAT, "version": 99}, "newer")):
            with self.subTest(text=text):
                with self.assertRaises(ProfileError) as cm:
                    profile_from_dict(data)
                self.assertIn(text, str(cm.exception))

    def test_missing_fields_get_defaults_unknown_fields_warn(self) -> None:
        data = {"format": PROFILE_FORMAT, "version": 1, "name": "Minimal", "colour": "red",
                "procedure": [{"type": "modbus_write", "register": 7, "values": "[NEW_ID:u16]", "extra": 1}]}
        p, warnings = profile_from_dict(data)
        self.assertEqual(p.procedure[0].function, 6)
        self.assertEqual(p.verify.function, 3)
        self.assertTrue(any("colour" in w for w in warnings))
        self.assertTrue(any("extra" in w for w in warnings))

    def test_invalid_profiles(self) -> None:
        base = json.loads(make_profile().to_text())
        cases = {
            "bad name": ("name", "../../etc"),
            "type": ("procedure", [{"type": "python", "template": "x"}]),
            "function": ("procedure", [{"type": "modbus_write", "function": 5, "values": "[NEW_ID:u16]"}]),
            "fc06 size": ("procedure", [{"type": "modbus_write", "function": 6, "values": "[NEW_ID:u8]"}]),
            "template": ("procedure", [{"type": "raw", "template": "[NEW_ID] __import__('os')"}]),
            "unknown param": ("procedure", [{"type": "raw", "template": "[CURRENT_ID] [nope] [CRC16]"}]),
            "wrong types": ("timeout_ms", "fast"),
            "empty procedure": ("procedure", []),
            "checksum": ("checksum", "sha1"),
            "target": ("procedure", [{"type": "modbus_write", "values": "[NEW_ID:u16]", "target": "everyone"}]),
            "pattern": ("procedure", [{"type": "raw", "template": "01", "expect": "pattern", "pattern": "zz"}]),
            "id range": ("new_id_max", 300),
        }
        for label, (key, value) in cases.items():
            with self.subTest(label):
                data = json.loads(json.dumps(base))
                data[key] = value
                with self.assertRaises(ProfileError):
                    profile_from_dict(data)
        data = json.loads(json.dumps(base))
        data["auth"]["method"] = "none"
        with self.assertRaises(ProfileError) as cm:
            profile_from_dict(data)
        self.assertIn("PASSWORD", str(cm.exception))

    def test_warnings(self) -> None:
        p = make_profile()
        p.procedure = [ProcedureStep(type="raw", template="01 02")]
        p.auth.method = "none"
        _, warnings = profile_from_dict(json.loads(p.to_text()))
        self.assertTrue(any("NEW_ID" in w for w in warnings))


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store = DeviceProfileStore(root / "DeviceProfile", examples_dir())
        self.outside = root / "export"
        self.outside.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_list_update_delete(self) -> None:
        path = self.store.save(make_profile())
        self.assertEqual(path.name, "Meter_A.txt")
        entries, problems = self.store.list()
        self.assertEqual(problems, [])
        self.assertEqual(entries[0].profile.name, "Meter A")
        self.assertFalse(entries[0].builtin)
        self.assertTrue(any(e.builtin for e in entries))
        with self.assertRaises(FileExistsError):
            self.store.save(make_profile())
        updated = make_profile()
        updated.notes = "changed"
        self.store.save(updated, old_name="Meter A")
        self.assertEqual(self.store.find("meter a").profile.notes, "changed")
        renamed = make_profile("Meter B")
        self.store.save(renamed, old_name="Meter A")
        self.assertIsNone(self.store.find("Meter A"))
        self.store.delete("Meter B")
        self.assertIsNone(self.store.find("Meter B"))
        with self.assertRaises(FileNotFoundError):
            self.store.delete(self.store.list()[0][0].profile.name)  # examples are read-only

    def test_duplicate_example(self) -> None:
        example = next(e for e in self.store.list()[0] if e.builtin)
        copy = self.store.duplicate(example.profile.name, "My meter")
        self.assertFalse(copy.example)
        self.assertFalse(self.store.find("My meter").builtin)
        with self.assertRaises(FileExistsError):
            self.store.duplicate("My meter", example.profile.name)

    def test_export_excludes_password_by_default(self) -> None:
        p = make_profile(password="BEEF")
        path = DeviceProfileStore.export(p, self.outside)
        text = path.read_text()
        self.assertNotIn("BEEF", text)
        self.assertTrue(json.loads(text)["password_excluded"])
        with self.assertRaises(FileExistsError):
            DeviceProfileStore.export(p, self.outside)
        path = DeviceProfileStore.export(p, self.outside / "with_pw", include_password=True)
        self.assertEqual(path.suffix, ".txt")
        self.assertIn("BEEF", path.read_text())

    def test_import(self) -> None:
        path = DeviceProfileStore.export(make_profile(), self.outside)
        profile, _ = self.store.import_file(path)
        self.assertEqual(self.store.find(profile.name).path.parent, self.store.directory)
        with self.assertRaises(FileExistsError):
            self.store.import_file(path)
        self.store.import_file(path, overwrite=True)

    def test_import_rejects_bad_files(self) -> None:
        bad = {
            "notjson.txt": "hello",
            "binary.txt": b"\xff\xfe\x00",
            "wrong.txt": json.dumps({"format": "x"}),
        }
        for name, content in bad.items():
            path = self.outside / name
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content)
            with self.subTest(name):
                with self.assertRaises(ProfileError):
                    self.store.import_file(path)
        big = self.outside / "big.txt"
        big.write_text(" " * 300_000)
        with self.assertRaises(ProfileError):
            self.store.import_file(big)
        with self.assertRaises(ProfileError):
            self.store.import_file(self.outside / "missing.txt")

    def test_invalid_file_in_library_is_reported(self) -> None:
        self.store.directory.mkdir(parents=True)
        (self.store.directory / "broken.txt").write_text("{")
        entries, problems = self.store.list()
        self.assertTrue(any("broken.txt" in p for p in problems))
        self.assertTrue(entries)  # examples still listed

    def test_filename_sanitising(self) -> None:
        self.assertEqual(profile_filename("Energy Meter A"), "Energy_Meter_A.txt")
        self.assertEqual(profile_filename("../x"), "x.txt")


if __name__ == "__main__":
    unittest.main()
