# Manual and hardware test plan

The automated suite (see README, *Running the tests*) covers protocol framing,
CRCs, templates, profiles, decoding and every TUI page. It runs against:

- virtual pty serial cables,
- local TCP sockets,
- pymodbus reference servers,
- the built-in simulator.

What it **cannot** prove is behaviour on real hardware, real operating
systems and real vendor devices. This checklist covers exactly those gaps.
Work through it top to bottom; tick each box and note the device, adapter, OS
and version used.

**Safety first:** do the Unit ID change tests (section 6) on a bench device,
never on a live production bus.

---

## 0. Record the test setup

- [ ] Modbus Utility version (title bar) and git commit: ____________
- [ ] OS / version / architecture (Windows 10/11, Ubuntu/Debian, Raspberry Pi OS 32/64-bit): ____________
- [ ] Python version (`python3 --version` / `py --version`): ____________
- [ ] Serial adapter model and chip (FTDI, CH340, CP210x, Pi UART + RS485 HAT): ____________
- [ ] Devices under test (make, model, firmware, factory Unit ID, baud): ____________

## 1. Installation and launchers

| # | Test | Expected |
|---|---|---|
| 1.1 | Windows: fresh clone, `run.bat`, choose **A** | `.venv` created, locked packages installed, UI starts |
| 1.2 | Windows: `run.bat` again | Starts immediately, no download (works with network unplugged) |
| 1.3 | Linux PC: fresh clone, `./run.sh` | Same as 1.1 |
| 1.4 | Raspberry Pi OS: fresh clone, `./run.sh` | Same as 1.1; note install time |
| 1.5 | Raspberry Pi with an older Python (below 3.11) | Clear message with install guidance, exit code 4 |
| 1.6 | `run.sh --check` / `run.bat --check` | Environment report, exit 0 when ready |
| 1.7 | Delete `.venv\Lib\site-packages\rich` (or uninstall one package), start | Mismatch detected, repair offered and works |
| 1.8 | Headless SSH session (PuTTY / phone SSH app) | UI renders, all keys work |
| 1.9 | `run.sh --simulate` / `run.bat --simulate` | Title shows SIMULATION MODE |

## 2. Simulation dry run (no hardware needed - do this first)

Start with `--simulate`. All connections go to virtual devices (Modbus units 1, 5, 17; raw modes echo).

- [ ] 2.1 Main menu → 1 (MODBUS RTU) → F8: status turns green "SIMULATED Modbus RTU bus".
- [ ] 2.2 F3 → Ctrl+R with range 1-20: units 1, 5, 17 CONFIRMED, others NO RESPONSE.
- [ ] 2.3 Highlight unit 1, Ctrl+U → profile "Example - Unit ID in holding register", new ID 42 → Ctrl+B preview → Ctrl+R → Y: result **VERIFIED**.
- [ ] 2.4 Unit 5 with "Password unlock then save":
  - Password `9999` gives STEP-FAILED with "Unit 5 still answers".
  - Password `1234` gives VERIFIED.
  - Password bytes show as `**` everywhere.
- [ ] 2.5 Unit 17 with "Vendor packet with embedded password", password `1234` → VERIFIED.
- [ ] 2.6 Try new ID = an ID that already answers → duplicate warning before sending; cancel sends nothing.
- [ ] 2.7 F6: duplicate an example, edit it, Test build (Ctrl+B), save, export (password excluded), delete, import it back.
- [ ] 2.8 F7: send `[CURRENT_ID] 03 00 00 00 01 [CRC16]` → reply shown.
- [ ] 2.9 Main menu → 4 (RAW RS232) → F8 → F4: send `Hello` (ASCII + CRLF) → echoed; switch views (HEX/ASCII/decimal).
- [ ] 2.10 Open `<data folder>/logs/modbus_utility.log`: no password values appear.

## 3. Serial port handling (any RS232/RS485 adapter)

- [ ] 3.1 Plug in the adapter, F2 on MODBUS RTU, F5 → the port appears with a description.
- [ ] 3.2 Linux/Pi: user not in `dialout` → readable "permission denied" error; after `sudo usermod -aG dialout $USER` + re-login it connects.
- [ ] 3.3 Connect (F8) → status CONNECTED; F10 → DISCONNECTED; repeat 5×.
- [ ] 3.4 Open the same port in another program first → Modbus Utility reports the port busy.
- [ ] 3.5 Unplug the adapter while connected → status CONNECTION LOST within a few seconds, no crash. Re-plug → connect works again without restarting.
- [ ] 3.6 Quit with Q while connected → port is released (another program can open it).

## 4. Modbus RTU on a real RS485 bus

Use at least one device with a known Unit ID and baud rate.

