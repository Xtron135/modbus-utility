# Device profiles

Modbus has **no standard command for changing a device's Unit ID**. Each
manufacturer uses its own register, function code, password scheme and
save/restart behaviour. A *device profile* describes that procedure for one
device family, so the Unit ID manager (F9) can run it safely and repeatably.

Profiles are plain data. They are parsed by a strict whitelist; nothing in a
profile can ever run program code.

## Where profiles live

| Location | Contents |
|---|---|
| `<data folder>/DeviceProfile/*.txt` | Your profiles (created, edited, imported in F6). Survive program updates. |
| `profiles/examples/*.txt` (program folder) | Shipped examples, read-only. Duplicate one (Ctrl+D) to adapt it. |

`<data folder>` is `%APPDATA%\ModbusUtility` on Windows and
`~/.local/share/modbus-utility` on Linux / Raspberry Pi (see INSTALLATION.md).
A profile in your folder with the same name as an example takes precedence.

## File format

One profile per UTF-8 text file, JSON inside, `.txt` extension (max 256 KB).
Missing optional fields get defaults; unknown fields are ignored with a
warning. A file with a different `format` or a newer `version` is rejected.

```json
{
  "format": "modbus-utility/device-profile",
  "version": 1,
  "name": "Energy Meter A",
  "manufacturer": "ACME",
  "model": "EM-100",
  "description": "Unit ID in holding register 256, password unlock first",
  "protocol": "any",
  "serial": {"baudrate": 9600, "bytesize": 8, "parity": "N", "stopbits": 1.0},
  "default_unit": 1,
  "new_id_min": 1,
  "new_id_max": 247,
  "auth": {
    "method": "separate",
    "password_required": true,
    "password": {"encoding": "hex", "length": 2, "pad_byte": 0, "pad_side": "right",
                 "byte_order": "big", "transform": "none", "xor_key": 0, "value": ""}
  },
  "checksum": "crc16_modbus",
  "parameters": {"save_code": 1},
  "procedure": [
    {"type": "modbus_write", "name": "Unlock", "function": 6, "register": 512, "values": "[PASSWORD]"},
    {"type": "modbus_write", "name": "New ID", "function": 6, "register": 513, "values": "[NEW_ID:u16]"},
    {"type": "modbus_write", "name": "Save", "function": 6, "register": 514, "values": "[save_code:u16]",
     "delay_ms": 200}
  ],
  "verify": {"enabled": true, "function": 3, "register": 513, "count": 1, "delay_ms": 300,
             "attempts": 3, "expect_values": "[NEW_ID:u16]", "check_old_id": true},
  "requires_power_cycle": false,
  "timeout_ms": 1000,
  "retries": 0,
  "notes": "Register numbers from the EM-100 manual, section 7.3"
}
```

### Top-level fields

| Field | Meaning |
|---|---|
| `name` | Display name and file name (1-64 chars: letters, digits, space `. _ - ( ) +`). |
| `manufacturer`, `model`, `description`, `notes` | Free text (searchable in F6). |
| `protocol` | `any`, `rtu` or `tcp`: where the procedure may be used. |
| `serial` | Default serial settings (information for the user). |
| `default_unit` | Factory-default Unit ID, pre-filled in F9. |
| `new_id_min` / `new_id_max` | Allowed new IDs (always within 1-247). |
| `auth` | Authentication method and password encoding (see below). |
| `checksum` | Algorithm used by `[CHECKSUM]` in templates. |
| `parameters` | Named whole numbers usable as `[name]` in templates (e.g. a save code). |
| `procedure` | The command steps, run in order (max 32). |
| `verify` | How success is confirmed on the new ID. |
| `requires_power_cycle` | Device applies the new ID only after a restart: the result is *unverified* until you power-cycle it and press Verify (Ctrl+F). |
| `timeout_ms`, `retries` | Defaults for every step (writes default to 0 retries). |

### Authentication (`auth`)

`method` documents how the device authenticates:

| method | Typical device |
|---|---|
| `none` | No password. |
| `separate` | A separate unlock/login command before the ID change. |
| `embedded` | The password is inside the ID-change packet itself. |
| `register_sequence` | The password is written to registers as part of a write sequence. |

The password is inserted wherever a step uses `[PASSWORD]`. Its bytes come
from `auth.password`:

| Field | Values |
|---|---|
| `encoding` | `hex` (`12 34`), `ascii` (`1234` → `31 32 33 34`), `decimal` (one number, e.g. `4660` → `12 34`), `decimal_bytes` (`18 52` → `12 34`), `bcd` (`1234` → `12 34`) |
| `length` | 0 = natural length; otherwise pad to exactly this many bytes (longer = error) |
| `pad_byte`, `pad_side` | Padding byte (0-255) and side (`right` / `left`) |
| `byte_order` | `big` (as written) or `little` (bytes reversed) |
| `transform` | `none`, `invert` (bitwise NOT), `xor` (with `xor_key`) |
| `value` | Optional stored password. Blank = asked for in F9. |

