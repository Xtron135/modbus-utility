# Installation

## Supported platforms

| Platform | Status |
|---|---|
| Linux x86_64 (Debian, Ubuntu, Fedora, Arch, ...) | Supported, tested (Ubuntu 24.04) |
| Raspberry Pi OS (Bookworm: Python 3.11, Trixie: Python 3.13), 32/64-bit | Supported; dependencies are pure-Python so no compilation is needed |
| Headless Linux / SSH sessions | Supported (no GUI needed) |
| Windows 10 / 11 | Supported; Windows Terminal recommended (classic console works with reduced styling) |
| macOS | Works via `run.sh`, not a primary target |

## Python requirement

* **Minimum:** Python 3.11
* **Tested:** 3.11, 3.12, 3.13, 3.14
* **Newer (3.15+):** allowed, shown as a warning ("untested")

`main.py` refuses to run on Python < 3.11 and prints OS-specific install
instructions.

### Installing Python

| OS | Command |
|---|---|
| Windows | `winget install --id Python.Python.3.12 -e` or https://www.python.org/downloads/windows/ (tick *Add python.exe to PATH*, keep *py launcher*) |
| Debian / Ubuntu / Raspberry Pi OS | `sudo apt update && sudo apt install python3 python3-venv python3-pip` |
| Fedora | `sudo dnf install python3 python3-pip` |
| Arch | `sudo pacman -S python python-pip` |

On Debian-based systems `python3-venv` is required; without it the setup
manager reports *venv support: FAIL* with the exact `apt` command.

## Automatic setup (recommended)

```sh
./run.sh          # Linux / Pi
run.bat           # Windows
```

What the launcher does:

1. Locates the project folder (works from any directory and through symlinks).
2. Finds Python 3.11+ (`MODBUS_UTILITY_PYTHON` override → tested versions first →
   newer versions). On Windows it uses the `py` launcher, then `python.exe`.
3. Runs `main.py`, which checks: OS/architecture, Python version, `.venv`
   health, **the installed version of every locked package**, and serial-port
   permissions (Linux `dialout` group).
4. If everything is valid it starts the UI immediately with `.venv`'s Python -
   no activation needed, no network access, nothing reinstalled.
5. Otherwise it lists the problems and asks
   `[A]utomatic setup  [M]anual setup  [Q]uit`.
   Automatic setup creates `.venv`, installs `requirements-lock.txt` with
   `pip install --require-hashes --no-deps --only-binary=:all:`, re-verifies all
   versions and runs `pip check`. On failure it prints troubleshooting hints and
   offers **Retry**.

Nothing is installed system-wide and nothing is installed without your
confirmation. For unattended installs use `--yes`. If no terminal is attached
and `--yes` was not given, setup is **not** performed (exit code 2).

### Exit codes

| Code | Meaning |
|---|---|
| 0 | OK |
| 1 | `--check`: environment not ready |
| 2 | Setup required but declined / not confirmed |
| 3 | Setup failed or cannot be done automatically |
| 4 | No supported Python |

## Manual setup

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes --no-deps --only-binary=:all: -r requirements-lock.txt
.venv/bin/python main.py
```
Windows:
```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --require-hashes --no-deps --only-binary=:all: -r requirements-lock.txt
.venv\Scripts\python.exe main.py
```
`./run.sh --manual` prints these commands with your actual paths.

## Offline installation (wheelhouse)

All locked packages are pure-Python wheels, so one wheelhouse works on every OS
and CPU architecture. On a machine with internet:

```sh
python3 -m pip download --require-hashes --no-deps --only-binary=:all: \
    -r requirements-lock.txt -d wheelhouse
```

Copy the `wheelhouse/` folder into the project folder on the offline machine
and run the launcher. The setup manager detects it and installs with
`--no-index --find-links wheelhouse` (hash-checked, no network).

## Proxy

pip honours `HTTPS_PROXY` / `HTTP_PROXY`. When a proxy is configured the
internet check is skipped and pip uses the proxy.

## User data

| OS | Location |
|---|---|
| Windows | `%APPDATA%\ModbusUtility\` |
| Linux / Pi | `$XDG_DATA_HOME/modbus-utility/` (default `~/.local/share/modbus-utility/`) |
| macOS | `~/Library/Application Support/ModbusUtility/` |

Contents: `settings.json`, `connections/*.json` (connection profiles),
`scans/scan-*.csv` (exported scan results),
`logs/modbus_utility.log` (rotating, 5 × 1 MB), `DeviceProfile/*.txt` (device profiles). Override with the environment variable
`MODBUS_UTILITY_HOME` or `--data-dir PATH` (e.g. portable USB installs).

`--simulate` starts the program with virtual devices instead of real serial
ports and sockets. Use it to check an installation or to learn the program
without hardware (see USER_GUIDE.md, *Simulation mode*).

## Updating the program

`git pull` (or replace the program folder). User data is not touched. If the
update changed `requirements-lock.txt`, the next start detects the version
difference and asks before installing the new locked versions.

## Recovery

| Situation | Fix |
|---|---|
| `.venv` broken / Python upgraded or removed | `./run.sh --repair` (or delete `.venv` and start again) |
| A package was upgraded by hand | Start normally: the version mismatch is detected and repaired after confirmation |
| Settings file corrupt | Automatically backed up as `settings.json.corrupt-<time>`, defaults are used |

See also [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
