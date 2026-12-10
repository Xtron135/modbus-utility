"""Textual application object, global key bindings and app-wide state."""

from __future__ import annotations

import argparse
import logging
import logging.handlers
from datetime import datetime
from pathlib import Path

from textual.app import App
from textual.binding import Binding

from .. import APP_NAME, __version__
from ..config.paths import DataPaths
from ..config.settings import AppSettings, ConnectionSettings, SettingsStore
from ..core.modes import CommunicationMode
from .configuration import ConfigurationScreen
from .main_menu import MainMenuScreen
from .widgets import Event, EventLog, HelpScreen, PlannedFeatureScreen

log = logging.getLogger("modbus_utility")


def setup_logging(logs_dir: Path) -> Path:
    """Rotating file log (passwords must never be passed to the logger)."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "modbus_utility.log"
    close_logging()
    handler = logging.handlers.RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    root = logging.getLogger("modbus_utility")
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    return log_file


def close_logging() -> None:
    """Detach and close the application's file handler(s)."""
    root = logging.getLogger("modbus_utility")
    for handler in list(root.handlers):
        if isinstance(handler, logging.handlers.RotatingFileHandler):
            root.removeHandler(handler)
            handler.close()


class ModbusUtilityApp(App[int]):
    """MODBUS UTILITY terminal application."""

    TITLE = "MODBUS UTILITY"
    SUB_TITLE = f"v{__version__}"
    CSS_PATH = "app.tcss"
    ENABLE_COMMAND_PALETTE = False

    BINDINGS = [
        Binding("f1", "help", "Help"),
        Binding("f2", "configure", "Config"),
        Binding("f3", "planned('scan', 'Modbus Device Scanner')", "Scan"),
        Binding("f4", "planned('raw', 'Raw Communication')", "Raw"),
        Binding("f5", "refresh", "Refresh"),
        Binding("f6", "planned('profiles', 'Device Profiles')", "Profiles"),
        Binding("f7", "planned('builder', 'HEX Command Builder')", "Builder"),
        Binding("f10", "disconnect", "Disconnect"),
        Binding("q", "quit", "Quit"),
        Binding("ctrl+q", "quit", "Quit", show=False, priority=True),
    ]

    def __init__(self, data_paths: DataPaths | None = None) -> None:
        super().__init__()
        self.data_paths = (data_paths or DataPaths.default()).ensure()
        self.log_file = setup_logging(self.data_paths.logs_dir)
        self.store = SettingsStore(self.data_paths.settings_file)
        self.settings, self._load_warnings = self.store.load()
        self.active_mode: CommunicationMode | None = (
            CommunicationMode.from_key(self.settings.last_mode) if self.settings.last_mode else None
        )
        self.events: list[Event] = []
        self.connected = False  # connection handling arrives in Stage 2

    # ------------------------------------------------------------------ lifecycle
    def on_mount(self) -> None:
        self.push_screen(MainMenuScreen())
        log.info("%s %s started; data dir %s", APP_NAME, __version__, self.data_paths.root)
        self.log_event(f"{APP_NAME} v{__version__} ready. Data folder: {self.data_paths.root}", "ok")
        for warning in self._load_warnings:
            self.log_event(f"Settings: {warning}", "warn")

    def on_unmount(self) -> None:
        close_logging()

    # ------------------------------------------------------------------ shared helpers
    def log_event(self, message: str, level: str = "info") -> None:
        """Write to the on-screen event log and the log file."""
        getattr(log, {"ok": "info", "warn": "warning"}.get(level, level), log.info)(message)
        self.events.append(Event(datetime.now(), level, message))
        for screen in self.screen_stack:
            for widget in screen.query(EventLog):
                widget.sync()

    def save_mode_settings(self, mode: CommunicationMode, settings: ConnectionSettings) -> None:
        self.settings.modes[mode.key] = settings
        self.settings.last_mode = mode.key
        self.store.save(self.settings)
        self.active_mode = mode
        self.log_event(f"{mode.title}: configuration saved ({settings.summary()})", "ok")

    def open_configuration(self, mode: CommunicationMode) -> None:
        if isinstance(self.screen, ConfigurationScreen):
            self.pop_screen()
        self.log_event(f"Opened configuration: {mode.title}")
        self.push_screen(ConfigurationScreen(mode))

    def _menu(self) -> MainMenuScreen | None:
        for screen in self.screen_stack:
            if isinstance(screen, MainMenuScreen):
                return screen
        return None

    # ------------------------------------------------------------------ actions
    def action_help(self) -> None:
        if not isinstance(self.screen, HelpScreen):
            self.push_screen(HelpScreen())

    def action_configure(self) -> None:
        if isinstance(self.screen, ConfigurationScreen):
            return
        menu = self._menu()
        if isinstance(self.screen, MainMenuScreen) and menu is not None:
            mode = menu.highlighted_mode()
        else:
            mode = self.active_mode or CommunicationMode.MODBUS_RTU
        self.open_configuration(mode)

    def action_planned(self, feature: str, title: str) -> None:
        if isinstance(self.screen, PlannedFeatureScreen):
            self.pop_screen()
        self.push_screen(PlannedFeatureScreen(feature, title))

    def action_refresh(self) -> None:
        screen = self.screen
        if isinstance(screen, ConfigurationScreen):
            screen.action_refresh()
        elif isinstance(screen, MainMenuScreen):
            screen.refresh_view()
            self.log_event("View refreshed")

    def action_disconnect(self) -> None:
        if not self.connected:
            self.notify("Not connected.", severity="information")
            self.log_event("Disconnect requested - no active connection")

    def action_quit(self) -> None:  # type: ignore[override]
        log.info("%s exiting", APP_NAME)
        self.exit(0)


def run_app(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="main.py", add_help=False)
    parser.add_argument("--data-dir", type=Path, help="use this folder for settings/profiles/logs")
    args, unknown = parser.parse_known_args(argv or [])
    if unknown:
        print(f"Unknown arguments: {' '.join(unknown)}  (see: main.py --help)")
        return 2
    paths = DataPaths(args.data_dir.expanduser()) if args.data_dir else None
    result = ModbusUtilityApp(paths).run()
    return result or 0