Password handling:
- Passwords are masked (`**`) in F9, the HEX builder, the traffic monitor and
  the raw terminal. Echoed password bytes in replies are masked too.
- They are never written to the log file.
- A stored `value` is kept in plain text in your profile file. Exports leave it
  out unless you explicitly tick *Include password*, and a warning is shown.
- A checksum computed over a short password can reveal it to someone who
  captures the packet; treat captured traffic as sensitive.

### Procedure steps

Common fields: `type`, `name`, `target`, `timeout_ms` (0 = profile default),
`retries` (-1 = profile default), `delay_ms` (wait after the step), `expect`.

`target`: `current` (default), `new`, `broadcast` (Unit 0, no reply), or a fixed
Unit ID number.

| type | Fields | Sends |
|---|---|---|
| `modbus_write` | `function` 6 or 16, `register`, `values` (template giving the register bytes: FC06 exactly 2 bytes, FC16 an even number up to 246) | Standard Modbus write, framed for RTU or TCP |
| `read` | `function` 3 or 4, `register`, `count`, optional `values` (expected data template) | Modbus read; fails if the data does not match |
| `raw` | `template`, `frame` = `none` (template is the complete packet, incl. its own CRC) or `modbus` (template is a PDU; Unit ID + CRC / MBAP header are added) | Vendor packet |
| `delay` | `delay_ms` | Nothing, waits |

`expect` (what counts as success):

| expect | Meaning |
|---|---|
| `auto` | `modbus_ok` for Modbus steps and framed PDUs, `any` for complete raw packets, `none` for broadcasts |
| `modbus_ok` | Valid Modbus reply, not an exception |
| `any` | Any reply bytes |
| `pattern` | Reply matches `pattern`: HEX bytes, `??`/`XX` = any byte, `...` at the end = any rest |
| `none` | Do not wait for a reply |

Raw steps can also set `check_crc: true` (the reply must end with a valid Modbus CRC16).

Templates are described in [HEX_COMMAND_BUILDER.md](HEX_COMMAND_BUILDER.md).

### Verification (`verify`)

After the last step the tool waits `delay_ms`, then reads `count` registers at
`register` with `function` from the **new** ID, up to `attempts` times.

- It reports **VERIFIED** only if the new ID answers with normal data.
- If `expect_values` is set, that data must also match it (e.g. `[NEW_ID:u16]` for an ID register).
- A Modbus exception reply from the new ID is **not** counted as success.
- With `check_old_id`, the old ID is read once more, and the result says whether it still answers.

| Result | Meaning |
|---|---|
| VERIFIED | Device answers at the new ID (and data matches). |
| VERIFY-FAILED | Commands were accepted, but the new ID does not answer correctly. |
| UNVERIFIED | Verification disabled, or power cycle required. |
| STEP-FAILED | A step failed. The tool then probes the new ID once, so you know whether the change happened anyway. |
| STOPPED | Stopped by you before the next step. |

## Validation

Profiles are validated when loaded, imported, saved and before every run.
Errors list every problem (wrong types, unknown step types, invalid templates,
unknown parameters, FC06 size mismatches, `[PASSWORD]` with auth `none`, ...).
Warnings flag profiles that cannot change the ID by themselves (no `[NEW_ID]`)
and shipped examples.

## Shipped examples

The three files in `profiles/examples/` are **illustrative**. Their
registers and packets match the built-in simulator (`--simulate`), not any
real product. Do not use them on real hardware unless the device manual
confirms every register and byte.

| Example | Procedure | Simulator password |
|---|---|---|
| Unit ID in holding register | FC06 new ID → register 256, verify reads it back | - |
| Password unlock then save | FC06 password → 512, new ID → 513, 1 → 514 (save) | `1234` (HEX) |
| Vendor packet with embedded password | `[CURRENT_ID] 41 [PASSWORD] [NEW_ID] [CRC16]`, reply `?? 41 00 ...` | `1234` (ASCII) |

## Creating a profile for a real device

1. Find the ID-change procedure in the device manual. You need:
   - the register address (and whether the manual's numbering is 0- or 1-based),
   - the function code,
   - the value format,
   - whether a password, a save command or a restart is needed.
2. In F6 press Ctrl+N (or duplicate an example) and fill in the steps.
3. Press **Ctrl+B (Test build)** and compare the packets with the manual byte by byte.
4. Try it on one device on the bench first, never on a live bus.
5. Export it (Ctrl+W) to share. Passwords are excluded by default.
