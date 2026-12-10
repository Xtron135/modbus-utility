"""HEX command builder page (F7): build a packet from a template, preview it, optionally send it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Checkbox, DataTable, Footer, Header, Input, Label, RichLog, Select, Static

from ..core.checksum import CHECKSUMS, check_crc16_modbus
from ..core.command_builder import (
    NUMBER_FORMATS,
    PASSWORD_ENCODINGS,
    BuildContext,
    BuiltCommand,
    PasswordSpec,
    TemplateError,
    build,
    match_pattern,
    parse_hex,
    parse_pattern,
)
from .widgets import ConfirmScreen, ConnectionStatus, TrafficMonitor

if TYPE_CHECKING:
    from .app import ModbusUtilityApp

NARROW = 120

BUILDER_HELP = (
    "HEX: 01 06 or 0106 · text: \"ABC\\r\\n\" · [CURRENT_ID] [NEW_ID] [FUNCTION] [REGISTER] [VALUE] [DATA] "
    "[PASSWORD] [param] · formats [NEW_ID:u16] (" + " ".join(NUMBER_FORMATS) + ") · checksums [CRC16] "
    "[CRC16_BE] [CHECKSUM] [CHECKSUM:sum8] · [CHECKSUM_START] marks where the checksum starts"
)


class HexBuilderScreen(Screen[None]):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("ctrl+b", "build", "Build", priority=True),
        Binding("ctrl+r", "send", "Send", priority=True),
        Binding("ctrl+l", "clear", "Clear log", priority=True),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.built: BuiltCommand | None = None
        self.sending = False

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        yield Header()
        yield ConnectionStatus(id="status")
        with Horizontal(id="hb-body"):
            with VerticalScroll(id="hb-form"):
                yield Static("[b]Template[/b]", classes="section-title")
                yield Input("[CURRENT_ID] [FUNCTION] [REGISTER] [NEW_ID:u16] [CRC16]", id="template")
                yield Static(escape(BUILDER_HELP), classes="dim hint")
                yield Static("[b]Values[/b]", classes="section-title")
                yield self._row("Current / new ID", Input("1", id="current_id", type="integer"),
                                Input("2", id="new_id", type="integer"))
                yield self._row("Function / register", Input("6", id="function", placeholder="decimal or 0x.."),
                                Input("0", id="register", placeholder="decimal or 0x.."))
                yield self._row("Value", Input("0", id="value", placeholder="decimal or 0x.."))
                yield self._row("Data (HEX)", Input("", id="data", placeholder="for [DATA]"))
                yield self._row("Parameters", Input("", id="params", placeholder="name=value, ..."))
                yield self._row("Default checksum", Select([(k, k) for k in CHECKSUMS], value="crc16_modbus",
                                                           allow_blank=False, id="checksum"))
                yield Static("[b]Password[/b] (for [PASSWORD])", classes="section-title")
                yield self._row("Password", Input("", password=True, id="password"))
                yield self._row("Encoding / length",
                                Select([(k, k) for k in PASSWORD_ENCODINGS], value="ascii", allow_blank=False,
                                       id="pw_encoding"),
                                Input("0", id="pw_length", type="integer"))
                yield self._row("Byte order", Select([("big", "big"), ("little", "little")], value="big",
                                                     allow_blank=False, id="pw_order"))
                yield Checkbox("Show password bytes", False, id="reveal")
                yield Static("[b]Send[/b] (over the current connection, any mode)", classes="section-title")
                yield self._row("Expect reply", Select([("any reply", "any"), ("no reply", "none"),
                                                        ("HEX pattern", "pattern")], value="any",
                                                       allow_blank=False, id="expect"))
                yield self._row("Pattern", Input("", id="pattern", placeholder="e.g. 01 06 ... or ?? 41 00 ..."))
                yield self._row("Timeout (ms)", Input("1000", id="timeout", type="integer"))
                yield Checkbox("Reply must have a valid Modbus CRC", False, id="check_crc")
                with Horizontal(classes="button-row"):
                    yield Button("Build (Ctrl+B)", id="build", variant="primary")
                    yield Button("Send (Ctrl+R)", id="send", variant="warning")
                    yield Button("Back (Esc)", id="back")
            with Vertical(id="hb-right"):
                yield Static("", id="hb-packet")
                yield DataTable(id="hb-segments", cursor_type="none", zebra_stripes=True)
                yield RichLog(id="hb-log", wrap=True, markup=False, highlight=False, max_lines=500)
        yield TrafficMonitor(id="traffic")
        yield Footer()

    @staticmethod
    def _row(label: str, *widgets) -> Horizontal:
        return Horizontal(Label(label), *widgets, classes="pe-row")

    def on_mount(self) -> None:
        self.sub_title = "HEX command builder"
        self.query_one("#hb-segments", DataTable).add_columns("Field", "Bytes", "HEX")
        self.query_one("#hb-log", RichLog).border_title = "Sent / received"
        self.mu_app.refresh_status()
        self.action_build()
        self.query_one("#template", Input).focus()

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < NARROW, "narrow")

    # ------------------------------------------------------------------ build
    def _int(self, widget_id: str, label: str, errors: list[str]) -> int | None:
        text = self.query_one(f"#{widget_id}", Input).value.strip()
        if not text:
            return None
        try:
            return int(text, 0)
        except ValueError:
            errors.append(f"{label}: '{text}' is not a number (decimal or 0x..)")
            return None

    def context(self) -> BuildContext:
        q = self.query_one
        errors: list[str] = []
        params: dict[str, int] = {}
        for part in [x.strip() for x in q("#params", Input).value.split(",") if x.strip()]:
            key, sep, value = part.partition("=")
            try:
                if not sep:
                    raise ValueError
                params[key.strip()] = int(value.strip(), 0)
            except ValueError:
                errors.append(f"parameter '{part}': use name=number")
        data = None
        if q("#data", Input).value.strip():
            try:
                data = parse_hex(q("#data", Input).value)
            except TemplateError as exc:
                errors.append(f"Data: {exc}")
        password = None
        pw_text = q("#password", Input).value
        template = q("#template", Input).value
        if "PASSWORD" in template.upper():
            length = self._int("pw_length", "Password length", errors) or 0
            spec = PasswordSpec(encoding=str(q("#pw_encoding", Select).value), length=length,
                                byte_order=str(q("#pw_order", Select).value))
            try:
                password = spec.encode(pw_text)
            except TemplateError as exc:
                errors.append(f"Password: {exc}")
        ctx = BuildContext(current_id=self._int("current_id", "Current ID", errors),
                           new_id=self._int("new_id", "New ID", errors),
                           function=self._int("function", "Function", errors),
                           register=self._int("register", "Register", errors),
                           value=self._int("value", "Value", errors),
                           data=data, password=password, params=params,
                           default_checksum=str(q("#checksum", Select).value))
        if errors:
            raise TemplateError("; ".join(errors))
        return ctx

    def action_build(self) -> BuiltCommand | None:
        packet = self.query_one("#hb-packet", Static)
        table = self.query_one("#hb-segments", DataTable)
        table.clear()
        self.built = None
        try:
            built = build(self.query_one("#template", Input).value, self.context())
        except TemplateError as exc:
            packet.update(Text(f"✖ {exc}", style="bold red"))
            return None
        self.built = built
        reveal = self.query_one("#reveal", Checkbox).value
        text = Text()
        text.append(f"Packet ({len(built.data)} bytes)\n", style="bold")
        text.append(built.hex(mask=not reveal), style="bold cyan")
        if not reveal and built.sensitive:
            text.append("\n** = password bytes (hidden)", style="dim")
        if check_crc16_modbus(built.data):
            text.append("\nEnds with a valid Modbus CRC16.", style="green")
        printable = "".join(chr(b) if 32 <= b < 127 else "." for b in built.data)
        if not built.sensitive or reveal:
            text.append(f"\nASCII: {printable}", style="dim")
        packet.update(text)
        for label, hexed in built.describe(mask=not reveal):
            table.add_row(label, str(len(hexed.split())), hexed)
        return built

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id not in ("pattern", "timeout"):
            self.action_build()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id not in ("expect",):
            self.action_build()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "reveal":
            self.action_build()

    # ------------------------------------------------------------------ send
    def _log(self, text: str, style: str = "") -> None:
        self.query_one("#hb-log", RichLog).write(Text(text, style=style))

    def action_send(self) -> None:
        if self.sending:
            return
        built = self.action_build()
        if built is None:
            self.notify("Fix the template first.", severity="error")
            return
        client = self.mu_app.connection.packet_client()
        if client is None:
            self.notify("Not connected - connect first (F2, then F8).", severity="error")
            return
        expect = str(self.query_one("#expect", Select).value)
        pattern = self.query_one("#pattern", Input).value.strip()
        if expect == "pattern":
            try:
                parse_pattern(pattern)
            except TemplateError as exc:
                self.notify(f"Pattern: {exc}", severity="error")
                return
        try:
            timeout = int(self.query_one("#timeout", Input).value.strip()) / 1000.0
            if not 0.01 <= timeout <= 60:
                raise ValueError
        except ValueError:
            self.notify("Timeout must be 10-60000 ms.", severity="error")
            return
        self.sending = True
        self.run_worker(self._send(client, built, expect, pattern, timeout), group="builder", exclusive=True)

    async def _send(self, client, built: BuiltCommand, expect: str, pattern: str, timeout: float) -> None:
        try:
            cm = self.mu_app.connection
            question = Text()
            question.append("Send this packet?\n\n", style="bold")
            question.append(built.hex(mask=True) + "\n\n", style="cyan")
            question.append(f"via {cm.mode.title if cm.mode else ''} - {cm.link.description if cm.link else ''}\n")
            question.append("A packet can change device configuration. Check the bytes first.", style="yellow")
            if not await self.app.push_screen_wait(ConfirmScreen(question, yes_label="Send")):
                self._log("Cancelled - nothing was sent.", "yellow")
                return
            result = await client.exchange(built.data, timeout, masked=built.masked_ranges,
                                           expect_reply=expect != "none")
            self._log(f"TX {built.hex(mask=True)}", "bold green")
            self.mu_app.log_event(f"HEX builder sent {len(built.data)} bytes: {built.hex(mask=True)}", "warn")
            if result.status == "link-error":
                self._log(f"Link error: {result.message}", "bold red")
                return
            if expect == "none":
                self._log("Sent (no reply expected).", "green")
                return
            if not result.response:
                self._log(f"No reply: {result.message}", "bold red")
                return
            self._log(f"RX {result.response_hex(mask=True)}  ({result.elapsed_ms:.0f} ms)", "bold cyan")
            checks = []
            if self.query_one("#check_crc", Checkbox).value:
                checks.append(("CRC valid", check_crc16_modbus(result.response)))
            if expect == "pattern":
                checks.append((f"matches {pattern}", match_pattern(pattern, result.response)))
            for label, ok in checks:
                self._log(("✔ " if ok else "✖ ") + label, "green" if ok else "bold red")
        except Exception as exc:  # noqa: BLE001
            self._log(f"Send failed: {exc}", "bold red")
        finally:
            self.sending = False

    def action_clear(self) -> None:
        self.query_one("#hb-log", RichLog).clear()

    def action_back(self) -> None:
        self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"build": self.action_build, "send": self.action_send, "back": self.action_back}.get(
            event.button.id or "")
        if handler:
            handler()
