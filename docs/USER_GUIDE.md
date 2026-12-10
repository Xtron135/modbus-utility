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

## Shortcuts

F1 help · F2 configuration · F3 scanner (Stage 3) · F4 raw terminal (Stage 6) ·
F5 refresh · F6 device profiles (Stage 5) · F7 HEX builder (Stage 5) · F8 connect ·
F10 disconnect · Ctrl+T test read · Ctrl+P connection profiles ·
Q / Ctrl+Q quit. Everything is reachable by keyboard (Tab / Shift+Tab between fields).
