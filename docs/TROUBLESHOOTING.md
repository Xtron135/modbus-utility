# Troubleshooting

## Setup / launcher

| Symptom | Cause / fix |
|---|---|
| `needs Python 3.11 or newer, but none was found` | Install Python (see INSTALLATION.md). Or point to one: `MODBUS_UTILITY_PYTHON=/usr/bin/python3.12 ./run.sh` / `set MODBUS_UTILITY_PYTHON=C:\Python312\python.exe` |
| Windows opens the Microsoft Store when typing `python` | The Store alias is not a real Python. Install from python.org or winget; `run.bat` prefers the `py` launcher. |
| `venv support: FAIL ... ensurepip` | Debian/Ubuntu/Pi: `sudo apt install python3-venv` |
| `pip exited with code 1` + network errors | No internet or proxy needed: set `HTTPS_PROXY`, or use an offline `wheelhouse/` (INSTALLATION.md) |
| `THESE PACKAGES DO NOT MATCH THE HASHES` | Corrupted download or a mirror serving different files. Retry; check `PIP_INDEX_URL`. Never remove `--require-hashes`. |
| `Setup is required but no terminal is attached` | Running from a script/service: add `--yes`. |
| `Virtual environment: broken` | Python was upgraded/removed after `.venv` was created: `./run.sh --repair` |
| `Locked packages: ... installed X, locked Y` | Someone upgraded a package in `.venv`. Start normally and accept Automatic setup. |
| `Python 3.x is newer than the tested range` | Works in most cases; if anything fails, install a tested version (3.11-3.14). |

## Serial ports

| Symptom | Fix |
|---|---|
| Linux: `Serial port access: WARN` / permission denied | `sudo usermod -aG dialout $USER`, then log out and in |
| No ports detected | Check cable/driver (`dmesg`, Device Manager). You can still type the port name. Raspberry Pi UART: enable it with `raspi-config` (Interface Options → Serial Port, disable login shell) and use `/dev/serial0`. |

## Connecting

| Message | Meaning / fix |
|---|---|
| `... is in use by another program` | Close the other program (another terminal, SCADA, a second Modbus Utility). On Linux check `fuser /dev/ttyUSB0`. |
| `... is already open in Modbus Utility` | Disconnect (F10) first. |
| `cannot open ...: Permission denied` | Linux: add yourself to `dialout` (see above). |
| `cannot open ...: No such file or directory` | Wrong port name or adapter unplugged - F5 to rescan. |
| `connection ... refused` | Nothing listens on that IP/port (wrong port, service disabled). |
| `timed out after N s` | Wrong IP, device off, different subnet, firewall. Check with `ping`. |
| `cannot resolve host` | Typo in the host name or no DNS. Use the IP address. |
| `RS485 RTS mode not supported ... on Windows` | Use *Automatic* direction, or *RTS high* (Windows cannot do RTS low). |
| `cannot control RTS` | The port has no RTS line (e.g. virtual port); use *Automatic*. |
| Status `CONNECTION LOST` | Adapter unplugged or remote side closed the socket. Press F10, fix, F8. |

## Modbus test read

| Status | Check |
|---|---|
| TIMEOUT | Unit ID, A/B wiring (swap A/B), baud rate, parity/stop bits, 120 Ω termination, RS485 direction setting, device powered |
| CRC-ERROR | Baud/parity mismatch, noise, missing termination/bias, two devices with the same ID |
| WRONG-UNIT | Another device answered; duplicate IDs or a gateway mapping |
| EXCEPTION 02 | Device is there; the register address does not exist (addresses are 0-based on the wire: "40001" = holding register 0) |
| EXCEPTION 0B | Gateway reached, but the serial device behind it did not answer |

## Scanner

| Observation | Likely cause |
|---|---|
| Every ID responds (TCP) | Device or gateway ignores the Unit ID. Use the one ID the manual specifies (often 1 or 255). |
| Nothing responds (RTU) | Wrong baud/parity, A/B swapped, wrong function/register (try FC03 address 0, or FC04), or the timeout is too short. Try a single ID with Ctrl+T first. |
| UNVERIFIED at one ID | Two devices share that ID (both answer → CRC error), or noise. |
| UNVERIFIED at many IDs | Wrong serial settings, missing termination/bias, or the RS485 direction setting. |
| Gateway: everything NO-RESPONSE with exception 0B | The gateway is fine. The serial side behind it is wrong (settings, wiring) or the devices are off. |
| Scan is slow | Lower the timeout, use *quick*, narrow the ID range, set the delay to 0. |

## Terminal display

* Use a terminal with at least 80×24 characters; below 90 columns the menu stacks vertically.
* Windows: Windows Terminal gives the best result. In the classic console, colours/box characters may be simplified.
* Over SSH set a UTF-8 locale (`LANG=C.UTF-8`) and `TERM=xterm-256color`.

## Logs

`logs/modbus_utility.log` in the user-data folder (INSTALLATION.md → User data).
