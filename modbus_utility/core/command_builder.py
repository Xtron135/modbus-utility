"""Vendor command templates -> bytes (no I/O, no code execution).

A template is a line of tokens separated by spaces or commas:

* HEX bytes:            ``01 06`` or ``0106`` or ``0x01``
* ASCII text:           ``"PWD="``  (escapes: ``\\"`` ``\\\\`` ``\\r`` ``\\n`` ``\\t`` ``\\xHH``)
* Placeholders:         ``[NAME]`` or ``[NAME:format]``
* Checksums:            ``[CRC16]`` ``[CHECKSUM]`` ``[CHECKSUM:sum8]`` - computed over the
                        bytes before it, starting at the last ``[CHECKSUM_START]`` marker
                        (or at the first byte of the packet)

Placeholders (``ID`` values default to 1 byte, register/value to 2 bytes big-endian):

=====================  ======================================================
CURRENT_ID             current Unit ID (aliases: UNIT, DEVICE_ADDRESS)
NEW_ID                 new Unit ID (alias: NEW_UNIT_ID)
PASSWORD               the password, encoded by the profile's password settings
FUNCTION               function code (alias: FUNCTION_CODE)
REGISTER               register address
VALUE                  numeric value
DATA                   data payload given as HEX
<parameter name>       a profile parameter (letters, digits, _), e.g. [baud_code:u8]
=====================  ======================================================

Numeric formats: u8 i8 u16 u16le i16 i16le u32 u32le u32ws i32 i32le i32ws
(ws = word swapped: low 16-bit word first) - ascii (decimal digits), ascii2..ascii5
(zero padded), hex2/hex4 (hex digits as ASCII), bcd1/bcd2 (packed BCD bytes).

Everything is parsed by this module's own whitelist; templates and imported
profiles can never run Python code. Password bytes are tracked as *sensitive*
segments so displays and logs can mask them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .checksum import CHECKSUMS, compute_checksum


class TemplateError(ValueError):
    """The template text or a value used by it is invalid."""


# ---------------------------------------------------------------------------- formats
_INT_FORMATS: dict[str, tuple[int, bool, str, bool]] = {
    # name: (bytes, signed, byteorder, word_swap)
    "u8": (1, False, "big", False), "i8": (1, True, "big", False),
    "u16": (2, False, "big", False), "u16be": (2, False, "big", False), "u16le": (2, False, "little", False),
    "i16": (2, True, "big", False), "i16be": (2, True, "big", False), "i16le": (2, True, "little", False),
    "u32": (4, False, "big", False), "u32be": (4, False, "big", False), "u32le": (4, False, "little", False),
    "u32ws": (4, False, "big", True),
    "i32": (4, True, "big", False), "i32be": (4, True, "big", False), "i32le": (4, True, "little", False),
    "i32ws": (4, True, "big", True),
}
_TEXT_FORMATS = ("ascii", "ascii2", "ascii3", "ascii4", "ascii5", "hex2", "hex4", "bcd1", "bcd2")
NUMBER_FORMATS: tuple[str, ...] = tuple(_INT_FORMATS) + _TEXT_FORMATS

BUILTIN_NAMES = {
    "CURRENT_ID": ("current_id", "u8"), "UNIT": ("current_id", "u8"), "DEVICE_ADDRESS": ("current_id", "u8"),
    "NEW_ID": ("new_id", "u8"), "NEW_UNIT_ID": ("new_id", "u8"),
    "FUNCTION": ("function", "u8"), "FUNCTION_CODE": ("function", "u8"),
    "REGISTER": ("register", "u16"),
    "VALUE": ("value", "u16"),
}
SPECIAL_NAMES = ("PASSWORD", "DATA", "CRC16", "CRC16_BE", "CHECKSUM", "CHECKSUM_START")
_PARAM_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")


def encode_number(value: int, fmt: str) -> bytes:
    """Encode an integer with one of :data:`NUMBER_FORMATS`."""
    if fmt in _INT_FORMATS:
        size, signed, order, swap = _INT_FORMATS[fmt]
        try:
            data = int(value).to_bytes(size, order, signed=signed)
        except OverflowError:
            kind = "signed" if signed else "unsigned"
            raise TemplateError(f"value {value} does not fit in {size * 8}-bit {kind} ({fmt})") from None
        if swap:
            data = data[2:] + data[:2]
        return data
    if value < 0:
        raise TemplateError(f"format {fmt} needs a non-negative value, got {value}")
    if fmt.startswith("ascii"):
        width = int(fmt[5:] or 0)
        text = str(value).zfill(width)
        if width and len(text) > width:
            raise TemplateError(f"value {value} has more than {width} digits ({fmt})")
        return text.encode("ascii")
    if fmt.startswith("hex"):
        width = int(fmt[3:])
        text = f"{value:0{width}X}"
        if len(text) > width:
            raise TemplateError(f"value {value} does not fit in {width} hex digits ({fmt})")
        return text.encode("ascii")
    if fmt.startswith("bcd"):
        size = int(fmt[3:])
        digits = str(value).zfill(size * 2)
        if len(digits) > size * 2:
            raise TemplateError(f"value {value} does not fit in {size} BCD byte(s)")
        return bytes(int(digits[i]) << 4 | int(digits[i + 1]) for i in range(0, len(digits), 2))
    raise TemplateError(f"unknown number format '{fmt}' (known: {', '.join(NUMBER_FORMATS)})")


def parse_hex(text: str) -> bytes:
    """'01 0A ff', '010AFF', '0x01,0x0A' -> bytes. Raises TemplateError."""
    cleaned = []
    for part in re.split(r"[\s,;:]+", text.strip()):
        if not part:
            continue
        if part.lower().startswith("0x"):
            part = part[2:]
        if not part or len(part) % 2 or not re.fullmatch(r"[0-9A-Fa-f]+", part):
            raise TemplateError(f"'{part}' is not valid HEX (use pairs of 0-9 A-F)")
        cleaned.append(part)
    return bytes.fromhex("".join(cleaned))


# ---------------------------------------------------------------------------- password
PASSWORD_ENCODINGS = {
    "hex": "HEX bytes, e.g. 12 34 AB",
    "ascii": "ASCII text, e.g. 1234 -> 31 32 33 34",
    "decimal": "one integer, e.g. 4660 -> 12 34 (uses Length, default 2 bytes)",
    "decimal_bytes": "decimal byte values, e.g. 18 52 -> 12 34",
    "bcd": "decimal digits packed as BCD, e.g. 1234 -> 12 34",
}
PASSWORD_TRANSFORMS = {
    "none": "send as encoded",
    "invert": "bitwise NOT of every byte",
    "xor": "XOR every byte with XOR key",
}


@dataclass
class PasswordSpec:
    """How a password is turned into bytes. ``value`` is the stored secret (may be empty)."""

    encoding: str = "ascii"
    length: int = 0          # 0 = natural length; otherwise pad to exactly this many bytes
    pad_byte: int = 0x00
    pad_side: str = "right"  # right | left
    byte_order: str = "big"  # big = as written, little = reverse byte order
    transform: str = "none"  # none | invert | xor
    xor_key: int = 0x00
    value: str = ""

    def validate(self) -> list[str]:
        errors = []
        if self.encoding not in PASSWORD_ENCODINGS:
            errors.append(f"password encoding must be one of {', '.join(PASSWORD_ENCODINGS)}")
        if not isinstance(self.length, int) or isinstance(self.length, bool) or not 0 <= self.length <= 64:
            errors.append("password length must be 0-64 bytes")
        for name in ("pad_byte", "xor_key"):
            v = getattr(self, name)
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 255:
                errors.append(f"password {name} must be 0-255")
        if self.pad_side not in ("right", "left"):
            errors.append("password pad side must be 'right' or 'left'")
        if self.byte_order not in ("big", "little"):
            errors.append("password byte order must be 'big' or 'little'")
        if self.transform not in PASSWORD_TRANSFORMS:
            errors.append(f"password transform must be one of {', '.join(PASSWORD_TRANSFORMS)}")
        return errors

    def encode(self, value: str | None = None) -> bytes:
        """Password text -> bytes on the wire. Never include the value in error messages."""
        text = self.value if value is None else value
        errors = self.validate()
        if errors:
            raise TemplateError("; ".join(errors))
        if text == "":
            raise TemplateError("a password is required but none was given")
        enc = self.encoding
        if enc == "hex":
            try:
                data = parse_hex(text)
            except TemplateError:
                raise TemplateError("password is not valid HEX") from None
        elif enc == "ascii":
            try:
                data = text.encode("ascii")
            except UnicodeEncodeError:
                raise TemplateError("password contains non-ASCII characters") from None
        elif enc == "decimal":
            if not text.strip().isdigit():
                raise TemplateError("password must be a whole decimal number")
            size = self.length or 2
            try:
                data = int(text.strip()).to_bytes(size, "big")
            except OverflowError:
                raise TemplateError(f"password number does not fit in {size} byte(s)") from None
        elif enc == "decimal_bytes":
            parts = [p for p in re.split(r"[\s,;]+", text.strip()) if p]
            if not parts or not all(p.isdigit() and int(p) <= 255 for p in parts):
                raise TemplateError("password must be decimal byte values 0-255 separated by spaces")
            data = bytes(int(p) for p in parts)
        else:  # bcd
            digits = text.strip()
            if not digits.isdigit():
                raise TemplateError("BCD password must contain only digits")
            if len(digits) % 2:
                digits = "0" + digits
            data = bytes(int(digits[i]) << 4 | int(digits[i + 1]) for i in range(0, len(digits), 2))
        if self.length:
            if len(data) > self.length:
                raise TemplateError(f"password is longer than {self.length} byte(s)")
            pad = bytes([self.pad_byte]) * (self.length - len(data))
            data = data + pad if self.pad_side == "right" else pad + data
        if self.byte_order == "little":
            data = data[::-1]
        if self.transform == "invert":
            data = bytes(b ^ 0xFF for b in data)
        elif self.transform == "xor":
            data = bytes(b ^ self.xor_key for b in data)
        return data


# ---------------------------------------------------------------------------- tokens
@dataclass(frozen=True)
class Token:
    kind: str     # "bytes" | "field" | "checksum" | "start"
    text: str     # original token text (for messages)
    data: bytes = b""
    name: str = ""
    fmt: str = ""


_TOKEN_RE = re.compile(r'\[[^\]]*\]|"(?:[^"\\]|\\.)*"|[^\s,\[\]"]+|\S')
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "0": "\0"}


def _unquote(token: str) -> bytes:
    body, out, i = token[1:-1], bytearray(), 0
    while i < len(body):
        ch = body[i]
        if ch == "\\":
            if i + 1 >= len(body):
                raise TemplateError(f"dangling backslash in {token}")
            nxt = body[i + 1]
            if nxt == "x":
                hx = body[i + 2:i + 4]
                if not re.fullmatch(r"[0-9A-Fa-f]{2}", hx):
                    raise TemplateError(f"bad \\x escape in {token}")
                out.append(int(hx, 16))
                i += 4
                continue
            if nxt not in _ESCAPES:
                raise TemplateError(f"unknown escape \\{nxt} in {token}")
            out.extend(_ESCAPES[nxt].encode())
            i += 2
            continue
        if ord(ch) > 127:
            raise TemplateError(f"non-ASCII character in {token}; use \\xHH")
        out.append(ord(ch))
        i += 1
    return bytes(out)


def parse_template(text: str) -> list[Token]:
    """Tokenise and validate a template (no values needed). Raises TemplateError."""
    if not isinstance(text, str):
        raise TemplateError("template must be text")
    if len(text) > 4096:
        raise TemplateError("template is too long (max 4096 characters)")
    tokens: list[Token] = []
    for raw in _TOKEN_RE.findall(text):
        if raw.startswith("["):
            if not raw.endswith("]"):
                raise TemplateError(f"unclosed placeholder {raw}")
            tokens.append(_parse_placeholder(raw))
        elif raw.startswith('"'):
            if len(raw) < 2 or not raw.endswith('"'):
                raise TemplateError(f"unterminated text {raw}")
            tokens.append(Token("bytes", raw, _unquote(raw)))
        elif raw in ("]", '"'):
            raise TemplateError(f"unexpected '{raw}'")
        else:
            tokens.append(Token("bytes", raw, parse_hex(raw)))
    if not any(t.kind in ("bytes", "field", "checksum") for t in tokens):
        raise TemplateError("template is empty")
    return tokens


def _parse_placeholder(raw: str) -> Token:
    inner = raw[1:-1].strip()
    name, _, fmt = inner.partition(":")
    name, fmt = name.strip(), fmt.strip()
    upper = name.upper()
    if upper == "CHECKSUM_START" or upper == "CS_START":
        if fmt:
            raise TemplateError(f"{raw}: CHECKSUM_START takes no format")
        return Token("start", raw)
    if upper in ("CRC16", "CRC16_BE"):
        if fmt:
            raise TemplateError(f"{raw}: use [CHECKSUM:algorithm] to pick another checksum")
        return Token("checksum", raw, name=upper, fmt="crc16_modbus" if upper == "CRC16" else "crc16_modbus_be")
    if upper == "CHECKSUM":
        if fmt and fmt.lower() not in CHECKSUMS:
            raise TemplateError(f"{raw}: unknown checksum '{fmt}' (known: {', '.join(CHECKSUMS)})")
        return Token("checksum", raw, name=upper, fmt=fmt.lower())
    if upper in ("PASSWORD", "DATA"):
        if fmt:
            raise TemplateError(f"{raw}: {upper} takes no format (configure the password encoding instead)")
        return Token("field", raw, name=upper)
    fmt = fmt.lower()
    if fmt and fmt not in NUMBER_FORMATS:
        raise TemplateError(f"{raw}: unknown format '{fmt}' (known: {', '.join(NUMBER_FORMATS)})")
    if upper in BUILTIN_NAMES:
        return Token("field", raw, name=upper, fmt=fmt or BUILTIN_NAMES[upper][1])
    if not _PARAM_NAME.match(name):
        raise TemplateError(f"{raw}: invalid placeholder name")
    return Token("field", raw, name=name, fmt=fmt or "u8")


def template_fields(text: str) -> set[str]:
    """Names of the placeholders used by a template (upper-case built-ins, parameter names as written)."""
    return {t.name for t in parse_template(text) if t.kind == "field"}


# ---------------------------------------------------------------------------- building
@dataclass(frozen=True)
class Segment:
    label: str
    start: int
    end: int
    sensitive: bool = False


@dataclass
class BuildContext:
    current_id: int | None = None
    new_id: int | None = None
    password: bytes | None = None   # already encoded (PasswordSpec.encode)
    function: int | None = None
    register: int | None = None
    value: int | None = None
    data: bytes | None = None
    params: dict[str, int] = field(default_factory=dict)
    default_checksum: str = "crc16_modbus"


@dataclass
class BuiltCommand:
    data: bytes
    segments: list[Segment]

    @property
    def masked_ranges(self) -> tuple[tuple[int, int], ...]:
        return tuple((s.start, s.end) for s in self.segments if s.sensitive)

    @property
    def sensitive(self) -> bool:
        return any(s.sensitive for s in self.segments)

    def hex(self, mask: bool = True) -> str:
        return masked_hex(self.data, self.masked_ranges if mask else ())

    def describe(self, mask: bool = True) -> list[tuple[str, str]]:
        """(label, HEX) per segment, for previews."""
        rows = []
        for s in self.segments:
            chunk = self.data[s.start:s.end]
            text = " ".join("**" for _ in chunk) if (mask and s.sensitive) else chunk.hex(" ").upper()
            rows.append((s.label, text))
        return rows


def masked_hex(data: bytes, masked: tuple[tuple[int, int], ...] | list = ()) -> str:
    """HEX dump with the bytes inside ``masked`` ranges shown as ``**``."""
    hidden = set()
    for start, end in masked:
        hidden.update(range(start, end))
    return " ".join("**" if i in hidden else f"{b:02X}" for i, b in enumerate(data))


def secret_ranges(data: bytes, secrets: list[bytes] | tuple[bytes, ...]) -> tuple[tuple[int, int], ...]:
    """Ranges of ``data`` where any secret byte string occurs (used to mask echoed passwords)."""
    ranges = []
    for secret in secrets:
        if not secret:
            continue
        start = data.find(secret)
        while start >= 0:
            ranges.append((start, start + len(secret)))
            start = data.find(secret, start + 1)
    return tuple(ranges)


def build(template: str | list[Token], ctx: BuildContext) -> BuiltCommand:
    tokens = parse_template(template) if isinstance(template, str) else template
    out = bytearray()
    segments: list[Segment] = []
    cs_start = 0
    for tok in tokens:
        start = len(out)
        if tok.kind == "start":
            cs_start = len(out)
            continue
        if tok.kind == "bytes":
            out.extend(tok.data)
            label, sensitive = ("text" if tok.text.startswith('"') else "hex"), False
        elif tok.kind == "checksum":
            algo = tok.fmt or ctx.default_checksum
            if algo not in CHECKSUMS:
                raise TemplateError(f"{tok.text}: unknown checksum '{algo}'")
            if len(out) == cs_start:
                raise TemplateError(f"{tok.text}: nothing to checksum before it")
            out.extend(compute_checksum(algo, bytes(out[cs_start:])))
            label, sensitive = algo, False
        else:
            label, sensitive = tok.name, False
            if tok.name == "PASSWORD":
                if ctx.password is None:
                    raise TemplateError("[PASSWORD] used but no password configured")
                out.extend(ctx.password)
                sensitive = True
            elif tok.name == "DATA":
                if ctx.data is None:
                    raise TemplateError("[DATA] used but no data payload given")
                out.extend(ctx.data)
            else:
                out.extend(encode_number(_lookup(tok, ctx), tok.fmt))
                label = f"{tok.name}:{tok.fmt}"
        segments.append(Segment(label, start, len(out), sensitive))
    if len(out) > 1024:
        raise TemplateError("packet is longer than 1024 bytes")
    return BuiltCommand(bytes(out), segments)


def _lookup(tok: Token, ctx: BuildContext) -> int:
    if tok.name in BUILTIN_NAMES:
        attr = BUILTIN_NAMES[tok.name][0]
        value = getattr(ctx, attr)
        if value is None:
            raise TemplateError(f"{tok.text}: no {attr.replace('_', ' ')} given")
        return int(value)
    if tok.name not in ctx.params:
        raise TemplateError(f"{tok.text}: unknown parameter '{tok.name}' (define it in the profile parameters)")
    return int(ctx.params[tok.name])


# ---------------------------------------------------------------------------- response matching
def parse_pattern(text: str) -> list[int | None]:
    """Response pattern: HEX bytes, ``??``/``XX`` = any byte, trailing ``...`` = any rest.

    Returns a list where None = wildcard; a final ``-1`` marks "anything may follow".
    """
    items: list[int | None] = []
    parts = [p for p in re.split(r"[\s,]+", text.strip()) if p]
    for i, part in enumerate(parts):
        if part == "...":
            if i != len(parts) - 1:
                raise TemplateError("'...' is only allowed at the end of a pattern")
            items.append(-1)
        elif part.upper() in ("??", "XX"):
            items.append(None)
        else:
            items.extend(parse_hex(part))
    if not items:
        raise TemplateError("pattern is empty")
    return items


def match_pattern(pattern: str | list[int | None], data: bytes) -> bool:
    items = parse_pattern(pattern) if isinstance(pattern, str) else pattern
    open_end = bool(items) and items[-1] == -1
    fixed = items[:-1] if open_end else items
    if len(data) < len(fixed) or (not open_end and len(data) != len(fixed)):
        return False
    return all(p is None or p == b for p, b in zip(fixed, data))
