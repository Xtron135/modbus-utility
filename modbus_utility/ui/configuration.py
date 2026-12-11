"""Connection configuration pages (serial and TCP)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Collapsible, Footer, Header, Input, Label, Select, Static

from ..config.settings import (
    BAUD_RATES,
    DATA_BITS,
    PARITIES,
    RS485_DIRECTION,
    STOP_BITS,
    SerialSettings,
    TcpSettings,
    default_settings_for,
)
from ..core.modbus_client import TransactionResult
from ..core.modbus_protocol import READ_FUNCTIONS
from ..core.modes import CommunicationMode
from ..core.serial_ports import SerialPortInfo, list_serial_ports
from .widgets import ConnectionStatus, TrafficMonitor

if TYPE_CHECKING:
    from .app import ModbusUtilityApp

#: Serial modes that may need RS485 direction control.
RS485_MODES = (CommunicationMode.MODBUS_RTU, CommunicationMode.RAW_RS485)


def _fmt_stop(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _parse_float(text: str, name: str, errors: list[str]) -> float:
    try:
        return float(text.strip())
    except ValueError:
        errors.append(f"{name}: '{text}' is not a number")
        return -1.0


def _parse_int(text: str, name: str, errors: list[str]) -> int:
    try:
        return int(text.strip(), 10)
    except ValueError:
        errors.append(f"{name}: '{text}' is not a whole number")
        return -1


class FormRow(Horizontal):
    DEFAULT_CSS = """
    FormRow { height: auto; margin: 0; }
    FormRow > Label { width: 22; padding: 1 1 0 0; text-align: right; }
    FormRow > Input, FormRow > Select { width: 1fr; max-width: 60; }
    """

    def __init__(self, label: str, *children, **kwargs) -> None:
        super().__init__(Label(label), *children, **kwargs)


class ConfigurationScreen(Screen[None]):
    """Configuration page for one communication mode."""

    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("ctrl+s", "save", "Save"),
        Binding("f8", "connect", "Connect", show=False),
        Binding("ctrl+p", "profiles", "Profiles"),
        Binding("ctrl+t", "test_read", "Test read", show=False),
        Binding("f5", "refresh", "Refresh ports", show=False),
    ]

    def __init__(self, mode: CommunicationMode) -> None:
        super().__init__()
        self.mode = mode
        self.ports: list[SerialPortInfo] = []

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        settings = self.mu_app.settings.for_mode(self.mode)
        yield Header()
        yield ConnectionStatus(id="status")
        with VerticalScroll(id="config-form"):
            yield Static(f"[b]{self.mode.title}[/b] - connection configuration", classes="page-title")
            if isinstance(settings, SerialSettings):
                yield from self._compose_serial(settings)
            else:
                assert isinstance(settings, TcpSettings)
                yield from self._compose_tcp(settings)
            yield Static("", id="form-message")
            with Horizontal(id="form-buttons"):
                yield Button("Connect (F8)", id="connect", variant="success")
                yield Button("Disconnect (F10)", id="disconnect", variant="error")
                yield Button("Save (Ctrl+S)", id="save", variant="primary")
                yield Button("Profiles (Ctrl+P)", id="profiles")
                yield Button("Defaults", id="defaults")
                yield Button("Back (Esc)", id="back")
            with Horizontal(id="tool-buttons"):
                if self.mode.is_modbus:
                    yield Button("▶ Scan devices (F3)", id="go-scan", variant="success")
                    yield Button("▶ Change Unit ID (F9)", id="go-unit-id", variant="warning")
                else:
                    yield Button("▶ Raw terminal (F4)", id="go-raw", variant="success")
            if self.mode.is_modbus:
                with Collapsible(title="Quick test read (optional, Ctrl+T) - read one Unit ID",
                                 collapsed=True, id="test-panel"):
                    yield from self._compose_test()
        yield TrafficMonitor(id="traffic")
        yield Footer()

    def _compose_test(self) -> ComposeResult:
        unit_hint = "1-247" if self.mode is CommunicationMode.MODBUS_RTU else "0-255"
        yield Static("Reads registers from one Unit ID to confirm a device answers (read-only). "
                     "To find devices, use the scanner (F3).", classes="dim")
        with Horizontal(id="test-row"):
            yield Label("Unit ID")
            yield Input("1", id="test-unit", type="integer", placeholder=unit_hint)
            yield Label("Function")
            yield Select([(f"{int(fc):02d} {name}", int(fc)) for fc, (name, _) in READ_FUNCTIONS.items()],
                         value=3, allow_blank=False, id="test-fc")
            yield Label("Address")
            yield Input("0", id="test-address", type="integer")
            yield Label("Count")
            yield Input("1", id="test-count", type="integer")
            yield Button("Test read (Ctrl+T)", id="test", variant="primary")
        yield Static("", id="test-result")

    def _compose_serial(self, s: SerialSettings) -> ComposeResult:
        yield FormRow(
            "Detected ports",
            Select[str]([], prompt="Scanning ...", id="port-detected"),
            Button("Rescan (F5)", id="rescan"),
        )
        yield FormRow("Serial port", Input(s.port, placeholder="COM3 or /dev/ttyUSB0", id="port"))
        yield FormRow("Baud rate", Select([(str(b), b) for b in BAUD_RATES], value=s.baudrate if s.baudrate in BAUD_RATES else 9600, allow_blank=False, id="baudrate"))
        yield FormRow("Data bits", Select([(str(b), b) for b in DATA_BITS], value=s.bytesize, allow_blank=False, id="bytesize"))
        yield FormRow("Parity", Select([(v, k) for k, v in PARITIES.items()], value=s.parity, allow_blank=False, id="parity"))
        yield FormRow("Stop bits", Select([(_fmt_stop(b), b) for b in STOP_BITS], value=s.stopbits, allow_blank=False, id="stopbits"))
        yield FormRow("Read timeout (s)", Input(str(s.read_timeout), type="number", id="read_timeout"))
        yield FormRow("Write timeout (s)", Input(str(s.write_timeout), type="number", id="write_timeout"))
        if self.mode in RS485_MODES:
            yield FormRow("RS485 direction", Select([(v, k) for k, v in RS485_DIRECTION.items()], value=s.rs485_direction, allow_blank=False, id="rs485_direction"))

    def _compose_tcp(self, s: TcpSettings) -> ComposeResult:
        yield FormRow("IP address / host", Input(s.host, placeholder="192.168.1.100", id="host"))
        yield FormRow("Port", Input(str(s.port), type="integer", id="port"))
        yield FormRow("Connect timeout (s)", Input(str(s.connect_timeout), type="number", id="connect_timeout"))
        yield FormRow("Receive timeout (s)", Input(str(s.receive_timeout), type="number", id="receive_timeout"))

    def on_mount(self) -> None:
        self.sub_title = self.mode.title
        self.mu_app.refresh_status()
        if self.mode.is_serial:
            self.action_refresh()
        first = self.query("Input, Select").first()
        first.focus()

    # ------------------------------------------------------------------ serial port detection
    def action_refresh(self) -> None:
        if not self.mode.is_serial:
            return
        select = self.query_one("#port-detected", Select)
        select.set_options([])
        select.prompt = "Scanning ..."
        self._scan_ports()

    @work(thread=True, exclusive=True, group="port-scan")
    def _scan_ports(self) -> None:
        """Port enumeration can block (USB, Windows registry) - keep it off the UI thread."""
        try:
            ports = list_serial_ports()
            error = ""
        except Exception as exc:  # noqa: BLE001 - report any OS-level failure to the user
            ports, error = [], str(exc)
        self.app.call_from_thread(self._show_ports, ports, error)

    def _show_ports(self, ports: list[SerialPortInfo], error: str) -> None:
        self.ports = ports
        select = self.query_one("#port-detected", Select)
        select.set_options([(p.label, p.device) for p in ports])
        if error:
            select.prompt = "Detection failed"
            self.mu_app.log_event(f"Serial port detection failed: {error}", "error")
        elif ports:
            select.prompt = f"{len(ports)} port(s) found - pick one"
            current = self.query_one("#port", Input).value.strip()
            if current in {p.device for p in ports}:
                select.value = current
        else:
            select.prompt = "No serial ports found"
        self.mu_app.log_event(
            f"Detected {len(ports)} serial port(s): " + (", ".join(p.device for p in ports) or "none"),
            "info" if not error else "error",
        )

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "port-detected" and event.value is not Select.BLANK:
            self.query_one("#port", Input).value = str(event.value)

    # ------------------------------------------------------------------ form <-> settings
    def read_form(self) -> tuple[SerialSettings | TcpSettings, list[str]]:
        """Build a settings object from the form and validate it."""
        errors: list[str] = []
        if self.mode.is_serial:
            sel = lambda wid: self.query_one(f"#{wid}", Select).value  # noqa: E731
            rs485 = sel("rs485_direction") if self.mode in RS485_MODES else "auto"
            settings: SerialSettings | TcpSettings = SerialSettings(
                port=self.query_one("#port", Input).value.strip(),
                baudrate=int(sel("baudrate")),
                bytesize=int(sel("bytesize")),
                parity=str(sel("parity")),
                stopbits=float(sel("stopbits")),
                read_timeout=_parse_float(self.query_one("#read_timeout", Input).value, "Read timeout", errors),
                write_timeout=_parse_float(self.query_one("#write_timeout", Input).value, "Write timeout", errors),
                rs485_direction=str(rs485),
            )
        else:
            settings = TcpSettings(
                host=self.query_one("#host", Input).value.strip(),
                port=_parse_int(self.query_one("#port", Input).value, "Port", errors),
                connect_timeout=_parse_float(self.query_one("#connect_timeout", Input).value, "Connect timeout", errors),
                receive_timeout=_parse_float(self.query_one("#receive_timeout", Input).value, "Receive timeout", errors),
            )
        if not errors:
            errors = settings.validate()
        return settings, errors

    def _message(self, text: str, level: str) -> None:
        msg = self.query_one("#form-message", Static)
        msg.set_classes(f"msg-{level}")
        msg.update(text)

    def action_save(self) -> None:
        settings, errors = self.read_form()
        if errors:
            self._message("Not saved:\n• " + "\n• ".join(errors), "error")
            self.mu_app.log_event(f"{self.mode.title}: invalid configuration ({len(errors)} error(s))", "warn")
            return
        if self.mode.is_serial and not getattr(settings, "port", ""):
            self._message("Saved. Note: no serial port selected yet.", "warn")
        else:
            self._message("Configuration saved.", "ok")
        try:
            self.mu_app.save_mode_settings(self.mode, settings)
        except (OSError, ValueError) as exc:
            self._message(f"Could not save settings: {exc}", "error")
            return
        self.mu_app.refresh_status()

    def action_defaults(self) -> None:
        """Reset the form fields (not the saved file) to defaults."""
        d = default_settings_for(self.mode)
        if isinstance(d, SerialSettings):
            self.query_one("#baudrate", Select).value = d.baudrate
            self.query_one("#bytesize", Select).value = d.bytesize
            self.query_one("#parity", Select).value = d.parity
            self.query_one("#stopbits", Select).value = d.stopbits
            self.query_one("#read_timeout", Input).value = str(d.read_timeout)
            self.query_one("#write_timeout", Input).value = str(d.write_timeout)
            if self.mode in RS485_MODES:
                self.query_one("#rs485_direction", Select).value = d.rs485_direction
        else:
            self.query_one("#host", Input).value = d.host
            self.query_one("#port", Input).value = str(d.port)
            self.query_one("#connect_timeout", Input).value = str(d.connect_timeout)
            self.query_one("#receive_timeout", Input).value = str(d.receive_timeout)
        self._message("Defaults loaded into the form - press Save to keep them.", "warn")

    def action_back(self) -> None:
        self.app.pop_screen()

    # ------------------------------------------------------------------ connect / test
    def action_connect(self) -> None:
        # Connecting can take up to the connect timeout: run it as a worker so the UI stays live.
        self.run_worker(self._connect(), group="connection", exclusive=True)

    def action_test_read(self) -> None:
        if self.mode.is_modbus:
            self.query_one("#test-panel", Collapsible).collapsed = False
            self.run_worker(self._test_read(), group="test-read", exclusive=True)

    async def _connect(self) -> None:
        settings, errors = self.read_form()
        if errors:
            self._message("Cannot connect:\n• " + "\n• ".join(errors), "error")
            return
        # Remember what we connect with (same as Save), so the next start offers it again.
        try:
            self.mu_app.save_mode_settings(self.mode, settings)
        except (OSError, ValueError) as exc:
            self._message(f"Could not save settings: {exc}", "error")
            return
        self._message(f"Connecting to {settings.summary()} ...", "warn")
        if await self.mu_app.connect_mode(self.mode, settings):
            msg = "Connected."
            if self.mode.is_serial:
                msg += " Port is open - scan (F3) to find the devices on the bus." if self.mode.is_modbus \
                    else " Port is open - open the raw terminal (F4)."
            self._message(msg, "ok")
        else:
            self._message(f"Connect failed: {self.mu_app.connection.last_error}", "error")

    async def _test_read(self) -> None:
        out = self.query_one("#test-result", Static)
        cm = self.mu_app.connection
        if not cm.connected or cm.mode is not self.mode or cm.modbus is None:
            out.set_classes("msg-warn")
            out.update(f"Not connected in {self.mode.title} mode - press F8 first.")
            return
        errors: list[str] = []
        unit = _parse_int(self.query_one("#test-unit", Input).value, "Unit ID", errors)
        address = _parse_int(self.query_one("#test-address", Input).value, "Address", errors)
        count = _parse_int(self.query_one("#test-count", Input).value, "Count", errors)
        function = int(self.query_one("#test-fc", Select).value)
        try:
            if errors:
                raise ValueError("; ".join(errors))
            result = await cm.modbus.read(unit, function, address, count)
        except ValueError as exc:
            out.set_classes("msg-error")
            out.update(f"Invalid test request: {exc}")
            return
        out.set_classes("msg-ok" if result.ok else ("msg-warn" if result.device_responded else "msg-error"))
        out.update(format_result(result))
        level = "ok" if result.ok else ("warn" if result.device_responded else "error")
        self.mu_app.log_event(
            f"Test read unit {unit} FC{function:02d} @{address} x{count}: {result.status} "
            f"({result.elapsed_ms:.0f} ms) {result.message}", level)

    def action_profiles(self) -> None:
        from .connection_profiles import ConnectionProfilesScreen

        settings, errors = self.read_form()
        self.app.push_screen(ConnectionProfilesScreen(self.mode, None if errors else settings))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {"save": self.action_save, "defaults": self.action_defaults,
                   "back": self.action_back, "rescan": self.action_refresh,
                   "connect": self.action_connect, "test": self.action_test_read,
                   "disconnect": self.app.action_disconnect, "profiles": self.action_profiles,
                   "go-scan": self.app.action_scan, "go-unit-id": self.app.action_unit_id,
                   "go-raw": self.app.action_raw}
        handler = actions.get(event.button.id or "")
        if handler:
            handler()


def format_result(result: TransactionResult) -> str:
    """Human-readable test-read result (markup-safe)."""
    lines = [
        f"Status: {result.status.upper()}  ({result.elapsed_ms:.1f} ms)  {escape(result.message)}",
        f"TX: {result.request.hex(' ').upper()}",
        f"RX: {result.response.hex(' ').upper() or '(nothing)'}",
    ]
    if result.discarded:
        lines.append(f"Discarded before request: {result.discarded.hex(' ').upper()}")
    if result.ok:
        if result.function in (1, 2):
            lines.append("Bits: " + " ".join(str(v) for v in result.values))
        else:
            lines.append("Registers (dec): " + ", ".join(str(v) for v in result.values))
            lines.append("Registers (hex): " + ", ".join(f"{v:04X}" for v in result.values))
    elif result.status == "timeout":
        lines.append("No reply: check unit ID, wiring (A/B), baud/parity and termination.")
    return "\n".join(lines)
