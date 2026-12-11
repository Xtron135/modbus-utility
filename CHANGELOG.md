# Changelog

All notable changes to Modbus Utility are documented here.
Dependency changes MUST be recorded in the "Dependencies" section of each release
(see docs/DEPENDENCY_MANAGEMENT.md).

## [0.9.2] - 2026-12-11 - Short footer with an Options popup

### Changed
- The bottom bar no longer lists F1-F10. It shows the page's own shortcuts plus
  **O Options** (also **F12**, which works even while typing in a field).
- Options opens a popup with every F-key of the current page in ascending order
  (F1 Help ... F10 Disconnect, plus page keys such as F8 Connect). Enter or a click runs
  the selected one; Esc closes. The F-keys themselves still work directly.

### Dependencies
- No changes.

## [0.9.1] - 2026-12-11 - Compact scanner page

### Changed
- Scanner page fits a normal terminal window (tested at 120x38) without going fullscreen:
  - Left panel buttons, inputs, dropdowns and checkboxes use the compact 1-line style;
    shorter button labels (e.g. `Connect F8`, `Start scan ^R`). Disconnect is no longer cut off.
  - *All scanned IDs* table: Device info / Details / Error merged into one *Details / error*
    column and Target moved to the end, so nothing important is cut off. The table gets
    3/5 of the width, *Responded devices* 2/5.
  - Smaller traffic monitor and notes area.

### Dependencies
- No changes.

## [0.9.0] - 2026-12-11 - Automatic scan (baud rate + function sweep)

### Added
- **Automatic sweep** (on by default, *Auto* checkbox): the scan starts at the connection's
  baud rate (9600 by default) with FC03, then automatically tries every other combination:
  9600 / 4800 / 19200 / 115200 baud x FC03 / FC04 / FC01 / FC02 (Modbus TCP: functions only).
  It does **not** stop when a device is found, so every device on the bus is found whatever
  its Unit ID; press Stop when done. IDs already confirmed at a baud rate are skipped in the
  later steps at that baud rate. Parity / data bits / stop bits are not changed.
- Baud rates are switched on the open serial port (no reconnect). When all devices answer at
  one other baud rate, the link moves there (so Change Unit ID works right away) and the app
  asks whether to save that baud rate as the MODBUS RTU default. Devices at several baud
  rates: Change Unit ID switches the link to the selected device's baud rate. When nothing
  is found, the original baud rate is restored.
- When the whole sweep finds nothing, a dialog offers one more scan with a **custom baud
  rate and function** (optional, Esc skips it).
- Result tables and CSV export show the baud rate; the progress line shows the current
  step (e.g. `step 3/16: 19200 baud, FC03`).

### Changed
- Scans cover **all Unit IDs (1-247) by default**. *Limit Unit ID range* (off by default)
  enables the Start/End fields.
- Scanner page: Start/Stop are now right under the connection section; function, register,
  timeout, retries etc. moved to an *Advanced* section.

### Dependencies
- No changes.

## [0.8.0] - 2026-12-11 - Scanning and Unit ID change as main features

### Changed
- Main menu: a **Main tools** box with large SCAN DEVICES (F3) and CHANGE UNIT ID (F9)
  buttons, plus buttons for the raw terminal, device profiles and the HEX builder.
- Scanner page:
  - Has its own **Connection** section: mode (RTU/TCP), saved settings, and Connect (F8) /
    Settings (F2) / Disconnect buttons. No need to go through the configuration page.
  - Results are split into **All scanned IDs** (every ID, including no-response) and
    **Responded devices** (only IDs that answered), with a *Change Unit ID* button.
    This replaces the "only show responding" checkbox (Ctrl+O).
- Configuration pages:
  - Modbus pages show *Scan devices* and *Change Unit ID* buttons; raw pages show *Raw terminal*.
  - The test read is now an optional, collapsed "Quick test read" panel (Ctrl+T opens it and reads).

### Dependencies
- No changes.

## [0.7.0] - 2026-12-10 - Stage 7: Testing and documentation

### Added
- Documentation:
  - New guides: [DEVICE_PROFILES.md](docs/DEVICE_PROFILES.md) (format reference),
    [HEX_COMMAND_BUILDER.md](docs/HEX_COMMAND_BUILDER.md) (template language), and
    [HARDWARE_TEST_PLAN.md](docs/HARDWARE_TEST_PLAN.md) (manual and hardware checklist).
  - Updated: README, user guide, architecture, protocols, troubleshooting, installation.
