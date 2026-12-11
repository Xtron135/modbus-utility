# User guide

## Main menu

The dashboard **MODBUS UTILITY** lists the communication modes:

1. MODBUS RTU (RS485)
2. MODBUS TCP (Ethernet)
3. RAW RS485 (Non-Modbus)
4. RAW RS232 (HEX / ASCII)
5. RAW TCP (Non-Modbus)

Move with ↑/↓ (the right panel shows the mode description and its saved
configuration) and press **Enter** or **F2**, or press the number **1-5**.

The **Main tools** box gives direct access to the two main features:
**SCAN DEVICES (F3)** and **CHANGE UNIT ID (F9)**. Below them are buttons for the
raw terminal (F4), device profiles (F6) and the HEX builder (F7). A configuration
page shows *Scan devices* / *Change Unit ID* (Modbus) or *Raw terminal* (raw
modes) buttons as well.

The top bar shows the connection status and the active mode. The event log at
the bottom shows timestamped events and errors (also written to the log file).

## Configuration pages

**Serial modes** (RTU, RAW RS485, RAW RS232)

| Field | Notes |
|---|---|
| Detected ports | Auto-detected serial ports (F5 / *Rescan* to refresh). Choosing one fills *Serial port*. |
| Serial port | Any device name, e.g. `COM3`, `/dev/ttyUSB0`, `/dev/serial0` |
| Baud rate | 1200 - 921600 |
| Data bits / Parity / Stop bits | 5-8 / None, Even, Odd, Mark, Space / 1, 1.5, 2 (1.5 only with 5 data bits) |
| Read / Write timeout | seconds (0.01 - 600) |
| RS485 direction | RTU and RAW RS485 only. *Automatic* for adapters with automatic direction control (most USB-RS485 converters); *RTS high/low while transmitting* for adapters that need RTS switching (used from Stage 2, depends on OS/driver support). |

**TCP modes** (Modbus TCP, RAW TCP): IP address or host name, port (default 502
for Modbus TCP, 4001 for RAW TCP), connect timeout, receive timeout.

**Ctrl+S** validates and saves; errors are listed under the form and nothing is
saved until they are fixed. *Defaults* reloads default values into the form.
**Esc** returns to the menu. Settings are kept per mode and restored at the next
start.

## Connecting (F8) and disconnecting (F10)

Press **F8** (or *Connect*) on a configuration page. The form is validated,
saved, and the port/socket is opened. The status bar shows:

| Badge | Meaning |
|---|---|
| ○ DISCONNECTED | nothing open |
| ◌ CONNECTING | opening port / TCP handshake in progress |
| ● CONNECTED | port open / socket connected, with endpoint and TX/RX byte counters |
| ✖ CONNECTION LOST | USB adapter unplugged, device closed the socket, ... (F10 clears it) |

Only one connection is active at a time. Connecting in another mode closes the
previous connection first. **F10** disconnects from any page; quitting also
disconnects cleanly.

> A serial port that opens does **not** prove a device is connected.
> On the Modbus pages use the test read to confirm a reply.

Errors are explained in plain words (port in use by another program, permission
denied, connection refused, timeout, unknown host) in the form and the event log.

## Quick test read (Ctrl+T, optional)

A collapsed panel on the MODBUS RTU and MODBUS TCP pages, for reading one Unit ID
once connected (Ctrl+T opens it). To find devices, use the scanner instead. Choose Unit ID,
function (01 coils, 02 discrete inputs, 03 holding registers, 04 input
registers), start address (0-based, as on the wire) and count. It is read-only.

The result shows the status, round-trip time, the exact TX and RX bytes in HEX
and the decoded values. Possible statuses:

| Status | Meaning |
|---|---|
| OK | valid reply |
| EXCEPTION | the device answered with a Modbus exception (it exists, but rejected the request, e.g. illegal address) |
| TIMEOUT | no reply within the read/receive timeout |
| CRC-ERROR | bytes arrived but the checksum is wrong (noise, wrong baud/parity, two devices answering) |
| WRONG-UNIT | a reply came from another unit ID |
| INVALID | malformed or unexpected reply |
| LINK-ERROR | the port/socket failed while sending |

## Traffic monitor