- [ ] 4.1 Correct settings, Ctrl+T test read (FC03, a register from the manual) → OK with values matching the device display/manual.
- [ ] 4.2 RS485 direction "auto" with an auto-direction adapter → works.
- [ ] 4.3 Adapter/HAT that needs RTS (e.g. Pi UART + MAX485 with DE/RE on RTS): "RTS high while transmitting" → works; "auto" → no replies (documents the need).
- [ ] 4.4 Scan 1-247, standard strategy → the device is CONFIRMED at its ID; nothing else confirmed (single device).
- [ ] 4.5 Two or more devices on the bus → all found; response times plausible.
- [ ] 4.6 Wrong parity → no CONFIRMED IDs; CRC/UNVERIFIED notes suggest checking settings.
- [ ] 4.6a Auto sweep: set the device to 19200 (or 4800 / 115200), keep the app at 9600, scan with *Auto* on → found at step "19200 baud, FC03"; the scan keeps going through all steps (or press Stop); the save-baud dialog appears; Change Unit ID works without reconnecting.
- [ ] 4.6e Two devices with different IDs (and, if possible, different baud rates) → both appear in *Responded devices*; the scan does not stop by itself; Change Unit ID on each works (link switches baud rate).
- [ ] 4.6b Auto sweep, device at a baud rate outside the list (e.g. 38400) → all 16 steps run, link goes back to 9600, the custom dialog appears; entering 38400 finds the device.
- [ ] 4.6c Device that only supports FC04 (input registers) → found at "9600 baud, FC04" (or FC03 exception counts as found).
- [ ] 4.6d Stop (Ctrl+X) in the middle of the sweep → stops; the link returns to the original baud rate.
- [ ] 4.7 Stop a running scan (Ctrl+X) → stops after the current request; partial results kept; Ctrl+E exports CSV.
- [ ] 4.8 FC43 device identification enabled → info shown for devices that support it, harmless for others.
- [ ] 4.9 Baud rates used in the field (9600, 19200, 38400, 115200) and parities (8N1, 8E1, 8N2) each give a clean test read.
- [ ] 4.10 Long scan (1-247, thorough) → UI stays responsive (menus, scrolling) during the scan.

## 5. Modbus TCP

- [ ] 5.1 Native Modbus TCP device: F8 connects, Ctrl+T test read OK.
- [ ] 5.2 Wrong IP / port → clear connect error (timeout / refused), no hang.
- [ ] 5.3 Scan 1-247 on the device → note whether it answers on every Unit ID (the "one device answering every ID" note should appear).
- [ ] 5.4 Modbus TCP→RTU gateway with RTU devices behind it → only the real RTU IDs confirmed; gateway 0A/0B exceptions counted as no-response.
- [ ] 5.5 Multi-host scan (e.g. `192.168.1.10-20`) without F8 → reachable hosts scanned, unreachable reported as errors.
- [ ] 5.6 Pull the network cable while connected → CONNECTION LOST, recovery after re-plug.

## 6. Unit ID change on real devices (bench only)

For each device family you need:

- [ ] 6.1 Create a profile from the manual (F6, Ctrl+N). Note manual section: ________
- [ ] 6.2 Test build (Ctrl+B) → compare every packet byte with the manual (register numbering 0- vs 1-based!).
- [ ] 6.3 F9: preview, then Change ID → **VERIFIED**; the device display/config tool shows the new ID.
- [ ] 6.4 Old ID no longer answers (result does not report "old ID still answers"), unless the device needs a save/restart.
- [ ] 6.5 Power-cycle the device → it still uses the new ID (stored permanently). If not: add the save command step.
- [ ] 6.6 Device that needs a restart: profile with "needs a power cycle" → UNVERIFIED → power-cycle → Verify (Ctrl+F) → VERIFIED.
- [ ] 6.7 Password-protected device: wrong password → STEP-FAILED (or VERIFY-FAILED), device unchanged; right password → VERIFIED.
- [ ] 6.8 Duplicate ID: target ID already used by another device on the bus → warning before sending.
- [ ] 6.9 Modbus TCP device: ID change verified; IP address unchanged (as the warning says).
- [ ] 6.10 Change back to the original ID → VERIFIED.
- [ ] 6.11 Log file and screen: password never visible unmasked (except with "Show password in preview").
- [ ] 6.12 Broadcast-based procedure (if a device uses Unit 0): only ONE device on the bus during the test!

## 7. Device profiles across machines

- [ ] 7.1 Export a profile on Windows, import on the Pi (and vice versa) → identical, validated.
- [ ] 7.2 Export with "Include password" → warning shown; file contains it. Without → it does not.
- [ ] 7.3 Hand-edit a profile file with a mistake (e.g. `"function": 5`) → import rejected with the reason.
- [ ] 7.4 Update the program (`git pull`) → profiles, settings and logs in the data folder are untouched.

## 8. Raw communication (F4)

- [ ] 8.1 RS232 loopback (short TX-RX on the adapter): RAW RS232, F8, F4, send HEX `55 AA` → TX and identical RX.
- [ ] 8.2 RS232/RS485 device with an ASCII protocol (e.g. `AT` commands, scale, barcode reader): ASCII + CR/LF → readable replies.
- [ ] 8.3 Device streaming data continuously → packets grouped sensibly (tune RX packet gap), counters increase, UI responsive.
- [ ] 8.4 Known register value (e.g. float from a meter manual) captured raw → FLOAT32 view with the right byte/word order shows the expected number.
- [ ] 8.5 RAW TCP to a serial device server (e.g. port 4001) → bidirectional data.
- [ ] 8.6 RAW RS485 on a 2-wire bus with an RTS-direction adapter → TX and RX both work.
- [ ] 8.7 Leave the raw terminal running for 1 hour with traffic → memory stable, no slowdown.

## 9. HEX command builder (F7) on hardware

- [ ] 9.1 Build a known Modbus read with `[CRC16]` → device replies; compare with the Ctrl+T result.
- [ ] 9.2 Pattern check: expected reply pattern → ✔; wrong pattern → ✖.

## 10. User interface

- [ ] 10.1 Windows Terminal, classic cmd.exe console and PowerShell: colours and box lines readable.
- [ ] 10.2 80×24 terminal and a small SSH window: every page (F1-F10) usable, nothing cut off without scrolling.
- [ ] 10.3 Keyboard only (no mouse): reach every field and button with Tab / shortcuts.
- [ ] 10.4 Raspberry Pi local console (no desktop) and over SSH.

---

## Reporting a problem

Note the test number, what you did, and what happened. Attach:

- `<data folder>/logs/modbus_utility.log`,
- a screenshot of the page,
- the traffic monitor lines (TX/RX HEX),
- the profile file (export without password).
