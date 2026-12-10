# User guide (Stage 1)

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

Connect / Disconnect is part of Stage 2.

## Shortcuts

F1 help · F2 configuration · F3 scanner (Stage 3) · F4 raw terminal (Stage 6) ·
F5 refresh · F6 profiles (Stage 5) · F7 HEX builder (Stage 5) · F10 disconnect ·
Q / Ctrl+Q quit. Everything is reachable by keyboard (Tab / Shift+Tab between fields).