The lower panel of a configuration page lists every transmitted (TX) and
received (RX) chunk with a millisecond timestamp, byte count and HEX bytes.
The raw bytes are stored unchanged; the raw terminal (F4) shows decoded views.
Password bytes sent by the Unit ID manager or the HEX builder (and their echo in
replies) are shown as `**`.

## Connection profiles (Ctrl+P)

Save the current form under a name (e.g. *Plant A - line 2*) and load it later
from any mode's page; loading switches to the profile's mode. Delete asks for
confirmation. Profiles are JSON files in the user-data `connections/` folder and
contain no passwords.

## RS485 direction control

*Automatic* is right for nearly all USB-RS485 converters. *RTS high/low while
transmitting* first asks the driver for its RS485 mode (Linux serial drivers that
support `TIOCSRS485`, Windows RTS toggle - Windows supports *RTS high* only). If
the Linux driver has no RS485 mode, RTS is switched in software around each
write; this works with most adapters but the switching delay depends on the OS,
so very fast replies at high baud rates can be cut off.

## Modbus device scanner (F3)

The scanner finds devices automatically. It only sends **read** requests.
Open it with the green **SCAN DEVICES** button on the main menu, **F3**, or the
*Scan devices* button on a Modbus configuration page.

**Page layout**
1. **Connection**: pick MODBUS RTU or MODBUS TCP and press **Connect (F8)**. The
   saved settings of that mode are used; **Settings (F2)** opens them for editing.
2. **Scan**: Start / Stop, the *Auto* sweep switch, the optional Unit ID range, export.
3. **Advanced**: first function, register, timeout, retries, strategy, TCP host list.

**Automatic scan (default)**
- All Unit IDs **1-247** are scanned. Tick *Limit Unit ID range* to scan only Start-End
  (TCP allows 0-255 there).
- Step 1 uses the connection's baud rate (9600 by default) and the *first function* (FC03).
- Then it tries every other combination automatically: FC03 at 9600, 4800, 19200,
  115200 baud, then FC04, FC01 and FC02 at each baud rate (16 steps). Modbus TCP has no
  baud rate, so it only tries the functions. Parity, data bits and stop bits are never
  changed (set them with F2).
- The sweep **does not stop when a device is found**: a bus can have many devices at any
  Unit ID, so it keeps going through every step. Press **Stop (Ctrl+X)** when all your
  devices are in the *Responded devices* list. An ID already confirmed at a baud rate is
  not asked again at that baud rate (the other functions would only find the same device).
- All devices at one other baud rate: the live connection is switched to that baud rate,
  so *Change Unit ID* works right away, and the app asks whether to save it as the MODBUS
  RTU default. Devices at several baud rates: the link goes back to the original baud rate,
  and *Change Unit ID* switches to the selected device's baud rate (Baud/FC column).
- Nothing found at all: the original baud rate is restored and a dialog offers one more
  scan with a **custom baud rate and function** (e.g. 38400, 57600, 1200). Esc skips it.
- Untick *Auto* to scan only with the current baud rate and function.
- Worst case (nothing answers): 247 IDs x 16 steps x timeout x attempts. With the defaults
  (500 ms, 1 retry) that is over an hour, so for a faster sweep use the *quick* strategy and
  a 100-200 ms timeout, or limit the ID range. **Ctrl+X** stops at any time.

Results are shown in two panes:
- **All scanned IDs**: every ID with its status, including no-response.
- **Responded devices**: only the IDs that answered (confirmed, plus unverified garbled replies).
  Select one and press **Change Unit ID (Ctrl+U)** to open the Unit ID manager for it.

**What it scans**
- *Through the active connection*: connect first in MODBUS RTU or MODBUS TCP (F2, then F8).
- *TCP host list*: fill in **TCP hosts**, e.g. `192.168.1.10, 192.168.1.20-30, 10.0.0.0/28`.
  The scanner opens its own connection to each host. It uses the port and timeouts
  from the MODBUS TCP page, and no F8 is needed.

**Settings**

