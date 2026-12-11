# Modbus Utility

Terminal-based (TUI) tool for industrial commissioning and troubleshooting:
scan Modbus RTU/TCP devices, change Unit (slave) IDs, and monitor raw RS485 /
RS232 / TCP traffic. Runs entirely in a terminal - Windows, Linux, Raspberry Pi
OS and headless/SSH sessions. No GUI, browser or web server required.

> **Status: all 7 development stages implemented (v0.9.1).** Setup manager,
> launchers, serial/TCP connections, scanner, Unit ID manager, device profiles,
> HEX command builder, raw terminal and a simulation mode are implemented and
> covered by automated tests. Real-hardware validation is still to be done with
> [docs/HARDWARE_TEST_PLAN.md](docs/HARDWARE_TEST_PLAN.md).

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
| `--simulate` | Virtual devices instead of real ports (try everything without hardware) |

Details: [docs/INSTALLATION.md](docs/INSTALLATION.md).

## Using it

| Key | Action |
|---|---|
| ↑/↓ + Enter, or 1-5 | Select a communication mode |
| F1 | Help |
| F2 | Connection configuration (F8 connect, Ctrl+T test read, Ctrl+P connection profiles, Ctrl+S save) |
| F3 | Modbus device scanner (also the big SCAN DEVICES button): F8 connect, Ctrl+R start, Ctrl+X stop, Ctrl+E export CSV, Ctrl+U change ID of the selected device |
| F4 | Raw communication terminal (Enter send, ↑/↓ history, Ctrl+L clear) |
| F5 | Refresh / re-detect serial ports |
| F6 | Device profile library (Ctrl+N/E/D new/edit/duplicate, Del, Ctrl+O import, Ctrl+W export) |
| F7 | HEX command builder (Ctrl+B build, Ctrl+R send) |
| F9 | Unit ID manager (Ctrl+B preview, Ctrl+R change, Ctrl+F verify) |
| F10 | Disconnect |
| Esc | Back |
| Q / Ctrl+Q | Quit |

**Try it without hardware:** `./run.sh --simulate` (or `run.bat --simulate`)
connects every mode to virtual devices: Modbus units 1, 5 and 17 with three
different ID-change procedures (matching the example profiles), and an echo
device for the raw modes.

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
  core/                  communication layer, Modbus, scanner, ID change, templates,
                         decoders, simulator (no UI imports)
  ui/                    Textual screens and widgets
profiles/examples/       shipped example device profiles (read-only)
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

## Development stages

1. **Foundation** - setup manager, launchers, TUI, navigation, configuration pages ✅
2. **Connection management** - serial/TCP connect, disconnect, connection profiles ✅
3. **Modbus scanner** - RTU/TCP Unit ID scanning with progress and results ✅
4. **Unit ID manager** - vendor-specific ID change procedures, passwords, preview, verification ✅
5. **Device profiles & HEX command builder** - TXT import/export, validation, templates, checksums ✅
6. **Raw communication** - RS485/RS232/TCP terminal with HEX/ASCII/decimal TX and decoded RX ✅
7. **Testing & documentation** - simulation mode, test suite, guides, hardware test plan ✅
   (hardware validation: [HARDWARE_TEST_PLAN.md](docs/HARDWARE_TEST_PLAN.md))

Known limitations:
- Not yet validated on real RS485 hardware, a Raspberry Pi, or Windows serial ports.
- The example profiles are illustrative: real devices need profiles written from their manuals.
- Modbus ASCII framing is not supported. Its LRC is available as a checksum in templates.
- No license has been chosen yet.

## Documentation

- [Installation](docs/INSTALLATION.md)
- [Dependency management](docs/DEPENDENCY_MANAGEMENT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Communication protocols](docs/COMMUNICATION_PROTOCOLS.md)
- [User guide](docs/USER_GUIDE.md)
- [Device profiles](docs/DEVICE_PROFILES.md)
- [HEX command builder & templates](docs/HEX_COMMAND_BUILDER.md)
- [Hardware test plan](docs/HARDWARE_TEST_PLAN.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Changelog](CHANGELOG.md)
