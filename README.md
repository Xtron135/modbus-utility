# Modbus Utility

Terminal-based (TUI) tool for industrial commissioning and troubleshooting:
scan Modbus RTU/TCP devices, change Unit (slave) IDs, and monitor raw RS485 /
RS232 / TCP traffic. Runs entirely in a terminal - Windows, Linux, Raspberry Pi
OS and headless/SSH sessions. No GUI, browser or web server required.

> **Status: Stage 3 (Modbus scanner).** Setup manager, launchers, TUI,
> serial/TCP connections, Modbus test reads, traffic monitor, connection profiles
> and the RTU/TCP Unit ID scanner (incl. multi-IP) are implemented. ID change,
> device profiles and the raw terminal come in later stages (see [Roadmap](#roadmap)).

## Quick start

Requirements: **Python 3.11 or newer** (3.11 - 3.14 tested). Nothing else
needs to be installed by hand - the launcher creates a private `.venv` and
installs the exact locked dependency versions after asking you.

**Linux / Raspberry Pi**
```sh
git clone https://github.com/Xtron135/modbus-utility.git
cd modbus-utility
./run.sh
```

**Windows** (Command Prompt or PowerShell, Windows Terminal recommended)
```bat
git clone https://github.com/Xtron135/modbus-utility.git
cd modbus-utility
run.bat
```

First run shows an environment report and asks:
`[A]utomatic setup  [M]anual setup  [Q]uit`. Later runs start immediately when
the environment is valid (no network access, no reinstall, no upgrades).

Launcher options (same for `run.sh` and `run.bat`):

| Option | Effect |
|---|---|
| `--check` | Report environment status only (exit code 0 = ready) |
| `--yes` | Install/repair without prompting (scripts, automation) |
| `--manual` | Print the manual setup commands |
| `--repair` | Rebuild `.venv` from the lock file |
| `--no-launch` | Prepare the environment but do not start the UI |
| `--data-dir PATH` | Use another folder for settings/logs/profiles |

Details: [docs/INSTALLATION.md](docs/INSTALLATION.md).

## Using it

| Key | Action |
|---|---|
| ↑/↓ + Enter, or 1-5 | Select a communication mode |
| F1 | Help |
| F2 | Connection configuration |
| F3 | Modbus device scanner (Ctrl+R start, Ctrl+X stop, Ctrl+E export CSV) |
| F5 | Refresh / re-detect serial ports |
| F8 | Connect (configuration page) |
| F10 | Disconnect |
| Ctrl+T | Modbus test read (Modbus configuration page) |
| Ctrl+P | Connection profiles |
| Ctrl+S | Save configuration |
| Esc | Back |
| Q / Ctrl+Q | Quit |

Modes: MODBUS RTU (RS485), MODBUS TCP (Ethernet), RAW RS485, RAW RS232 (HEX/ASCII), RAW TCP.
See [docs/USER_GUIDE.md](docs/USER_GUIDE.md).

## Project layout

```
main.py                  entry point (environment check -> TUI)
run.sh / run.bat         launchers
requirements.txt         direct dependencies (exact pins)
requirements-lock.txt    full hash-locked dependency set
modbus_utility/
  setup/                 first-run setup manager (stdlib only)
  config/                settings model, validation, persistence, data paths
  core/                  communication layer (no UI imports)
  ui/                    Textual screens and widgets
tests/                   unittest suite
tools/                   maintenance helpers (dependency lock constraints)
docs/                    documentation
```

User settings, logs and device profiles are stored **outside** the program
folder (`%APPDATA%\ModbusUtility` on Windows, `~/.local/share/modbus-utility`
on Linux), so updating the program never overwrites them.

## Running the tests

```sh
.venv/bin/python -m unittest discover -s tests -t .        # Linux / Pi
.venv\Scripts\python.exe -m unittest discover -s tests -t . # Windows
```

## Roadmap

1. **Foundation** - setup manager, launchers, TUI, navigation, configuration pages ✅
2. **Connection management** - serial/TCP connect, disconnect, connection profiles ✅
3. **Modbus scanner** - RTU/TCP Unit ID scanning with progress and results ✅
4. Unit ID manager - vendor-specific ID change procedures, passwords, verification
5. Device profiles & HEX command builder - TXT import/export, templates, CRC
6. Raw communication - RS485/RS232/TCP terminal with decoding
7. Testing & documentation - hardware testing, final guides

## Documentation

- [Installation](docs/INSTALLATION.md)
- [Dependency management](docs/DEPENDENCY_MANAGEMENT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Communication protocols](docs/COMMUNICATION_PROTOCOLS.md)
- [User guide](docs/USER_GUIDE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Changelog](CHANGELOG.md)
