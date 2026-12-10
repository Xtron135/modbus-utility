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

## Terminal display

* Use a terminal with at least 80×24 characters; below 90 columns the menu stacks vertically.
* Windows: Windows Terminal gives the best result. In the classic console, colours/box characters may be simplified.
* Over SSH set a UTF-8 locale (`LANG=C.UTF-8`) and `TERM=xterm-256color`.

## Logs

`logs/modbus_utility.log` in the user-data folder (INSTALLATION.md → User data).
