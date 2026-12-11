"""Textual application object, global key bindings and app-wide state."""

from __future__ import annotations

import argparse
from collections import deque
import logging
import logging.handlers
from datetime import datetime
from pathlib import Path

from textual.app import App
from textual.binding import Binding

from .. import APP_NAME, __version__
from ..config.paths import DataPaths
from ..config.connection_profiles import ConnectionProfileStore
from ..config.device_profiles import DeviceProfileStore, examples_dir
from ..config.settings import ConnectionSettings, SettingsStore
from ..core.device_scanner import ScanResult, ScanSummary
from ..core.connection_manager import ConnectionManager, ConnectionState, StateChange
from ..core.modes import CommunicationMode
from ..core.transport import LinkError, TrafficRecord
from .configuration import ConfigurationScreen
from .main_menu import MainMenuScreen
from .widgets import ConnectionStatus, Event, EventLog, HelpScreen, OptionsScreen, TrafficMonitor, function_key_entries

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
        # F-keys work everywhere but are listed in the Options popup, not the footer
        Binding("f1", "help", "Help", show=False),
        Binding("f2", "configure", "Config", show=False),
        Binding("f3", "scan", "Scan", show=False),
        Binding("f4", "raw", "Raw terminal", show=False),
        Binding("f5", "refresh", "Refresh", show=False),
        Binding("f6", "profiles", "Device profiles", show=False),
        Binding("f7", "builder", "HEX builder", show=False),
        Binding("f9", "unit_id", "Change Unit ID", show=False),
        Binding("f10", "disconnect", "Disconnect", show=False),
        Binding("o", "options", "Options"),
        Binding("f12", "options", "Options", show=False, priority=True),
        Binding("q", "quit", "Quit"),
        Binding("ctrl+q", "quit", "Quit", show=False, priority=True),
    ]

    def __init__(self, data_paths: DataPaths | None = None, simulate: bool = False) -> None:
        super().__init__()
        self.simulate = simulate
        if simulate:
            self.sub_title = f"v{__version__}  ·  SIMULATION MODE"
        self.data_paths = (data_paths or DataPaths.default()).ensure()
        self.log_file = setup_logging(self.data_paths.logs_dir)
        self.store = SettingsStore(self.data_paths.settings_file)
        self.settings, self._load_warnings = self.store.load()
        self.active_mode: CommunicationMode | None = (
            CommunicationMode.from_key(self.settings.last_mode) if self.settings.last_mode else None
        )
        self.events: list[Event] = []
        self.connection = ConnectionManager(simulate=simulate)
        self.connection.add_state_listener(self._on_connection_state)
        self.connection.add_traffic_listener(self._on_traffic)
        self.profiles = ConnectionProfileStore(self.data_paths.connections_dir)
        self.device_profiles = DeviceProfileStore(self.data_paths.profiles_dir, examples_dir())
        self.traffic: deque[TrafficRecord] = deque(maxlen=2000)
        self._pending_traffic: list[TrafficRecord] = []
        self.scan_results: list[ScanResult] = []
        self.scan_summary: ScanSummary | None = None

    # ------------------------------------------------------------------ lifecycle
    def on_mount(self) -> None:
        self.set_interval(0.15, self._flush_traffic)
        self.push_screen(MainMenuScreen())
        log.info("%s %s started; data dir %s", APP_NAME, __version__, self.data_paths.root)
        self.log_event(f"{APP_NAME} v{__version__} ready. Data folder: {self.data_paths.root}", "ok")
        if self.simulate:
            self.log_event("SIMULATION MODE: all modes connect to virtual devices (Modbus units 1, 5, 17; "
                           "raw modes echo). No real port or socket is opened.", "warn")
        for warning in self._load_warnings:
            self.log_event(f"Settings: {warning}", "warn")

    async def on_unmount(self) -> None:
        # However the app ends (Q, Ctrl+C, test harness), never leave a port/socket open.
        if self.connection.link is not None:
            try:
                await self.connection.disconnect("application exit")
            except Exception:  # noqa: BLE001 - shutting down anyway
                log.exception("disconnect on exit failed")
        close_logging()

    # ------------------------------------------------------------------ shared helpers
    def log_event(self, message: str, level: str = "info") -> None:
        """Write to the on-screen event log and the log file."""
        getattr(log, {"ok": "info", "warn": "warning"}.get(level, level), log.info)(message)
        self.events.append(Event(datetime.now(), level, message))
        for screen in self.screen_stack:
            for widget in screen.query(EventLog):
                widget.sync()

    # ------------------------------------------------------------------ connection
    @property
    def connected(self) -> bool:
        return self.connection.connected

    def _on_connection_state(self, change: StateChange) -> None:
        level = {"connected": "ok", "lost": "error"}.get(change.state.value, "info")
        if change.state.value in ("connected", "lost", "disconnected"):
            self.log_event(f"Connection {change.state.value}: {change.message}", level)
        if change.state is ConnectionState.LOST:
            self.notify(f"Connection lost: {change.message}", severity="error", timeout=8)
        self.refresh_status()
        for screen in self.screen_stack:
            hook = getattr(screen, "connection_changed", None)
            if hook is not None:
                hook()

    def _on_traffic(self, record: TrafficRecord) -> None:
        self.traffic.append(record)
        self._pending_traffic.append(record)

    def _flush_traffic(self) -> None:
        """Batch traffic records into the monitors (keeps the UI fluid at high data rates)."""
        if not self._pending_traffic:
            if self.connection.connected:
                self.refresh_status()
            return
        everything, self._pending_traffic = self._pending_traffic, []
        pending = everything[-500:]
        for screen in self.screen_stack:
            for monitor in screen.query(TrafficMonitor):
                for record in pending:
                    monitor.add_record(record)
            batch = getattr(screen, "traffic_batch", None)
            if batch is not None:
                batch(everything)  # the raw terminal needs every chunk (counters, packets)
        self.refresh_status()

    def refresh_status(self) -> None:
        cm = self.connection
        if cm.mode is not None and cm.state is not ConnectionState.DISCONNECTED:
            title = cm.mode.title
            detail = cm.describe() if cm.link else cm.last_error
        else:
            mode = self.active_mode
            title = mode.title if mode else None
            detail = None
            if mode and mode.key in self.settings.modes:
                detail = self.settings.modes[mode.key].summary()
            if cm.last_error and cm.state is ConnectionState.DISCONNECTED and cm.mode is not None:
                detail = f"{detail or ''}  last error: {cm.last_error}".strip()
        for screen in self.screen_stack:
            for widget in screen.query(ConnectionStatus):
                widget.show(cm.state.value, title, detail)

    async def connect_mode(self, mode: CommunicationMode, settings: ConnectionSettings) -> bool:
        """Connect with the given settings, disconnecting a previous connection first."""
        cm = self.connection
        if cm.busy:
            self.notify("Please wait - a connection operation is in progress.", severity="warning")
            return False
        if cm.connected or cm.state is ConnectionState.LOST:
            await cm.disconnect(f"switching to {mode.title}")
        self.active_mode = mode
        try:
            notes = await cm.connect(mode, settings)
        except LinkError as exc:
            self.log_event(f"{mode.title}: connect failed - {exc}", "error")
            self.notify(str(exc), title="Connect failed", severity="error", timeout=8)
            return False
        for note in notes:
            self.log_event(f"{mode.title}: {note}")
        self.notify(f"Connected: {settings.summary()}", severity="information")
        return True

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
    def action_options(self) -> None:
        """Popup with every F-key shortcut of the current page (F1-F12, ascending)."""
        if isinstance(self.screen, OptionsScreen):
            self.screen.dismiss(None)
            return
        page = self.screen
        entries = function_key_entries(self, page)

        def run(choice: "tuple[str, object] | None") -> None:
            if choice is not None:
                action, target = choice
                self.call_later(target.run_action, action)  # type: ignore[attr-defined]

        self.push_screen(OptionsScreen(entries), run)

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

    def action_scan(self) -> None:
        from .scanner import ScannerScreen

        if isinstance(self.screen, ScannerScreen):
            return
        self._leave_to_menu_level()
        self.push_screen(ScannerScreen())

    def _leave_to_menu_level(self) -> None:
        """Pop feature pages so a new one opens above the menu/configuration page."""
        while len(self.screen_stack) > 2 and not isinstance(self.screen, (MainMenuScreen, ConfigurationScreen)):
            self.pop_screen()

    def action_unit_id(self, unit: int | None = None) -> None:
        from .unit_id import UnitIdScreen

        if isinstance(self.screen, UnitIdScreen):
            return
        self._leave_to_menu_level()
        self.push_screen(UnitIdScreen(unit))

    def action_profiles(self) -> None:
        from .profile_manager import ProfileManagerScreen

        if isinstance(self.screen, ProfileManagerScreen):
            return
        self._leave_to_menu_level()
        self.push_screen(ProfileManagerScreen())

    def action_builder(self) -> None:
        from .command_builder import HexBuilderScreen

        if isinstance(self.screen, HexBuilderScreen):
            return
        self._leave_to_menu_level()
        self.push_screen(HexBuilderScreen())

    def action_raw(self) -> None:
        from .raw_terminal import RawTerminalScreen

        if isinstance(self.screen, RawTerminalScreen):
            return
        self._leave_to_menu_level()
        self.push_screen(RawTerminalScreen())

    def action_refresh(self) -> None:
        screen = self.screen
        if isinstance(screen, ConfigurationScreen):
            screen.action_refresh()
        elif isinstance(screen, MainMenuScreen):
            screen.refresh_view()
            self.log_event("View refreshed")

    def action_disconnect(self) -> None:
        self.run_worker(self._disconnect(), group="connection", exclusive=False)

    async def _disconnect(self) -> None:
        if not await self.connection.disconnect():
            self.notify("Not connected.", severity="information")
            return
        self.notify("Disconnected.")

    async def action_quit(self) -> None:  # type: ignore[override]
        if self.connection.link is not None:
            await self.connection.disconnect("application exit")
        log.info("%s exiting", APP_NAME)
        self.exit(0)


def run_app(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="main.py", add_help=False)
    parser.add_argument("--data-dir", type=Path, help="use this folder for settings/profiles/logs")
    parser.add_argument("--simulate", action="store_true", help="virtual devices instead of real ports")
    args, unknown = parser.parse_known_args(argv or [])
    if unknown:
        print(f"Unknown arguments: {' '.join(unknown)}  (see: main.py --help)")
        return 2
    paths = DataPaths(args.data_dir.expanduser()) if args.data_dir else None
    result = ModbusUtilityApp(paths, simulate=args.simulate).run()
    return result or 0
