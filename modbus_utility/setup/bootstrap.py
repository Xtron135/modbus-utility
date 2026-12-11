"""First-run setup manager / launcher logic (stdlib only).

Flow (invoked by main.py, which run.sh / run.bat call with a system Python):

1. Detect OS, architecture and Python.
2. Check the project venv, its Python and every locked package version.
3. Show the status.
4. If everything is valid -> launch the TUI with the venv interpreter.
5. Otherwise offer Automatic setup / Manual setup / Quit. Nothing is installed
   without confirmation (or an explicit --yes).
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

from . import dependency_manager as dm
from .environment_checker import EnvironmentReport, ProjectPaths, Status, build_report
from .platform_detector import MIN_PYTHON, PlatformInfo, detect_platform, python_install_guidance

#: Set by the bootstrap when it starts the app inside the verified venv.
BOOTSTRAPPED_ENV = "MODBUS_UTILITY_BOOTSTRAPPED"

EXIT_OK = 0
EXIT_NOT_READY = 1
EXIT_SETUP_DECLINED = 2
EXIT_SETUP_FAILED = 3
EXIT_PYTHON_UNSUPPORTED = 4

_COLORS = {"OK": "32", "WARN": "33", "FAIL": "31", "INFO": "36", "bold": "1", "dim": "2"}


class Console:
    """Minimal coloured console output (honours NO_COLOR and non-TTY output)."""

    def __init__(self) -> None:
        self.color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        if self.color and os.name == "nt":
            os.system("")  # enables VT100 escape processing on Windows 10+ consoles

    def style(self, text: str, key: str) -> str:
        if not self.color or key not in _COLORS:
            return text
        return f"\033[{_COLORS[key]}m{text}\033[0m"

    def print(self, text: str = "") -> None:
        print(text, flush=True)

    def header(self, text: str) -> None:
        self.print()
        self.print(self.style(text, "bold"))
        self.print(self.style("-" * len(text), "dim"))


def is_running_in_venv(paths: ProjectPaths) -> bool:
    try:
        return Path(sys.prefix).resolve() == paths.venv_dir.resolve()
    except OSError:
        return False


def print_report(con: Console, report: EnvironmentReport, verbose: bool) -> None:
    con.header("Modbus Utility - environment check")
    for check in report.checks:
        if not verbose and check.status in (Status.OK, Status.INFO) and report.ready:
            continue
        tag = con.style(f"[{check.status.value:^4}]", check.status.value)
        con.print(f"{tag} {check.name}: {check.detail}")
        for line in check.fix:
            con.print(con.style(f"         {line}", "dim"))
    if verbose and report.packages:
        con.print()
        for pkg in report.packages:
            mark = "OK" if pkg.state is dm.PackageState.OK else "FAIL"
            con.print(f"   {con.style(f'[{mark:^4}]', mark)} {pkg.describe()}")
    if report.ready and not verbose:
        con.print(con.style("[ OK ]", "OK") + " Environment valid - all locked packages match.")


def manual_instructions(paths: ProjectPaths, info: PlatformInfo) -> list[str]:
    """Exact commands for users who prefer to manage the environment themselves."""
    root = str(paths.root)
    pip_args = "--require-hashes --no-deps --only-binary=:all: -r requirements-lock.txt"
    if info.is_windows:
        return [
            f'cd /d "{root}"',
            "py -3.12 -m venv .venv            (or: python -m venv .venv)",
            rf".venv\Scripts\python.exe -m pip install {pip_args}",
            r".venv\Scripts\python.exe main.py",
        ]
    return [
        f"cd {shlex.quote(root)}",
        "python3 -m venv .venv",
        f".venv/bin/python -m pip install {pip_args}",
        ".venv/bin/python main.py          (or simply ./run.sh)",
    ]


def print_manual(con: Console, paths: ProjectPaths, info: PlatformInfo) -> None:
    con.header("Manual setup")
    con.print("Run these commands (no system-wide packages are touched):")
    for line in manual_instructions(paths, info):
        con.print("  " + line)
    con.print()
    con.print("Offline install: put the locked wheels in ./wheelhouse and append")
    con.print("  --no-index --find-links wheelhouse   to the pip command.")
    con.print("See docs/INSTALLATION.md for details.")


def ask(prompt: str, choices: str, default: str) -> str:
    """Prompt for a single-letter choice. Returns the default on EOF."""
    while True:
        try:
            answer = input(prompt).strip().lower()
        except EOFError:
            return default
        if not answer:
            return default
        if answer[0] in choices:
            return answer[0]


def run_auto_setup(con: Console, paths: ProjectPaths, report: EnvironmentReport, rebuild: bool) -> bool:
    """Create/repair .venv and install the locked dependencies. Returns success."""
    py = dm.venv_python(paths.venv_dir)

    if rebuild or report.needs_new_venv:
        ok, why = dm.has_venv_support()
        if not ok:
            con.print(con.style("[FAIL]", "FAIL") + f" Cannot create a virtual environment: {why}")
            return False
        action = "Rebuilding" if paths.venv_dir.exists() else "Creating"
        con.print(f"{action} virtual environment in {paths.venv_dir} ...")
        try:
            dm.create_venv(paths.venv_dir, clear=paths.venv_dir.exists())
        except (OSError, subprocess.CalledProcessError) as exc:
            con.print(con.style("[FAIL]", "FAIL") + f" venv creation failed: {exc}")
            return False
        con.print(con.style("[ OK ]", "OK") + " Virtual environment created.")

    wheelhouse = dm.find_wheelhouse(paths.root)
    if wheelhouse:
        con.print(f"Using local wheelhouse (offline): {wheelhouse}")
    else:
        online = dm.internet_available()
        if online is False:
            con.print(con.style("[WARN]", "WARN") + " pypi.org is not reachable. The download will probably fail.")
            con.print("       Connect to the internet, or provide a ./wheelhouse (docs/INSTALLATION.md).")
        elif online is None:
            con.print("Proxy settings detected; pip will use them.")

    cmd = dm.build_install_command(py, paths.lock_file, wheelhouse)
    con.print("Installing locked dependencies (exact versions, hash-verified):")
    con.print(con.style("  " + " ".join(cmd), "dim"))
    code = dm.run_streaming(cmd, lambda line: con.print("  | " + line))
    if code != 0:
        con.print(con.style("[FAIL]", "FAIL") + f" pip exited with code {code}.")
        con.print("Troubleshooting:")
        con.print("  - Check the internet connection / proxy (HTTPS_PROXY) or use a wheelhouse.")
        con.print("  - A hash mismatch means a corrupted or tampered download: retry, then check the mirror.")
        con.print("  - See docs/TROUBLESHOOTING.md")
        return False

    # Verification: exact versions + pip's own consistency check.
    after = build_report(paths, report.platform)
    bad = [p for p in after.packages if p.state is not dm.PackageState.OK]
    if bad or not after.venv.usable:
        con.print(con.style("[FAIL]", "FAIL") + " Verification failed: " + "; ".join(p.describe() for p in bad))
        return False
    ok, out = dm.pip_check(py)
    if not ok:
        con.print(con.style("[FAIL]", "FAIL") + f" 'pip check' reported problems:\n{out}")
        return False
    con.print(con.style("[ OK ]", "OK") + f" Verified {len(after.packages)} packages against the lock; pip check passed.")
    return True


def launch_app(paths: ProjectPaths, app_args: list[str]) -> int:
    """Start main.py with the venv interpreter and return its exit code."""
    env = dict(os.environ)
    env[BOOTSTRAPPED_ENV] = "1"
    cmd = [str(dm.venv_python(paths.venv_dir)), str(paths.root / "main.py"), *app_args]
    try:
        return subprocess.call(cmd, env=env)
    except KeyboardInterrupt:
        return 130


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Modbus Utility - checks its environment, then starts the terminal UI.",
        epilog="Application options: --data-dir PATH  (folder for settings, logs and profiles); "
               "--simulate  (virtual devices instead of real ports - no hardware needed)",
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="only report the environment status and exit")
    g.add_argument("--manual", action="store_true", help="print manual setup commands and exit")
    g.add_argument("--repair", action="store_true", help="rebuild .venv and reinstall the locked dependencies")
    p.add_argument("-y", "--yes", action="store_true", help="install/repair without asking (non-interactive)")
    p.add_argument("--no-launch", action="store_true", help="prepare the environment but do not start the UI")
    return p


def run(project_root: Path, argv: list[str]) -> int | None:
    """Bootstrap entry point.

    Returns an exit code, or ``None`` when the caller (already running inside
    the verified venv) should start the application in-process.
    """
    args, app_args = build_parser().parse_known_args(argv)
    con = Console()
    paths = ProjectPaths(project_root)
    info = detect_platform()
    in_venv = is_running_in_venv(paths)

    if tuple(info.python_version[:2]) < MIN_PYTHON:
        con.print(f"Python {info.python_version_str} is not supported.")
        for line in python_install_guidance(info):
            con.print("  " + line)
        return EXIT_PYTHON_UNSUPPORTED

    report = build_report(paths, info)

    if args.manual:
        print_report(con, report, verbose=True)
        print_manual(con, paths, info)
        return EXIT_OK

    if args.check:
        print_report(con, report, verbose=True)
        if report.ready:
            ok, out = dm.pip_check(dm.venv_python(paths.venv_dir))
            con.print(("[ OK ] pip check passed" if ok else f"[FAIL] pip check: {out}"))
            return EXIT_OK if ok else EXIT_NOT_READY
        return EXIT_NOT_READY

    if args.repair and in_venv:
        con.print("Cannot rebuild .venv while running from it. Use run.sh / run.bat --repair "
                  "or a system Python: python3 main.py --repair")
        return EXIT_SETUP_FAILED

    needs_setup = args.repair or not report.ready
    print_report(con, report, verbose=needs_setup)

    if needs_setup:
        if not report.can_auto_repair and not args.repair:
            con.print()
            con.print("Some requirements cannot be fixed automatically - see the instructions above.")
            return EXIT_SETUP_FAILED
        con.print()
        if args.yes:
            choice = "a"
        elif not sys.stdin.isatty():
            con.print("Setup is required but no terminal is attached to confirm it.")
            con.print("Re-run with --yes to install automatically, or use --manual.")
            return EXIT_SETUP_DECLINED
        else:
            con.print("The environment needs setup. Packages are installed ONLY into ./.venv.")
            choice = ask("[A]utomatic setup  [M]anual setup  [Q]uit  (default A): ", "amq", "a")
        if choice == "m":
            print_manual(con, paths, info)
            return EXIT_SETUP_DECLINED
        if choice == "q":
            return EXIT_SETUP_DECLINED

        rebuild = args.repair
        while not run_auto_setup(con, paths, report, rebuild):
            if args.yes or not sys.stdin.isatty():
                return EXIT_SETUP_FAILED
            again = ask("[R]etry  [M]anual setup  [Q]uit  (default R): ", "rmq", "r")
            if again == "m":
                print_manual(con, paths, info)
                return EXIT_SETUP_FAILED
            if again == "q":
                return EXIT_SETUP_FAILED
            report = build_report(paths, info)
            rebuild = False

    if args.no_launch:
        return EXIT_OK
    if in_venv:
        return None
    return launch_app(paths, app_args)