| Field | Notes |
|---|---|
| Auto | Sweep every baud rate / function combination (see above). On by default. |
| Limit Unit ID range, Start / End | Off = all IDs 1-247. On: RTU 1-247 (0 is broadcast, never scanned), TCP 0-255. |
| First function, register address, count | The read sent to every ID (the sweep changes only the function). Pick a register that exists on your devices. An *exception* reply still proves the device is there. |
| Timeout (ms) | Wait per request. RTU at 9600 baud: 100-300 ms. Gateways or slow devices: 500-1000 ms. |
| Retries | Extra attempts for IDs with no reply or a garbled reply (*standard* / *thorough*). |
| Strategy | **Quick**: 1 request per ID. **Standard**: retries. **Thorough**: retries plus a second request to confirm each hit. |
| Delay (ms) | Pause between requests. Some devices and gateways need 20-50 ms. |
| Read device identification | Asks confirmed IDs for vendor / product / revision (FC 43/14). Many devices don't support this; they show *(FC43 not supported)*. |

**Shortcuts**: **Ctrl+R** start, **Ctrl+X** stop (after the request in flight),
**Ctrl+E** export to CSV (user-data `scans/` folder), **Ctrl+U** change the Unit ID of the selected device.
The progress bar shows an ETA. Before starting, the worst-case time (nothing answers) is shown.

**Result status**

| Status | Meaning |
|---|---|
| RESPONDING | Valid reply: confirmed. |
| EXCEPTION | Modbus exception reply. The device exists but rejected the request: confirmed. |
| UNVERIFIED | Something answered but it can't be trusted (CRC error, wrong unit, malformed), or with *thorough* it did not answer twice. |
| NO-RESPONSE | Nothing within the timeout, or a gateway reported 0Ah/0Bh (no device behind it). |
| ERROR | The port or socket failed (e.g. host unreachable). The remaining IDs of that target are skipped. |

> A confirmed Unit ID means *something answered at that address*. It is not proof
> of one separate physical device. Watch the notes under the table:
> - **"N of N Unit IDs answered with identical data"**: one TCP device or gateway is
>   ignoring the Unit ID.
> - **CRC / unverified at an ID**: wrong serial settings, noise or termination problems,
>   or **two devices sharing that ID**.

## Unit ID manager (F9)

Changes a device's Modbus Unit ID with a **device profile**. Modbus has no
standard ID-change command, so the registers, packets and password scheme always
come from the profile, which you write from the device manual (see
[DEVICE_PROFILES.md](DEVICE_PROFILES.md)).

1. Connect in MODBUS RTU or MODBUS TCP (F2 → F8). Optionally scan first (F3).
   In the scanner, **Ctrl+U** opens this page for the highlighted Unit ID.
2. **Device**: pick a confirmed ID from the last scan, or type the **Current ID**.
3. **New ID**: 1-247, further limited by the profile.
4. **Profile**: pick one. Its description, auth method, steps and notes are shown below the form.
5. **Password**: if the profile uses one, type it. Leave it blank to use a stored password.
   It is masked in the input, the preview, the traffic monitor and the log.
6. **Ctrl+B Preview**: every packet as exact HEX, with expected replies, timeouts and the verification plan.
   - On Modbus TCP the transaction ID shows as `?? ??`.
   - Warnings are listed first: example profile, duplicate ID from the last scan, "IP address unchanged" on TCP.
   - Tick *Show password in preview* to see the real bytes.
7. **Ctrl+R Change ID**:
   - First checks that the new ID is free with one read-only request (*Check that the new ID is free first*).
   - Then asks for confirmation; *Cancel* sends nothing.
   - Then sends the steps in order and stops at the first failure.
   - **Ctrl+X** stops before the next step. A packet already sent cannot be recalled.
8. The result:

| Result | Meaning | What to do |
|---|---|---|
| VERIFIED | The device answers at the new ID with normal data (and the expected value, if configured) | Done. The result also says if the old ID still answers. |
| VERIFY-FAILED | Commands accepted, but the new ID does not answer correctly | Check registers, save command, power cycle; see TROUBLESHOOTING |
| UNVERIFIED | Verification disabled, or the device needs a restart | Power-cycle, then **Ctrl+F Verify** |
| STEP-FAILED | A step got no/wrong reply | The result tells you whether the new or old ID answers now |

All steps and the result go to the event log and the log file, with passwords masked.

## Device profiles (F6)

The library lists your profiles (`DeviceProfile/` in the data folder) and the
shipped read-only examples.

