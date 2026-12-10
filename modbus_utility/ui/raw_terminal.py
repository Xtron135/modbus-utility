"""Raw communication terminal (F4): free-form TX in HEX/ASCII/UTF-8/decimal/binary, decoded RX views."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Footer, Header, Input, Label, RichLog, Select, Static

from ..core.checksum import CHECKSUMS, compute_checksum
from ..core.command_builder import masked_hex
from ..core.data_decoder import (
    RX_VIEWS,
    TX_FORMATS,
    EncodeError,
    ascii_to_hex,
    decode,
    encode_tx,
    hex_to_ascii,
)
from ..core.raw_session import Packet, RawSession
from ..core.transport import LinkError, TrafficRecord
from .widgets import ConnectionStatus

if TYPE_CHECKING:
    from .app import ModbusUtilityApp

NARROW = 120


class RawTerminalScreen(Screen[None]):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("ctrl+l", "clear", "Clear", priority=True),
        Binding("ctrl+t", "focus_tx", "TX field", priority=True),
        Binding("up", "history(-1)", "Previous", show=False),
        Binding("down", "history(1)", "Next", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.session = RawSession()
        self._rendered_seq = 0
        self._history_pos: int | None = None

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        yield Header()
        yield ConnectionStatus(id="status")
        with Horizontal(id="rt-options"):
            yield Label("View")
            yield Select([(k, k) for k in RX_VIEWS], value="hex", allow_blank=False, id="view")
            yield Label("Byte order")
            yield Select([("AB big", "big"), ("BA little", "little")], value="big", allow_blank=False,
                         id="byte_order")
            yield Label("Word order")
            yield Select([("normal", "normal"), ("swapped", "swapped")], value="normal", allow_blank=False,
                         id="word_order")
            yield Checkbox("+HEX", True, id="with_hex")
        with Horizontal(id="rt-options2"):
            yield Label("RX packet gap (ms)")
            yield Input("50", id="rx_gap", type="integer")
            yield Label("Buffer (packets)")
            yield Input("2000", id="buffer", type="integer")
            yield Button("Clear (Ctrl+L)", id="clear")
            yield Static("", id="rt-counters")
        yield RichLog(id="rt-view", wrap=True, markup=False, highlight=False, max_lines=100_000)
        with Vertical(id="rt-send"):
            with Horizontal(classes="rt-row"):
                yield Select([(f"{k} - {v}", k) for k, v in TX_FORMATS.items()], value="hex", allow_blank=False,
                             id="tx_format")
                yield Select([("no line end", "none"), ("+CR", "cr"), ("+LF", "lf"), ("+CR LF", "crlf")],
                             value="none", allow_blank=False, id="line_end")
                yield Select([("no checksum", "none")] + [(f"+{k}", k) for k in CHECKSUMS], value="none",
                             allow_blank=False, id="tx_checksum")
            with Horizontal(classes="rt-row"):
                yield Input("", id="tx", placeholder="data to send - Enter sends, Up/Down = history")
                yield Button("Send", id="send", variant="success")
            yield Static("", id="tx-preview")
            with Horizontal(classes="rt-row"):
                yield Label("HEX ⇄ ASCII")
                yield Input("", id="conv", placeholder="type HEX (48 69) or text (Hi) to convert")
                yield Static("", id="conv-result")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = "Raw communication terminal"
        self.query_one("#rt-view", RichLog).border_title = "TX / RX (original bytes kept; switch views freely)"
        self.mu_app.refresh_status()
        self.set_interval(0.1, self._render_pending)
        # show what was already on the link before this page opened
        for record in list(self.mu_app.traffic)[-500:]:
            self.session.add(record)
        self._update_counters()
        self._explain_target()
        self.query_one("#tx", Input).focus()

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < NARROW, "narrow")

    def _explain_target(self) -> None:
        cm = self.mu_app.connection
        if not cm.connected:
            self._preview("Not connected - pick a RAW mode on the main menu, then F2 / F8.", "warn")
        elif cm.mode is not None and cm.mode.is_modbus:
            self._preview(f"Connected in {cm.mode.title}: bytes are sent as typed, without Modbus framing.", "warn")
        else:
            self._preview("")

    # ------------------------------------------------------------------ traffic
    def traffic_batch(self, records: list[TrafficRecord]) -> None:
        """Called by the app with new traffic (batched)."""
        for record in records:
            self.session.add(record)
        self._update_counters()

    def _render_pending(self) -> None:
        """Write packets that are complete (RX gap elapsed) and not shown yet."""
        log = self.query_one("#rt-view", RichLog)
        now = datetime.now()
        packets = list(self.session.packets)
        for i, packet in enumerate(packets):
            if packet.seq <= self._rendered_seq:
                continue
            is_last = i == len(packets) - 1
            if (is_last and packet.direction == "RX" and packet.last is not None
                    and (now - packet.last).total_seconds() <= self.session.rx_gap):
                break  # still receiving this packet
            log.write(self._line(packet))
            self._rendered_seq = packet.seq

    def _line(self, p: Packet) -> Text:
        view = str(self.query_one("#view", Select).value)
        bo = str(self.query_one("#byte_order", Select).value)
        wo = str(self.query_one("#word_order", Select).value)
        with_hex = self.query_one("#with_hex", Checkbox).value
        data = bytes(p.data)
        line = Text()
        line.append(p.time.strftime("%H:%M:%S.%f")[:-3] + " ", style="dim")
        line.append(f"{p.direction} ", style="bold green" if p.direction == "TX" else "bold cyan")
        line.append(f"[{len(data):>4}] ", style="dim")
        if p.masked:
            line.append(masked_hex(data, p.masked))
            line.append("  (contains hidden password bytes)", style="italic dim")
            return line
        if view == "hex":
            line.append(data.hex(" ").upper())
        else:
            line.append(decode(data, view, bo, wo))
            if with_hex:
                line.append(f"   | {data.hex(' ').upper()}", style="dim")
        if p.note:
            line.append(f"  {p.note}", style="italic dim")
        return line

    def rerender(self) -> None:
        self.query_one("#rt-view", RichLog).clear()
        self._rendered_seq = 0
        self._render_pending()

    def _update_counters(self) -> None:
        c = self.session.counters
        text = Text()
        text.append(f"TX {c.tx_bytes} B / {c.tx_packets} pkt  ", style="green")
        text.append(f"RX {c.rx_bytes} B / {c.rx_packets} pkt", style="cyan")
        self.query_one("#rt-counters", Static).update(text)

    # ------------------------------------------------------------------ send
    def _preview(self, text: str, level: str = "info") -> None:
        widget = self.query_one("#tx-preview", Static)
        widget.set_classes(f"msg-{level}" if level != "info" else "")
        widget.update(Text(text))

    def build_tx(self) -> bytes:
        q = self.query_one
        data = encode_tx(q("#tx", Input).value, str(q("#tx_format", Select).value), str(q("#line_end", Select).value))
        algo = str(q("#tx_checksum", Select).value)
        if algo != "none":
            data += compute_checksum(algo, data)
        return data

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "tx":
            if not event.value:
                self._explain_target()
                return
            try:
                data = self.build_tx()
            except EncodeError as exc:
                self._preview(f"✖ {exc}", "error")
            else:
                self._preview(f"→ {len(data)} byte(s): {data.hex(' ').upper()}")
        elif event.input.id == "conv":
            self._convert(event.value)
        elif event.input.id in ("rx_gap", "buffer"):
            self._apply_limits()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id in ("view", "byte_order", "word_order"):
            self.rerender()
        elif event.select.id in ("tx_format", "line_end", "tx_checksum"):
            self.on_input_changed(Input.Changed(self.query_one("#tx", Input), self.query_one("#tx", Input).value))

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "with_hex":
            self.rerender()

    def _apply_limits(self) -> None:
        try:
            gap = int(self.query_one("#rx_gap", Input).value) / 1000.0
            size = int(self.query_one("#buffer", Input).value)
        except ValueError:
            self._preview("✖ RX gap and buffer must be whole numbers", "error")
            return
        try:
            self.session.set_limits(gap, size)
        except ValueError as exc:
            self._preview(f"✖ {exc}", "error")
            return
        self._explain_target()

    def _convert(self, text: str) -> None:
        result = self.query_one("#conv-result", Static)
        if not text.strip():
            result.update("")
            return
        try:
            result.update(Text(f"ASCII: {hex_to_ascii(text)}"))
        except EncodeError:
            try:
                result.update(Text(f"HEX: {ascii_to_hex(text)}"))
            except EncodeError as exc:
                result.update(Text(f"✖ {exc}", style="red"))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "tx":
            self.action_send()

    def action_send(self) -> None:
        cm = self.mu_app.connection
        if not cm.connected or cm.link is None:
            self.notify("Not connected.", severity="error")
            return
        try:
            data = self.build_tx()
        except EncodeError as exc:
            self._preview(f"✖ {exc}", "error")
            return
        self.session.remember(self.query_one("#tx", Input).value)
        self._history_pos = None
        self.run_worker(self._send(data), group="raw-send")

    async def _send(self, data: bytes) -> None:
        link = self.mu_app.connection.link
        if link is None:
            return
        try:
            await link.write(data)
        except LinkError as exc:
            self._preview(f"✖ send failed: {exc}", "error")
            self.mu_app.log_event(f"Raw send failed: {exc}", "error")

    def action_history(self, step: int) -> None:
        tx = self.query_one("#tx", Input)
        if not tx.has_focus or not self.session.history:
            return
        hist = self.session.history
        pos = len(hist) if self._history_pos is None else self._history_pos
        pos = max(0, min(len(hist), pos + step))
        self._history_pos = pos
        tx.value = hist[pos] if pos < len(hist) else ""
        tx.cursor_position = len(tx.value)

    def action_clear(self) -> None:
        self.session.clear()
        self.query_one("#rt-view", RichLog).clear()
        self._rendered_seq = 0
        self._update_counters()

    def action_focus_tx(self) -> None:
        self.query_one("#tx", Input).focus()

    def action_back(self) -> None:
        self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "send":
            self.action_send()
        elif event.button.id == "clear":
            self.action_clear()