- The main menu lists the tools available for the highlighted mode, and shows when simulation mode is on.
- Tests:
  - Every page opens on 80×24 and 60×20 terminals.
  - End-to-end simulator flows: scan → change ID with password, profile CRUD/import/export,
    HEX builder send, raw terminal.
  - Raw links over a pty serial cable and a TCP socket.
  - Executor checks against pymodbus as an independent reference server.

### Changed
- The `--simulate` launcher option is documented in `--help`.

### Dependencies
- No changes.

## [0.6.0] - 2026-12-10 - Stage 6: Raw communication

### Added
- Raw communication terminal (F4) for RAW RS485, RAW RS232 and RAW TCP. Modbus connections work too, with a note.
- Transmit formats: HEX, ASCII, UTF-8 (escapes `\r \n \t \xHH`), decimal bytes, binary.
  - Optional line ending (CR, LF, CR LF) and an optional appended checksum (any built-in algorithm).
  - Live byte preview with precise input errors.
  - Enter sends; Up/Down recalls the command history.
- Receive views: HEX, ASCII, UTF-8, decimal, binary, UINT8/INT8, UINT16/INT16, UINT32/INT32, FLOAT32, FLOAT64.
  - Byte order (AB/BA) and word order (normal/swapped) give ABCD, DCBA, BADC and CDAB layouts.
  - Optional HEX alongside the decoded view.
  - Incomplete trailing bytes are shown, not dropped.
- Original bytes are always kept: switching views re-renders the whole history.
- Received chunks are joined into packets by a configurable RX gap. The packet buffer size is configurable.
- Timestamp on every packet; TX/RX byte and packet counters; clear log (Ctrl+L).
- HEX ⇄ ASCII converter field.
- Core modules `core/data_decoder.py` and `core/raw_session.py` (UI independent).

### Removed
- "Planned for a later stage" placeholder page: every menu key now opens its real page.

### Dependencies
- No changes.

## [0.5.0] - 2026-12-10 - Stage 5: Device profiles and HEX command builder

### Added
- Device profile library (F6):
  - Browse the user's profiles plus the shipped examples, with search by name, manufacturer or model.
  - Details panel shows the profile but never the password value.
  - New (Ctrl+N), edit (Ctrl+E/Enter), duplicate (Ctrl+D), delete with confirmation (Del).
  - Import a `.txt` file (Ctrl+O): validated first, invalid files rejected with the reasons.
  - Export (Ctrl+W): stored passwords are left out unless "include password" is ticked, with a warning.
  - "Use for ID change" (Ctrl+U) opens the Unit ID manager with the profile selected.
  - Shipped examples are read-only; editing one saves a copy to the user's folder.
- Profile editor:
  - Device info, protocol, default serial settings, default Unit ID, allowed new-ID range.
  - Authentication method and full password encoding settings, with an optional stored password.
  - Default checksum, timeout/retries, named parameters, and the command steps (JSON, with "add step" templates).
  - Verification settings, power-cycle flag and notes.
  - Test build (Ctrl+B) shows the exact packets without sending anything.
- HEX command builder (F7):
  - Live build of any template with a per-field breakdown, a CRC check hint, and password masking (reveal optional).
  - Send over the current connection in any mode, after confirmation (Ctrl+R).
  - Reply checks: any reply / none / HEX pattern, plus an optional CRC check.
- `ConnectionManager.packet_client()`: send complete packets on raw links too.

### Dependencies
- No changes.

## [0.4.0] - 2026-12-10 - Stage 4: Unit ID manager

### Added
- Unit ID manager page (F9, or Ctrl+U on a scanner row):
  - Pick a discovered device or enter the current ID, enter the new ID, pick a device profile.
  - Enter a password if the profile needs one. It is masked in the input, preview, traffic monitor and logs.
  - Ctrl+B previews every packet as exact HEX. The Modbus TCP transaction ID is shown as `?? ??`.
  - Ctrl+R first checks that the new ID is free (read-only probe), then asks for confirmation and sends.
  - Duplicate IDs found by the last scan or by the probe are flagged before anything is sent.
- ID change engine (`core/device_id_manager.py`):
  - Builds the whole plan before sending. Runs steps in order and stops at the first failure.
  - Step types: Modbus write (FC06/FC16), read with optional data check, vendor HEX packet
    (complete frame, or a PDU framed as Modbus RTU/TCP), and delay.
  - Per step: target unit (current / new / broadcast / fixed), timeout, retries, delay after.
  - Reply checks per step: Modbus reply without exception, any reply, a HEX pattern with
    wildcards, Modbus CRC check, or no reply.
