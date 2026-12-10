#!/usr/bin/env python3
"""Modbus Utility entry point.

Usage:  run.sh / run.bat (recommended)  or  python3 main.py [--check|--manual|--repair] [-y]

This file intentionally uses only very old Python syntax at module level so
that an unsupported interpreter prints a clear message instead of a SyntaxError.
"""
import os
import sys

MIN_PYTHON = (3, 11)


def _main():
    if sys.version_info[:2] < MIN_PYTHON:
        sys.stderr.write(
            "Modbus Utility needs Python %d.%d or newer (found %s).\n"
            "See docs/INSTALLATION.md for installation instructions.\n"
            % (MIN_PYTHON[0], MIN_PYTHON[1], sys.version.split()[0])
        )
        return 4

    from pathlib import Path

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    from modbus_utility.setup import bootstrap

    argv = sys.argv[1:]
    if os.environ.get(bootstrap.BOOTSTRAPPED_ENV) != "1":
        # Not yet verified: check (and if needed set up) the environment first.
        code = bootstrap.run(root, argv)
        if code is not None:
            return code
    # Here we run inside the verified project venv; pass only app arguments on.
    app_argv = bootstrap.build_parser().parse_known_args(argv)[1]

    from modbus_utility.ui.app import run_app

    return run_app(app_argv)


if __name__ == "__main__":
    sys.exit(_main())
