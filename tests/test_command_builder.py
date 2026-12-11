"""HEX template engine, password encoding, checksums and response patterns."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modbus_utility.core.checksum import CHECKSUMS, compute_checksum, crc16_modbus_bytes
from modbus_utility.core.command_builder import (
    BuildContext,
    PasswordSpec,
    TemplateError,
    build,
    encode_number,
    masked_hex,
    match_pattern,
    parse_hex,
    parse_template,
    secret_ranges,
    template_fields,
)


class ChecksumTests(unittest.TestCase):
    CHECK = b"123456789"  # standard CRC catalogue check input

    def test_catalogue_check_values(self) -> None:
        self.assertEqual(compute_checksum("crc16_modbus", self.CHECK), bytes.fromhex("374B"))  # 0x4B37 LE
        self.assertEqual(compute_checksum("crc16_modbus_be", self.CHECK), bytes.fromhex("4B37"))
        self.assertEqual(compute_checksum("crc16_ccitt", self.CHECK), bytes.fromhex("29B1"))
        self.assertEqual(compute_checksum("crc16_xmodem", self.CHECK), bytes.fromhex("31C3"))
        self.assertEqual(compute_checksum("crc8", self.CHECK), bytes.fromhex("F4"))

    def test_simple_sums(self) -> None:
        data = bytes([0x01, 0x02, 0xFF])
        self.assertEqual(compute_checksum("sum8", data), b"\x02")
        self.assertEqual(compute_checksum("xor8", data), bytes([0x01 ^ 0x02 ^ 0xFF]))
        self.assertEqual(compute_checksum("lrc", data), bytes([(-0x102) & 0xFF]))
        self.assertEqual(compute_checksum("sum16_be", data), b"\x01\x02")
        self.assertEqual(compute_checksum("sum16_le", data), b"\x02\x01")
        # Modbus ASCII LRC example: 11 03 00 6B 00 03 -> 7E
        self.assertEqual(compute_checksum("lrc", bytes.fromhex("1103006B0003")), b"\x7E")

    def test_unknown_checksum(self) -> None:
        with self.assertRaises(ValueError):
            compute_checksum("md5", b"x")
        self.assertIn("crc16_modbus", CHECKSUMS)


class NumberFormatTests(unittest.TestCase):
    def test_integers(self) -> None:
        self.assertEqual(encode_number(5, "u8"), b"\x05")
        self.assertEqual(encode_number(0x1234, "u16"), b"\x12\x34")
        self.assertEqual(encode_number(0x1234, "u16le"), b"\x34\x12")
        self.assertEqual(encode_number(-2, "i16"), b"\xff\xfe")
        self.assertEqual(encode_number(0x11223344, "u32"), bytes.fromhex("11223344"))
        self.assertEqual(encode_number(0x11223344, "u32le"), bytes.fromhex("44332211"))
        self.assertEqual(encode_number(0x11223344, "u32ws"), bytes.fromhex("33441122"))

    def test_text_formats(self) -> None:
        self.assertEqual(encode_number(7, "ascii"), b"7")
        self.assertEqual(encode_number(7, "ascii3"), b"007")
        self.assertEqual(encode_number(0x2A, "hex2"), b"2A")
        self.assertEqual(encode_number(1234, "bcd2"), b"\x12\x34")
        self.assertEqual(encode_number(5, "bcd1"), b"\x05")

    def test_overflow_rejected(self) -> None:
        for value, fmt in ((256, "u8"), (-1, "u16"), (1000, "ascii2"), (256, "hex2"), (100, "bcd1"), (70000, "u16")):
            with self.subTest(fmt=fmt):
                with self.assertRaises(TemplateError):
                    encode_number(value, fmt)


class TemplateTests(unittest.TestCase):
    def ctx(self, **kw) -> BuildContext:
        base = dict(current_id=1, new_id=42, function=6, register=256, value=10, params={"baud_code": 3})
        base.update(kw)
        return BuildContext(**base)

    def test_modbus_fc06_with_crc(self) -> None:
        built = build("[CURRENT_ID] [FUNCTION] [REGISTER] [NEW_ID:u16] [CRC16]", self.ctx())
        body = bytes.fromhex("01060100002A")
        self.assertEqual(built.data, body + crc16_modbus_bytes(body))
        self.assertFalse(built.sensitive)

    def test_hex_forms_text_and_escapes(self) -> None:
        built = build('AA,0xBB 0CDD "ID=" [NEW_ID:ascii3] "\\r\\n\\x7f"', self.ctx())
        self.assertEqual(built.data, b"\xaa\xbb\x0c\xddID=042\r\n\x7f")

    def test_checksum_start_marker_and_algorithms(self) -> None:
        built = build("02 [CHECKSUM_START] 10 20 [CHECKSUM:sum8] 03", self.ctx())
        self.assertEqual(built.data, bytes([0x02, 0x10, 0x20, 0x30, 0x03]))
        built = build("10 20 [CHECKSUM]", self.ctx(default_checksum="xor8"))
        self.assertEqual(built.data, bytes([0x10, 0x20, 0x30]))
        built = build("01 03 [CRC16_BE]", self.ctx())
        self.assertEqual(built.data[2:], compute_checksum("crc16_modbus_be", b"\x01\x03"))

    def test_parameters(self) -> None:
        self.assertEqual(build("[baud_code] [baud_code:u16]", self.ctx()).data, b"\x03\x00\x03")
        with self.assertRaises(TemplateError):
            build("[unknown_param]", self.ctx())

    def test_password_is_masked(self) -> None:
        built = build("[CURRENT_ID] 41 [PASSWORD] [NEW_ID] [CRC16]", self.ctx(password=b"1234"))
        self.assertTrue(built.sensitive)
        self.assertEqual(built.masked_ranges, ((2, 6),))
        preview = built.hex(mask=True)
        self.assertTrue(preview.startswith("01 41 ** ** ** ** 2A"))
        self.assertNotIn("31 32", preview)
        self.assertIn("31 32 33 34", built.hex(mask=False))
        self.assertIn(("PASSWORD", "** ** ** **"), built.describe())

    def test_errors(self) -> None:
        bad = ["", "GG", "123", "[NEW_ID:u7]", "[CHECKSUM:md5]", '"unterminated', "[NEW_ID", "[CRC16]",
               "[PASSWORD:hex]", "[bad-name]", '"\\q"', "01 ]"]
        for text in bad:
            with self.subTest(text=text):
                with self.assertRaises(TemplateError):
                    build(text, self.ctx(password=b"x"))
        with self.assertRaises(TemplateError):
            build("[PASSWORD]", self.ctx())  # no password configured
        with self.assertRaises(TemplateError):
            build("[NEW_ID]", self.ctx(new_id=None))
        with self.assertRaises(TemplateError):
            build("[NEW_ID]", self.ctx(new_id=300))

    def test_template_fields_and_no_code_execution(self) -> None:
        self.assertEqual(template_fields("[CURRENT_ID] [PASSWORD] [baud_code] [CRC16]"),
                         {"CURRENT_ID", "PASSWORD", "baud_code"})
        # anything that is not HEX, a quoted string or a whitelisted placeholder is rejected
        for text in ("__import__('os')", "[__import__('os').system('x')]", "{0}", "eval(1)"):
            with self.subTest(text=text):
                with self.assertRaises(TemplateError):
                    parse_template(text)

    def test_parse_hex(self) -> None:
        self.assertEqual(parse_hex("01 0a, 0xFF;10"), b"\x01\x0a\xff\x10")
        with self.assertRaises(TemplateError):
            parse_hex("1 2")


class PasswordTests(unittest.TestCase):
    def test_encodings(self) -> None:
        self.assertEqual(PasswordSpec(encoding="ascii").encode("1234"), b"1234")
        self.assertEqual(PasswordSpec(encoding="hex").encode("12 34"), b"\x12\x34")
        self.assertEqual(PasswordSpec(encoding="decimal").encode("4660"), b"\x12\x34")
        self.assertEqual(PasswordSpec(encoding="decimal", length=4).encode("4660"), b"\x00\x00\x12\x34")
        self.assertEqual(PasswordSpec(encoding="decimal_bytes").encode("18 52"), b"\x12\x34")
        self.assertEqual(PasswordSpec(encoding="bcd").encode("1234"), b"\x12\x34")
        self.assertEqual(PasswordSpec(encoding="bcd").encode("123"), b"\x01\x23")

    def test_length_padding_order_transform(self) -> None:
        self.assertEqual(PasswordSpec(encoding="ascii", length=6).encode("12"), b"12\x00\x00\x00\x00")
        self.assertEqual(PasswordSpec(encoding="ascii", length=4, pad_byte=0x20, pad_side="left").encode("12"),
                         b"  12")
        self.assertEqual(PasswordSpec(encoding="hex", byte_order="little").encode("1234"), b"\x34\x12")
        self.assertEqual(PasswordSpec(encoding="hex", transform="invert").encode("00FF"), b"\xff\x00")
        self.assertEqual(PasswordSpec(encoding="hex", transform="xor", xor_key=0x55).encode("00FF"), b"\x55\xaa")

    def test_stored_value_and_errors_hide_secret(self) -> None:
        self.assertEqual(PasswordSpec(encoding="ascii", value="abc").encode(), b"abc")
        cases = [(PasswordSpec(encoding="ascii", length=2), "secret"),
                 (PasswordSpec(encoding="hex"), "zz-secret"),
                 (PasswordSpec(encoding="decimal"), "s3cret"),
                 (PasswordSpec(encoding="decimal", length=1), "99999"),
                 (PasswordSpec(encoding="ascii"), "pässword"),
                 (PasswordSpec(encoding="ascii"), "")]
        for spec, value in cases:
            with self.subTest(value=value):
                with self.assertRaises(TemplateError) as cm:
                    spec.encode(value)
                if value:
                    self.assertNotIn(value, str(cm.exception))

    def test_invalid_spec(self) -> None:
        self.assertTrue(PasswordSpec(encoding="rot13").validate())
        self.assertTrue(PasswordSpec(length=99).validate())
        self.assertTrue(PasswordSpec(transform="add").validate())


class PatternTests(unittest.TestCase):
    def test_patterns(self) -> None:
        self.assertTrue(match_pattern("01 41 00", b"\x01\x41\x00"))
        self.assertFalse(match_pattern("01 41 00", b"\x01\x41\x00\x00"))
        self.assertTrue(match_pattern("?? 41 XX ...", b"\x11\x41\x05\x99\x88"))
        self.assertFalse(match_pattern("?? 41 00 ...", b"\x11\x41\x01"))
        self.assertFalse(match_pattern("01 02 ...", b"\x01"))
        with self.assertRaises(TemplateError):
            match_pattern("... 01", b"\x01")

    def test_masking_helpers(self) -> None:
        self.assertEqual(masked_hex(b"\x01\x02\x03", ((1, 2),)), "01 ** 03")
        self.assertEqual(secret_ranges(b"\x05\x06\x12\x34\x00", (b"\x12\x34",)), ((2, 4),))


if __name__ == "__main__":
    unittest.main()
