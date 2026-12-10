"""Text <-> bytes conversions for the raw terminal (no I/O).

Transmit formats turn what the user typed into bytes; receive views turn the
ORIGINAL received bytes into a readable representation. Views never modify
the stored bytes, so switching between them loses nothing.

Byte/word order for multi-byte values (registers are 16-bit words)::

    byte order  word order   32-bit layout of value 0xAABBCCDD
    big         normal       AA BB CC DD   ("ABCD", Modbus default)
    little      swapped      DD CC BB AA   ("DCBA", little-endian)
    little      normal       BB AA DD CC   ("BADC", byte swap)
    big         swapped      CC DD AA BB   ("CDAB", word swap)
"""

from __future__ import annotations

import re
import struct

TX_FORMATS: dict[str, str] = {
    "hex": "HEX bytes: 01 03 0A ff or 01030Aff",
    "ascii": "ASCII text; escapes \\r \\n \\t \\\\ \\xHH",
    "utf8": "UTF-8 text; same escapes as ASCII",
    "decimal": "decimal byte values 0-255: 1 3 10 255",
    "binary": "bits, 8 per byte: 00000001 00000011",
}
LINE_ENDINGS: dict[str, bytes] = {"none": b"", "cr": b"\r", "lf": b"\n", "crlf": b"\r\n"}

#: view name -> (bytes per value, struct code or None for text views)
RX_VIEWS: dict[str, tuple[int, str | None]] = {
    "hex": (1, None),
    "ascii": (1, None),
    "utf8": (1, None),
    "decimal": (1, None),
    "binary": (1, None),
    "uint8": (1, "B"),
    "int8": (1, "b"),
    "uint16": (2, "H"),
    "int16": (2, "h"),
    "uint32": (4, "I"),
    "int32": (4, "i"),
    "float32": (4, "f"),
    "float64": (8, "d"),
}


class EncodeError(ValueError):
    pass


_ESCAPES = {"r": "\r", "n": "\n", "t": "\t", "\\": "\\", "0": "\0", "e": "\x1b"}


def unescape(text: str) -> str:
    """Interpret \\r \\n \\t \\\\ \\0 \\e and \\xHH in typed text."""
    out, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "x":
                hx = text[i + 2:i + 4]
                if not re.fullmatch(r"[0-9A-Fa-f]{2}", hx):
                    raise EncodeError(f"bad escape \\x{hx} (use \\xHH)")
                out.append(chr(int(hx, 16)))
                i += 4
                continue
            if nxt in _ESCAPES:
                out.append(_ESCAPES[nxt])
                i += 2
                continue
            raise EncodeError(f"unknown escape \\{nxt}")
        out.append(ch)
        i += 1
    return "".join(out)


def encode_tx(text: str, fmt: str, line_ending: str = "none") -> bytes:
    """User input -> bytes to transmit. Raises EncodeError with a readable message."""
    if fmt not in TX_FORMATS:
        raise EncodeError(f"unknown format '{fmt}'")
    if line_ending not in LINE_ENDINGS:
        raise EncodeError(f"unknown line ending '{line_ending}'")
    if fmt == "hex":
        cleaned = re.sub(r"0[xX]", "", text)
        cleaned = re.sub(r"[\s,;:]+", "", cleaned)
        if not re.fullmatch(r"[0-9A-Fa-f]*", cleaned):
            bad = re.search(r"[^0-9A-Fa-f]", cleaned)
            raise EncodeError(f"'{bad.group(0) if bad else '?'}' is not a HEX digit")
        if len(cleaned) % 2:
            raise EncodeError("odd number of HEX digits (each byte needs two)")
        data = bytes.fromhex(cleaned)
    elif fmt in ("ascii", "utf8"):
        plain = unescape(text)
        if fmt == "ascii":
            if any(ord(c) > 255 for c in plain):
                raise EncodeError("non-ASCII character - use UTF-8 or \\xHH")
            data = plain.encode("latin-1")
        else:
            data = plain.encode("utf-8")
    elif fmt == "decimal":
        parts = [p for p in re.split(r"[\s,;]+", text.strip()) if p]
        values = []
        for p in parts:
            if not p.isdigit() or int(p) > 255:
                raise EncodeError(f"'{p}' is not a byte value 0-255")
            values.append(int(p))
        data = bytes(values)
    else:  # binary
        bits = re.sub(r"[\s,_]+", "", text)
        if not re.fullmatch(r"[01]*", bits):
            raise EncodeError("binary input may only contain 0 and 1")
        if len(bits) % 8:
            raise EncodeError(f"{len(bits)} bits is not a whole number of bytes (8 bits each)")
        data = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    data += LINE_ENDINGS[line_ending]
    if not data:
        raise EncodeError("nothing to send")
    return data