- Verification: success is reported only when the device answers the NEW ID with normal data.
  - Optionally the register data must match (for example the new ID).
  - A Modbus exception at the new ID is NOT treated as success.
  - The old ID is checked as well, and the result says if it still answers.
  - After a failed step, the new ID is probed so the user knows whether the change happened anyway.
  - Profiles for devices that apply the ID after a restart report "unverified" and offer Verify (Ctrl+F).
- HEX template engine (`core/command_builder.py`):
  - Placeholders: `[CURRENT_ID]`, `[NEW_ID]`, `[PASSWORD]`, `[FUNCTION]`, `[REGISTER]`, profile parameters.
  - Number formats: u8/u16/u32 (big, little, word-swapped), signed, ASCII digits, hex-ASCII, BCD.
  - Quoted ASCII text with escapes.
  - `[CRC16]` and `[CHECKSUM:algo]` with a `[CHECKSUM_START]` marker.
  - Strict whitelist parser: templates and profiles can never run code.
- Password encodings: HEX, ASCII, decimal number, decimal bytes, BCD. Options: fixed length
  with padding (left/right), byte order, and transform (none / invert / XOR).
- Checksums (`core/checksum.py`): CRC-16/MODBUS (LE/BE), CRC-16/CCITT-FALSE, CRC-16/XMODEM,
  CRC-8, SUM8, LRC, XOR8, SUM16 (BE/LE). Verified against the standard check values.
- Device profile model and validation (`config/device_profiles.py`): JSON in `.txt` files with
  a format id and version. Three illustrative example profiles in `profiles/examples/`.
- Simulation mode (`--simulate`, `core/simulator.py`):
  - Virtual Modbus devices at units 1, 5 and 17, each with a different ID-change procedure
    (register write; password unlock + save; vendor packet with embedded password).
  - Raw modes connect to an echo device.
- Traffic records carry masked byte ranges. Echoed password bytes in replies are masked too.

### Changed
- Unread received bytes are capped at 1 MB per link (oldest dropped).

### Dependencies
- No changes.

## [0.3.0] - 2026-12-10 - Stage 3: Modbus scanner

### Added
- Scanner engine (`core/device_scanner.py`): scans a Unit ID range (default 1-247; TCP
  0-255 allowed) with configurable timeout, retries, function code 01-04, register
  address, count and delay between requests. It only sends read requests. Strategies:
  - **quick**: one request per ID.
  - **standard**: retries IDs that gave no reply or a garbled one.
  - **thorough**: retries, plus a second request to confirm each hit.
- Result classes:
  - **responding** and **exception**: confirmed.
  - **unverified**: CRC error, wrong unit, malformed reply, or a hit that could not be repeated.
  - **no-response**.
  - **error**: link failed; the remaining IDs of that target are skipped and reported.
- Gateway exceptions 0Ah/0Bh are counted as "no response", not as devices.
- Post-scan notes:
  - Flags one device (or gateway) answering every Unit ID ("not many devices").
  - Flags CRC/unverified IDs as possible wrong settings, noise, or duplicate IDs.
  - Flags gateway behaviour.
- Optional Read Device Identification (FC 43/14, basic objects) for confirmed IDs.
- Modbus TCP multi-host scans (`core/ip_ranges.py`): lists, last-octet ranges, full
  ranges and CIDR blocks (max 1024 hosts). Each host gets its own connection; an
  unreachable host is reported and skipped.
- Scanner page (F3):
  - Live progress bar with ETA, counters and a results table.
  - "Only show responding" filter (Ctrl+O), start/stop (Ctrl+R / Ctrl+X).
  - CSV export (Ctrl+E) to the user-data `scans/` folder.
  - Traffic monitor. Scan settings are remembered.
- Tests for the scanner engine, strategies, multi-host, gateway, stop, link loss
  during a scan, device identification, CSV and the scanner UI (126 tests in total).

### Fixed
- A serial port whose link was lost (USB unplugged) is released immediately, so it
  can be reopened straight away. Before, release waited for a background task.
- The active connection is now closed however the application ends (also Ctrl+C or
  an error), not only through Q / Ctrl+Q.

### Dependencies
- No changes.

## [0.2.0] - 2026-12-10 - Stage 2: Connection management

### Added
- Byte-level link layer (`core/transport.py`, `core/raw_serial.py`, `core/raw_tcp.py`):
  asynchronous serial (pyserial, reader thread) and TCP (asyncio streams) links with
  TX/RX statistics and timestamped traffic records that keep the exact raw bytes.
- Exclusive serial access: in-process port registry plus pyserial's OS-level exclusive
  lock; a port in use reports a clear "in use" error.
