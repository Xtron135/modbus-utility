# Changelog

All notable changes to Modbus Utility are documented here.
Dependency changes MUST be recorded in the "Dependencies" section of each release
(see docs/DEPENDENCY_MANAGEMENT.md).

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