def _ordered(chunk: bytes, byte_order: str, word_order: str) -> bytes:
    """Re-arrange one value's bytes into big-endian according to byte/word order."""
    if len(chunk) == 1:
        return chunk
    words = [chunk[i:i + 2] for i in range(0, len(chunk), 2)]
    if byte_order == "little":
        words = [w[::-1] for w in words]
    if word_order == "swapped":
        words = words[::-1]
    return b"".join(words)


def _fmt_float(value: float) -> str:
    if value != value:  # NaN
        return "NaN"
    if value in (float("inf"), float("-inf")):
        return "inf" if value > 0 else "-inf"
    return f"{value:.7g}"


def decode(data: bytes, view: str, byte_order: str = "big", word_order: str = "normal") -> str:
    """Render bytes in a view. Incomplete trailing bytes are reported, not dropped silently."""
    if view not in RX_VIEWS:
        raise ValueError(f"unknown view '{view}'")
    if byte_order not in ("big", "little") or word_order not in ("normal", "swapped"):
        raise ValueError("byte order must be big/little and word order normal/swapped")
    if view == "hex":
        return data.hex(" ").upper()
    if view == "ascii":
        return ascii_view(data)
    if view == "utf8":
        return printable(data.decode("utf-8", errors="replace"))
    if view == "decimal":
        return " ".join(str(b) for b in data)
    if view == "binary":
        return " ".join(f"{b:08b}" for b in data)
    size, code = RX_VIEWS[view]
    assert code is not None
    values = []
    whole = len(data) - len(data) % size
    for i in range(0, whole, size):
        value = struct.unpack(">" + code, _ordered(data[i:i + size], byte_order, word_order))[0]
        values.append(_fmt_float(value) if code in "fd" else str(value))
    text = " ".join(values)
    if whole != len(data):
        rest = data[whole:].hex(" ").upper()
        text += f"{' ' if text else ''}(+{len(data) - whole} byte{'s' if len(data) - whole > 1 else ''}: {rest})"
    return text


def ascii_view(data: bytes) -> str:
    """Printable ASCII as-is; CR/LF/TAB as \\r \\n \\t; anything else as \\xHH."""
    out = []
    for b in data:
        if 32 <= b < 127 and b != 0x5C:
            out.append(chr(b))
        elif b == 0x5C:
            out.append("\\\\")
        else:
            out.append({0x0D: "\\r", 0x0A: "\\n", 0x09: "\\t"}.get(b, f"\\x{b:02X}"))
    return "".join(out)


def printable(text: str) -> str:
    return "".join(c if c.isprintable() else {"\r": "\\r", "\n": "\\n", "\t": "\\t"}.get(c, f"\\x{ord(c):02X}")
                   if ord(c) < 256 else c for c in text)


def hex_to_ascii(text: str) -> str:
    """'48 65 6C 6C 6F' -> 'Hello' (escapes for non-printables)."""
    return ascii_view(encode_tx(text, "hex"))


def ascii_to_hex(text: str) -> str:
    """'Hello\\r' -> '48 65 6C 6C 6F 0D'."""
    return encode_tx(text, "ascii").hex(" ").upper()
