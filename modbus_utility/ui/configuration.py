"""Connection configuration pages (serial and TCP)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label, Select, Static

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
from ..core.modes import CommunicationMode
from ..core.serial_ports import SerialPortInfo, list_serial_ports
from .widgets import ConnectionStatus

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
                yield Button("Save  (Ctrl+S)", id="save", variant="primary")
                yield Button("Defaults", id="defaults")
                yield Button("Back  (Esc)", id="back")
            yield Static(
                "Connect / Disconnect is added in Stage 2 (connection management). "
                "Settings saved here are used by it.",
                classes="dim",
            )
        yield Footer()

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
        settings = self.mu_app.settings.for_mode(self.mode)
        self.query_one("#status", ConnectionStatus).show(self.mode.title, settings.summary())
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
        self.query_one("#status", ConnectionStatus).show(self.mode.title, settings.summary())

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

    def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {"save": self.action_save, "defaults": self.action_defaults,
                   "back": self.action_back, "rescan": self.action_refresh}
        handler = actions.get(event.button.id or "")
        if handler:
            handler()