| Key | Action |
|---|---|
| type in *Search* | Filter by name, manufacturer or model |
| ↑/↓ | Select; details on the right (password values are never shown) |
| Enter / Ctrl+E | Edit. For an example, a copy is saved to your folder. |
| Ctrl+N | New profile |
| Ctrl+D | Duplicate |
| Del | Delete (with confirmation; examples cannot be deleted) |
| Ctrl+O | Import a `.txt` profile. It is validated, and an invalid file is rejected with the reasons. |
| Ctrl+W | Export to a file or folder. Stored passwords are left out unless you tick *Include password* (warning shown). |
| Ctrl+U | Use the profile in the Unit ID manager |

The editor has fields for device data, serial defaults, the password encoding,
checksum, parameters, verification and notes. The command steps are a JSON list:
*Add step* inserts a template for each step type. **Ctrl+B Test build** shows the
packets for test IDs without sending anything. **Ctrl+S** saves only a valid
profile; otherwise every problem is listed.

## HEX command builder (F7)

Builds one packet from a template, e.g. `[CURRENT_ID] 06 [REGISTER] [NEW_ID:u16] [CRC16]`:

- The packet, its length, and a per-field breakdown update as you type.
- A packet ending in a valid Modbus CRC is marked as such.
- **Ctrl+R** sends it over the current connection (any mode) after a confirmation that shows the bytes.
- The reply can be checked against a pattern (`?? 41 00 ...`) and/or a Modbus CRC.

Template syntax: [HEX_COMMAND_BUILDER.md](HEX_COMMAND_BUILDER.md).

## Raw communication terminal (F4)

For RAW RS485, RAW RS232 and RAW TCP. It also works on a Modbus connection, sending bytes without Modbus framing.

**Sending**
- Pick the format:
  - **hex** (`01 03 0A`),
  - **ascii** / **utf8** (escapes `\r \n \t \\ \xHH`),
  - **decimal** (`1 3 10`),
  - **binary** (`00000001`).
- Optionally add a line ending (CR, LF, CR LF) and a checksum (sum8, LRC, CRC16, ...).
- The line under the input shows the exact bytes, or the input error.
- **Enter** sends. **↑/↓** recalls earlier commands.

**Receiving**
- Every TX and RX packet is listed with a millisecond timestamp and byte count.
- Received chunks closer together than the **RX packet gap** (default 50 ms) are joined into one packet.
- **Buffer** limits how many packets are kept.

**Views** (switching never changes the stored bytes; the whole history is re-rendered):

| View | Shows |
|---|---|
| hex, decimal, binary | each byte |
| ascii | printable text, `\r \n \t \xHH` for the rest |
| utf8 | UTF-8 text (invalid sequences as �) |
| uint8, int8 | one value per byte |
| uint16, int16 | 2 bytes per value |
| uint32, int32, float32 | 4 bytes per value |
| float64 | 8 bytes per value |

**Byte order** (AB big / BA little, within each 16-bit word) and **word order**
(normal / swapped):

| Setting | Layout |
|---|---|
| big + normal | ABCD |
| little + swapped | DCBA |
| little + normal | BADC |
| big + swapped | CDAB |

Leftover bytes that don't fill a value are shown as `(+N bytes: ..)`. *+HEX*
adds the raw HEX next to decoded views. The **HEX ⇄ ASCII** field converts what
you type either way. **Ctrl+L** clears the log and the counters.

## Simulation mode (`--simulate`)

Start with `run.sh --simulate` / `run.bat --simulate` to use the program without
hardware. Every mode connects to a virtual device. The status bar says
*SIMULATED*.

| Unit | Simulated device | ID change (matches the example profiles) |
|---|---|---|
| 1 | SIM-METER | FC06 new ID → holding register 256 |
| 5 | SIM-SECURE | FC06 password `12 34` → 512, new ID → 513, `1` → 514 (save) |
| 17 | SIM-VENDOR | vendor packet `[ID] 41 "1234" [NEW_ID] [CRC16]` |

The raw modes connect to an echo device. Changed IDs persist until the program
exits. The simulator imitates protocol behaviour only, not real timing, noise
or wiring.

## Shortcuts

The bottom bar shows only the current page's keys plus **O Options** (or **F12**).
Options lists all F-keys of the page in order; Enter or a click runs one.

F1 help · F2 configuration · F3 scanner · F4 raw terminal · F5 refresh ·
F6 device profiles · F7 HEX builder · F8 connect · F9 Unit ID manager ·
F10 disconnect · Ctrl+T test read · Ctrl+P connection profiles ·
Q / Ctrl+Q quit. Everything is reachable by keyboard (Tab / Shift+Tab between fields).
