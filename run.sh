#!/bin/sh
# Modbus Utility launcher for Linux / Raspberry Pi OS / macOS.
#
#   ./run.sh                start (sets up .venv on first run, after asking)
#   ./run.sh --check        report environment status only
#   ./run.sh --yes          non-interactive first-run setup
#   ./run.sh --manual       print manual setup commands
#   ./run.sh --repair       rebuild .venv from the lock file
#
# Set MODBUS_UTILITY_PYTHON=/path/to/python3.x to force a specific interpreter.
# The .venv creation, dependency verification and installation are done by the
# shared Python bootstrap (modbus_utility/setup) so Windows and Linux behave the same.
set -u

# 1. Locate the project directory (works through symlinks to this script).
SCRIPT="$0"
while [ -h "$SCRIPT" ]; do
    LINK=$(readlink "$SCRIPT")
    case "$LINK" in
        /*) SCRIPT="$LINK" ;;
        *) SCRIPT="$(dirname "$SCRIPT")/$LINK" ;;
    esac
done
PROJECT_DIR=$(cd "$(dirname "$SCRIPT")" && pwd -P) || exit 1
cd "$PROJECT_DIR" || exit 1

# 2. Find a compatible Python (3.11+). Prefer tested versions, newest first.
py_ok() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

PYTHON=""
if [ -n "${MODBUS_UTILITY_PYTHON:-}" ]; then
    if py_ok "$MODBUS_UTILITY_PYTHON"; then
        PYTHON="$MODBUS_UTILITY_PYTHON"
    else
        echo "MODBUS_UTILITY_PYTHON=$MODBUS_UTILITY_PYTHON is not a working Python 3.11+." >&2
        exit 4
    fi
else
    for candidate in python3.13 python3.12 python3.11 python3 python3.14 python3.15 python; do
        if command -v "$candidate" >/dev/null 2>&1 && py_ok "$candidate"; then
            PYTHON=$(command -v "$candidate")
            break
        fi
    done
fi

if [ -z "$PYTHON" ]; then
    echo "Modbus Utility needs Python 3.11 or newer, but none was found." >&2
    echo "" >&2
    if [ -r /etc/os-release ] && grep -qiE '^(ID|ID_LIKE)=.*(debian|ubuntu|raspbian)' /etc/os-release; then
        echo "Install it with:" >&2
        echo "  sudo apt update && sudo apt install python3 python3-venv python3-pip" >&2
    elif command -v dnf >/dev/null 2>&1; then
        echo "Install it with:  sudo dnf install python3 python3-pip" >&2
    elif command -v pacman >/dev/null 2>&1; then
        echo "Install it with:  sudo pacman -S python python-pip" >&2
    elif command -v brew >/dev/null 2>&1; then
        echo "Install it with:  brew install python@3.12" >&2
    else
        echo "Install Python 3.11+ from your package manager or https://www.python.org/" >&2
    fi
    echo "See docs/INSTALLATION.md for details." >&2
    exit 4
fi

# 3-7. Check/create .venv, verify locked versions, install (with consent), launch.
exec "$PYTHON" "$PROJECT_DIR/main.py" "$@"
