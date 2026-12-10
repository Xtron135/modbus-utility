# HEX command builder and templates

The same template language is used by the HEX command builder (F7) and by
device profile steps (`values` and `template` fields). It only describes
bytes; it cannot run code.

## Tokens

Tokens are separated by spaces or commas.

| Token | Bytes |
|---|---|
| `01 06`, `0106`, `0x01` | HEX bytes (pairs of digits) |
| `"AT+ID="` | ASCII text; escapes `\"` `\\` `\r` `\n` `\t` `\0` `\xHH` |
| `[NAME]`, `[NAME:format]` | A value (see below) |
| `[CRC16]` | CRC-16/MODBUS, low byte first (standard RTU) |
| `[CRC16_BE]` | CRC-16/MODBUS, high byte first |
| `[CHECKSUM]` | The profile's / builder's default checksum |
| `[CHECKSUM:algo]` | A specific checksum (list below) |
| `[CHECKSUM_START]` | Checksums cover the bytes after this marker (default: from the first byte) |

A checksum covers every byte before it, starting at the last
`[CHECKSUM_START]` marker.

## Values

| Placeholder | Value | Default format |
|---|---|---|
| `[CURRENT_ID]` (`[UNIT]`, `[DEVICE_ADDRESS]`) | Current Unit ID | `u8` |
| `[NEW_ID]` (`[NEW_UNIT_ID]`) | New Unit ID | `u8` |
| `[FUNCTION]` (`[FUNCTION_CODE]`) | Function code | `u8` |
| `[REGISTER]` | Register address | `u16` |
| `[VALUE]` | Numeric value (HEX builder only) | `u16` |
| `[DATA]` | HEX payload (HEX builder only) | as given |
| `[PASSWORD]` | Password, encoded by the password settings | as encoded |
| `[name]` | Profile parameter / builder parameter `name=value` | `u8` |

Built-in names are case-insensitive. A value that does not fit its format is
an error, never silently truncated.

## Number formats

| Format | Bytes for 0x1234 (or 42) |
|---|---|
| `u8`, `i8` | 1 byte |
| `u16` / `u16be`, `i16` | `12 34` |
| `u16le`, `i16le` | `34 12` |
| `u32` / `u32be`, `i32` | `00 00 12 34` |
| `u32le`, `i32le` | `34 12 00 00` |
| `u32ws`, `i32ws` (word swapped) | `12 34 00 00` |
| `ascii` | decimal digits as text: 42 → `34 32` ("42") |
| `ascii2` … `ascii5` | zero-padded: `ascii3` 42 → "042" |
| `hex2`, `hex4` | hex digits as text: `hex2` 42 → "2A" |
| `bcd1`, `bcd2` | packed BCD: `bcd2` 1234 → `12 34` |

## Checksums

| Name | Algorithm |
|---|---|
| `crc16_modbus` | CRC-16/MODBUS (poly A001 reflected, init FFFF), low byte first |
| `crc16_modbus_be` | same, high byte first |
| `crc16_ccitt` | CRC-16/CCITT-FALSE (poly 1021, init FFFF), high byte first |
| `crc16_xmodem` | CRC-16/XMODEM (poly 1021, init 0000), high byte first |
| `crc8` | CRC-8/SMBUS (poly 07, init 00) |
| `sum8` | 8-bit sum |
| `lrc` | two's complement of the 8-bit sum (Modbus ASCII LRC) |
| `xor8` | XOR of all bytes |
| `sum16_be`, `sum16_le` | 16-bit sum |

All algorithms are checked against the standard catalogue check value
(input `123456789`) in the test suite.

## Examples

| Template | Values | Packet |
|---|---|---|
| `[CURRENT_ID] 06 [REGISTER] [NEW_ID:u16] [CRC16]` | ID 1, register 256, new 42 | `01 06 01 00 00 2A 09 E9` |
| `[CURRENT_ID] 41 [PASSWORD] [NEW_ID] [CRC16]` | ID 17, ASCII password `1234`, new 44 | `11 41 ** ** ** ** 2C ..` |
| `02 [CHECKSUM_START] "ID" [NEW_ID:ascii3] [CHECKSUM:sum8] 03` | new 7 | `02 49 44 30 30 37 ?? 03` |

## Response patterns

Used by profile steps (`expect: pattern`) and the builder's *Expect reply*:

- `01 06 01 00 00 2A 09 E9`: exact reply.
- `?? 41 00 ...`: any first byte, then `41 00`, then anything.
- `XX` is the same as `??`. `...` is only allowed at the end.

## Using the HEX builder (F7)

1. Type a template. The packet, its length and a per-field breakdown update as you type.
   - Errors are shown in red.
   - A packet that ends with a valid Modbus CRC is marked as such.
2. Fill in the values: IDs, function, register, value, data, parameters, password and password encoding.
   - Password bytes are shown as `**` unless *Show password bytes* is ticked.
3. **Ctrl+R** sends the packet over the current connection, in any mode, after a confirmation that shows the bytes.
   - The reply is shown and checked against the pattern / CRC option.
   - Sent packets are written to the event log (passwords masked).

The builder sends exactly the bytes shown: on a Modbus TCP connection, write
the MBAP header yourself, or use a profile step with `frame: modbus`.
