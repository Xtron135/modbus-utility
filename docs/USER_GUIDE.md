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

## Modbus test read (Ctrl+T)

Available on the MODBUS RTU and MODBUS TCP pages once connected. Choose Unit ID,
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
The raw bytes are stored unchanged (decoded views arrive with the raw terminal
in Stage 6).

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

The scanner checks a range of Unit IDs. It only sends **read** requests.

**What it scans**
- *Through the active connection*: connect first in MODBUS RTU or MODBUS TCP (F2, then F8).
- *TCP host list*: fill in **TCP hosts**, e.g. `192.168.1.10, 192.168.1.20-30, 10.0.0.0/28`.
  The scanner opens its own connection to each host. It uses the port and timeouts
  from the MODBUS TCP page, and no F8 is needed.

**Settings**

| Field | Notes |
|---|---|
| Start / End Unit ID | RTU 1-247 (0 is broadcast, never scanned). TCP 0-255. |
| Function, register address, count | The read sent to every ID. Pick a register that exists on your devices. An *exception* reply still proves the device is there. |
| Timeout (ms) | Wait per request. RTU at 9600 baud: 100-300 ms. Gateways or slow devices: 500-1000 ms. |
| Retries | Extra attempts for IDs with no reply or a garbled reply (*standard* / *thorough*). |
| Strategy | **Quick**: 1 request per ID. **Standard**: retries. **Thorough**: retries plus a second request to confirm each hit. |
| Delay (ms) | Pause between requests. Some devices and gateways need 20-50 ms. |
| Read device identification | Asks confirmed IDs for vendor / product / revision (FC 43/14). Many devices don't support this; they show *(FC43 not supported)*. |

**Shortcuts**: **Ctrl+R** start, **Ctrl+X** stop (after the request in flight),
**Ctrl+O** only show responding IDs, **Ctrl+E** export to CSV (user-data `scans/` folder).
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

## Shortcuts

F1 help · F2 configuration · F3 scanner · F4 raw terminal (Stage 6) ·
F5 refresh · F6 device profiles (Stage 5) · F7 HEX builder (Stage 5) · F8 connect ·
F10 disconnect · Ctrl+T test read · Ctrl+P connection profiles ·
Q / Ctrl+Q quit. Everything is reachable by keyboard (Tab / Shift+Tab between fields).