- RS485 direction control: driver RS485 mode (Linux TIOCSRS485 / Windows RTS toggle),
  with software RTS toggling as a fallback on POSIX when the driver has no RS485 mode.
- Modbus RTU / TCP framing and client (`core/modbus_protocol.py`, `core/modbus_client.py`,
  `core/checksum.py`): CRC16, MBAP, function 01-04 reads, 3.5-char bus silence,
  stale-input discard, transaction-id matching, and precise result states
  (ok / timeout / crc-error / wrong-unit / exception / invalid / link-error).
- Connection manager (`core/connection_manager.py`): one active connection, states
  connecting / connected / disconnecting / lost, unexpected disconnect detection
  (USB unplug, remote close).
- Connection profiles (`config/connection_profiles.py`): named JSON profiles in the
  user-data `connections/` folder with validation, overwrite/delete confirmation.
- UI: Connect (F8) / Disconnect (F10), live status bar (state, endpoint, TX/RX bytes),
  Modbus "test read" panel (Ctrl+T) showing TX/RX HEX, timing and decoded values,
  traffic monitor, connection profile manager (Ctrl+P), confirmation dialogs.
- Tests: client verified against pymodbus' server over TCP and over a virtual serial
  cable (ptys), scripted faulty devices, manager/profile/UI tests (102 tests in total).
- docs/COMMUNICATION_PROTOCOLS.md.

### Changed
- Connecting saves the used settings for that mode (same as Ctrl+S).
- F6 footer label is now "Devices" (device profiles) to avoid confusion with
  connection profiles.

### Dependencies
- No changes. pymodbus stays in the lock: its server is the reference device in the
  test suite and is planned for the simulation mode; the client side uses the
  project's own framing so raw bytes and vendor-specific packets stay under control.

## [0.1.0] - 2026-12-10 - Stage 1: Application foundation

### Added
- Project structure (`modbus_utility/` package: `setup`, `config`, `core`, `ui`).
- First-run setup manager (`main.py` + `modbus_utility/setup/`): detects OS,
  architecture, Raspberry Pi model and Python version; checks `.venv`, verifies every
  installed package version against `requirements-lock.txt`; offers Automatic setup
  (creates `.venv`, hash-verified install, `pip check`), Manual setup (prints the exact
  commands) or Quit; supports retry, `--check`, `--repair`, `--yes`, `--manual`,
  offline install from `./wheelhouse`, and internet/proxy detection.
- Launchers `run.sh` (Linux / Raspberry Pi OS / macOS) and `run.bat` (Windows).
- Textual TUI: `MODBUS UTILITY` dashboard with the five communication modes,
  connection status bar, event log, help screen (F1), keyboard navigation and
  F-key shortcuts, responsive layout for narrow terminals.
- Configuration pages: serial (port auto-detection, baud, data bits, parity, stop
  bits, read/write timeout, RS485 direction control) and TCP (host, port, connect/
  receive timeout) with validation; settings persist per mode in the user-data folder.
- Rotating log file in the user-data folder.
- Unit tests (unittest) for setup framework, settings, launchers and TUI (headless).
- Documentation: README, INSTALLATION, DEPENDENCY_MANAGEMENT, ARCHITECTURE,
  USER_GUIDE, TROUBLESHOOTING.

### Dependencies
Initial lock (Python 3.11, 3.12, 3.13, 3.14 tested). All packages are pure-Python wheels.

| Package | Version | Why this version |
|---|---|---|
| textual | 8.2.8 | Latest 8.2.x patch, released 2026-06-30, mature |
| rich | 14.3.4 | Last 14.x release; 15.0.0 (new major) deliberately avoided |
| pymodbus | 3.16.2 | Contains the 3.16 serial-RTU fixes; 3.16.0 was yanked, 3.16.3 is too fresh |
| pyserial | 3.5 | Current stable release |
| markdown-it-py | 4.0.0 | Transitive (textual/rich), mature |
| mdit-py-plugins | 0.5.0 | Transitive (textual), released with markdown-it-py 4.0 |
| linkify-it-py | 2.0.3 | Transitive (textual), mature |
| uc-micro-py | 1.0.3 | Transitive (linkify-it-py) |
| mdurl | 0.1.2 | Transitive (markdown-it-py) |
| pygments | 2.20.0 | Transitive; 2.19.2 has PYSEC-2026-2987 (ReDoS) |
| platformdirs | 4.5.1 | Transitive (textual); newer 4.6-4.14 series churned heavily |
| typing-extensions | 4.15.0 | Transitive (textual), mature |
