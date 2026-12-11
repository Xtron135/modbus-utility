"""Modbus device scanner page (F3)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Checkbox, DataTable, Footer, Header, Input, Label, ProgressBar, Select, Static

from ..config.settings import SCAN_STRATEGIES, ScanSettings, SerialSettings, TcpSettings
from ..core.device_scanner import (
    AUTO_BAUDRATES,
    AUTO_FUNCTIONS,
    DeviceScanner,
    ScanResult,
    ScanStep,
    ScanSummary,
    build_steps,
    estimate_seconds,
    unit_range,
)
from ..core.ip_ranges import HostListError, parse_hosts
from ..core.modbus_protocol import READ_FUNCTIONS
from ..core.modes import CommunicationMode
from ..core.scan_export import export_csv
from ..core.transport import LinkError
from .configuration import ConfigurationScreen
from .widgets import ConfirmScreen, ConnectionStatus, TrafficMonitor

MODBUS_MODES = (CommunicationMode.MODBUS_RTU, CommunicationMode.MODBUS_TCP)

if TYPE_CHECKING:
    from .app import ModbusUtilityApp

STATUS_STYLE = {
    "responding": "bold green",
    "exception": "green",
    "unverified": "bold yellow",
    "no-response": "dim",
    "error": "bold red",
}
NARROW = 110


def _int(text: str, name: str, errors: list[str]) -> int:
    try:
        return int(text.strip(), 10)
    except ValueError:
        errors.append(f"{name}: '{text}' is not a whole number")
        return -1


def _ms(text: str, name: str, errors: list[str]) -> float:
    try:
        return float(text.strip()) / 1000.0
    except ValueError:
        errors.append(f"{name}: '{text}' is not a number")
        return -1.0


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def new_summary(saved: SerialSettings, baud: int) -> str:
    from dataclasses import replace

    return replace(saved, baudrate=baud).summary()


class FormRow(Horizontal):
    DEFAULT_CSS = """
    FormRow { height: auto; }
    FormRow > Label { width: 15; padding: 0 1 0 0; text-align: right; }
    FormRow > Input, FormRow > Select { width: 1fr; }
    """

    def __init__(self, label: str, *children, **kwargs) -> None:
        super().__init__(Label(label), *children, **kwargs)


FUNCTION_OPTIONS = [(f"{int(fc):02d} {name}", int(fc)) for fc, (name, _) in READ_FUNCTIONS.items()]


def _combo(r: ScanResult) -> str:
    return (f"{r.baudrate}/" if r.baudrate else "") + f"FC{r.function:02d}"


class CustomScanScreen(ModalScreen["ScanStep | None"]):
    """Shown when the automatic sweep found nothing: one more try with a custom baud rate / function."""

    BINDINGS = [Binding("escape", "cancel", "Not now")]
    DEFAULT_CSS = """
    CustomScanScreen { align: center middle; }
    CustomScanScreen > Vertical {
        width: 80%; max-width: 96; min-width: 50; height: auto; max-height: 90%;
        border: thick $warning; background: $surface; padding: 1 2;
    }
    CustomScanScreen FormRow { height: auto; }
    CustomScanScreen Horizontal#custom-buttons { height: auto; margin-top: 1; }
    CustomScanScreen Button { margin-right: 2; }
    """

    def __init__(self, message: str, baudrate: int | None, function: int) -> None:
        super().__init__()
        self.message = message
        self.baudrate = baudrate  # None = Modbus TCP (no baud rate)
        self.function = function

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(self.message, id="custom-message")
            if self.baudrate is not None:
                yield FormRow("Baud rate", Input(str(self.baudrate), type="integer", id="custom_baud",
                                                 placeholder="e.g. 38400, 57600, 1200"))
            yield FormRow("Function", Select(FUNCTION_OPTIONS, value=self.function, allow_blank=False,
                                             id="custom_function"))
            yield Static("", id="custom-error", classes="msg-error")
            with Horizontal(id="custom-buttons"):
                yield Button("Scan with these", id="custom-scan", variant="success")
                yield Button("Not now (Esc)", id="custom-cancel")

    def on_mount(self) -> None:
        target = "#custom_baud" if self.baudrate is not None else "#custom_function"
        self.query_one(target).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "custom-scan":
            self._submit()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        baud = None
        if self.baudrate is not None:
            text = self.query_one("#custom_baud", Input).value.strip()
            try:
                baud = int(text, 10)
            except ValueError:
                baud = -1
            if not 50 <= baud <= 4_000_000:
                self.query_one("#custom-error", Static).update(f"'{escape(text)}' is not a baud rate (50-4000000)")
                return
        self.dismiss(ScanStep(baud, int(self.query_one("#custom_function", Select).value)))


class ScannerScreen(Screen[None]):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        # priority: these must work while the cursor is in an input field
        Binding("ctrl+r", "start", "Start", priority=True),
        Binding("ctrl+x", "stop", "Stop", priority=True),
        Binding("ctrl+e", "export", "Export", priority=True),
        Binding("ctrl+u", "change_id", "Change ID", priority=True),
        Binding("f8", "connect", "Connect", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.scanner: DeviceScanner | None = None
        self._restore_baud: int | None = None  # baud rate to go back to when the sweep finds nothing

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        s = self.mu_app.settings.scan
        yield Header()
        yield ConnectionStatus(id="status")
        with Horizontal(id="scan-body"):
            with VerticalScroll(id="scan-form"):
                yield Static("[b]1. Connection[/b]", classes="section-title")
                yield FormRow("Mode", Select([(m.title, m.key) for m in MODBUS_MODES],
                                             value=self._default_mode().key, allow_blank=False, id="scan-mode", compact=True))
                yield Static("", id="conn-summary", classes="hint")
                with Horizontal(id="conn-buttons"):
                    yield Button("Connect F8", id="connect", variant="success", compact=True)
                    yield Button("Settings F2", id="settings", compact=True)
                    yield Button("Disconnect", id="disconnect", variant="error", compact=True)
                yield Static("[b]2. Scan[/b] (read-only requests, automatic)", classes="section-title")
                with Horizontal(id="scan-buttons"):
                    yield Button("▶ Start scan ^R", id="start", variant="success", compact=True)
                    yield Button("■ Stop ^X", id="stop", variant="error", disabled=True, compact=True)
                yield Checkbox("Auto sweep baud rates + functions", s.auto_sweep,
                               id="auto_sweep", compact=True)
                yield Static(f"Current baud + first FC, then {'/'.join(map(str, AUTO_BAUDRATES))} x "
                             f"FC{'/'.join(f'{f:02d}' for f in AUTO_FUNCTIONS)}. Runs all - Stop when done.",
                             classes="dim hint")
                yield Checkbox("Limit ID range (off = all 1-247)", s.limit_range, id="limit_range", compact=True)
                yield FormRow("Start Unit ID", Input(str(s.start_unit), type="integer", id="start_unit",
                                                     disabled=not s.limit_range, compact=True))
                yield FormRow("End Unit ID", Input(str(s.end_unit), type="integer", id="end_unit",
                                                   disabled=not s.limit_range, compact=True))
                with Horizontal(id="scan-buttons2"):
                    yield Button("Export CSV ^E", id="export", compact=True)
                    yield Button("Back Esc", id="back", compact=True)
                yield Static("[b]3. Advanced[/b] (defaults are fine for most devices)", classes="section-title")
                yield FormRow("First function", Select(FUNCTION_OPTIONS, value=s.function, allow_blank=False,
                                                       id="function", compact=True))
                yield FormRow("Register addr", Input(str(s.address), type="integer", id="address", compact=True))
                yield FormRow("Count", Input(str(s.count), type="integer", id="count", compact=True))
                yield FormRow("Timeout (ms)", Input(f"{s.timeout * 1000:g}", type="number", id="timeout", compact=True))
                yield FormRow("Retries", Input(str(s.retries), type="integer", id="retries", compact=True))
                yield FormRow("Strategy", Select([(v, k) for k, v in SCAN_STRATEGIES.items()],
                                                 value=s.strategy, allow_blank=False, id="strategy", compact=True))
                yield FormRow("Delay (ms)", Input(f"{s.delay * 1000:g}", type="number", id="delay", compact=True))
                yield Checkbox("Read device identification (FC43)", s.read_device_id, id="read_device_id", compact=True)
                yield FormRow("TCP hosts", Input(s.tcp_hosts, id="tcp_hosts",
                                                  placeholder="blank = connected device", compact=True))
                yield Static("Multiple hosts: 192.168.1.10, 192.168.1.20-30, 10.0.0.0/28 "
                             "(uses the MODBUS TCP port/timeouts)", classes="dim hint")
            with Vertical(id="scan-results"):
                yield Static("", id="scan-target")
                yield ProgressBar(total=1, show_eta=True, id="scan-progress")
                yield Static("", id="scan-counters")
                with Horizontal(id="scan-tables"):
                    with Vertical(id="all-pane"):
                        yield DataTable(id="scan-table", zebra_stripes=True, cursor_type="row")
                    with Vertical(id="found-pane"):
                        yield DataTable(id="found-table", zebra_stripes=True, cursor_type="row")
                        yield Button("Change Unit ID (Ctrl+U)", id="change-id", variant="warning", compact=True)
                yield Static("", id="scan-notes")
        yield TrafficMonitor(id="traffic")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = "Modbus device scanner"
        table = self.query_one("#scan-table", DataTable)
        table.add_columns("Unit", "Status", "ms", "Baud", "FC", "Tries", "Details / error", "Target")
        found = self.query_one("#found-table", DataTable)
        found.add_columns("Unit", "Status", "Baud/FC", "ms", "Device info", "Target")
        self.query_one("#all-pane").border_title = "All scanned IDs"
        self._update_found_title()
        self.mu_app.refresh_status()
        self._describe_connection()
        self._describe_target()
        # restore the last scan of this session
        if self.mu_app.scan_results:
            self._rebuild_table()
            self._show_summary(self.mu_app.scan_summary)
        cm = self.mu_app.connection
        self.query_one("#start" if cm.connected and cm.modbus is not None else "#connect", Button).focus()

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < NARROW, "narrow")

    # ------------------------------------------------------------------ connection
    def _default_mode(self) -> CommunicationMode:
        cm = self.mu_app.connection
        for mode in (cm.mode if cm.connected else None, self.mu_app.active_mode):
            if mode in MODBUS_MODES:
                return mode
        return CommunicationMode.MODBUS_RTU

    def _selected_mode(self) -> CommunicationMode:
        return CommunicationMode.from_key(str(self.query_one("#scan-mode", Select).value))

    def _describe_connection(self) -> None:
        mode = self._selected_mode()
        settings = self.mu_app.settings.for_mode(mode)
        cm = self.mu_app.connection
        if cm.connected and cm.mode is mode:
            text = f"[green]Connected[/green]: {escape(settings.summary())}"
        else:
            text = f"Saved settings: {escape(settings.summary())}  (change with F2)"
            if mode.is_serial and not getattr(settings, "port", "") and not self.mu_app.simulate:
                text += "\n[yellow]No serial port set - press F2 first.[/yellow]"
        self.query_one("#conn-summary", Static).update(text)
        self._describe_target()

    def on_screen_resume(self) -> None:
        self._describe_connection()

    def connection_changed(self) -> None:
        """Called by the app on every connection state change."""
        self._describe_connection()

    def action_connect(self) -> None:
        if self.scanner is not None:
            self.notify("Stop the scan first.", severity="warning")
            return
        mode = self._selected_mode()
        settings = self.mu_app.settings.for_mode(mode)
        errors = settings.validate()
        if errors:
            self._notes("Cannot connect - fix the settings (F2):\n• " + "\n• ".join(escape(e) for e in errors),
                        "error")
            return
        self.run_worker(self._connect(mode, settings), group="connection", exclusive=True)

    async def _connect(self, mode: CommunicationMode, settings) -> None:
        self._notes(f"Connecting to {escape(settings.summary())} ...", "warn")
        if await self.mu_app.connect_mode(mode, settings):
            self._notes("Connected. Press Ctrl+R to scan.", "ok")
        else:
            self._notes(f"Connect failed: {escape(self.mu_app.connection.last_error)}", "error")
        self._describe_connection()

    def action_settings(self) -> None:
        self.app.push_screen(ConfigurationScreen(self._selected_mode()))

    # ------------------------------------------------------------------ helpers
    def _describe_target(self) -> None:
        cm = self.mu_app.connection
        hosts = self.query_one("#tcp_hosts", Input).value.strip()
        if hosts:
            tcp = self.mu_app.settings.for_mode(CommunicationMode.MODBUS_TCP)
            text = f"Target: TCP host list, port {tcp.port} (own connections, independent of F8)"
        elif cm.connected and cm.modbus is not None and cm.mode is not None:
            text = f"Target: {cm.mode.title} - {cm.link.description if cm.link else ''}"
        else:
            text = "[b]Not connected.[/b] Pick the mode and press Connect (F8), or enter TCP hosts."
        self.query_one("#scan-target", Static).update(text)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "tcp_hosts":
            self._describe_target()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "limit_range":
            for wid in ("#start_unit", "#end_unit"):
                self.query_one(wid, Input).disabled = not event.value

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "scan-mode":
            self._describe_connection()

    def read_form(self) -> tuple[ScanSettings, list[str]]:
        errors: list[str] = []
        q = self.query_one
        settings = ScanSettings(
            start_unit=_int(q("#start_unit", Input).value, "Start Unit ID", errors),
            end_unit=_int(q("#end_unit", Input).value, "End Unit ID", errors),
            timeout=_ms(q("#timeout", Input).value, "Timeout", errors),
            retries=_int(q("#retries", Input).value, "Retries", errors),
            function=int(q("#function", Select).value),
            address=_int(q("#address", Input).value, "Register address", errors),
            count=_int(q("#count", Input).value, "Count", errors),
            strategy=str(q("#strategy", Select).value),
            delay=_ms(q("#delay", Input).value, "Delay", errors),
            read_device_id=q("#read_device_id", Checkbox).value,
            tcp_hosts=q("#tcp_hosts", Input).value.strip(),
            limit_range=q("#limit_range", Checkbox).value,
            auto_sweep=q("#auto_sweep", Checkbox).value,
        )
        if not errors:
            errors = settings.validate()
        return settings, errors

    @property
    def _page_gone(self) -> bool:
        """True while the page (or the app) is being torn down: widgets may already be gone."""
        if not self.is_attached:
            return True
        try:
            self.query_one("#scan-notes")
        except NoMatches:
            return True
        return False

    def _notes(self, text: str, level: str = "info") -> None:
        if self._page_gone:
            return
        notes = self.query_one("#scan-notes", Static)
        notes.set_classes(f"msg-{level}" if level != "info" else "")
        notes.update(text)

    def _row(self, r: ScanResult) -> tuple:
        info = " | ".join(x for x in (r.device_info, r.details, r.error) if x)
        return (
            "" if r.unit < 0 else str(r.unit),
            Text(r.status.upper(), style=STATUS_STYLE.get(r.status, "")),
            "" if r.elapsed_ms is None else f"{r.elapsed_ms:.0f}",
            str(r.baudrate or "-"),
            f"{r.function:02d}",
            str(r.attempts),
            info,
            r.host or "-",
        )

    @staticmethod
    def _responded(r: ScanResult) -> bool:
        """Something answered at this ID (confirmed, or a garbled reply worth checking)."""
        return r.unit >= 0 and (r.confirmed or r.status == "unverified")

    def _found_row(self, r: ScanResult) -> tuple:
        return (str(r.unit), Text(r.status.upper(), style=STATUS_STYLE.get(r.status, "")), _combo(r),
                "" if r.elapsed_ms is None else f"{r.elapsed_ms:.0f}", r.device_info, r.host or "-")

    def found_results(self) -> list[ScanResult]:
        return [r for r in self.mu_app.scan_results if self._responded(r)]

    def _update_found_title(self) -> None:
        found = self.found_results()
        confirmed = sum(1 for r in found if r.confirmed)
        title = f"Responded: {confirmed}"
        title += f" (+{len(found) - confirmed} unverified)" if len(found) > confirmed else ""
        self.query_one("#found-pane").border_title = title

    def _rebuild_table(self) -> None:
        table = self.query_one("#scan-table", DataTable)
        found = self.query_one("#found-table", DataTable)
        table.clear()
        found.clear()
        for r in self.mu_app.scan_results:
            table.add_row(*self._row(r))
            if self._responded(r):
                found.add_row(*self._found_row(r))
        self._update_found_title()

    def _show_summary(self, s: ScanSummary | None) -> None:
        if s is None or self._page_gone:
            return
        bar = self.query_one("#scan-progress", ProgressBar)
        bar.update(total=max(s.total, 1), progress=s.done)
        state = "STOPPED" if s.stopped else ("RUNNING" if self.scanner and s.duration_s == 0 else "DONE")
        text = Text()
        text.append(f"{state}  ", style="bold")
        if s.step:
            current = min(s.steps_done + (1 if state == "RUNNING" else 0), s.steps_total) or 1
            text.append(f"step {current}/{s.steps_total}: {s.step}   ", style="bold cyan")
        text.append(f"{s.done}/{s.total} requests   " if s.steps_total > 1 else f"{s.done}/{s.total} IDs   ")
        text.append(f"confirmed {s.confirmed}  ", style="bold green")
        text.append(f"unverified {s.unverified}  ", style="bold yellow")
        text.append(f"no response {s.no_response}  ", style="dim")
        text.append(f"errors {s.errors}", style="bold red" if s.errors else "dim")
        if s.duration_s:
            text.append(f"   {s.duration_s:.1f} s", style="dim")
        self.query_one("#scan-counters", Static).update(text)

    # ------------------------------------------------------------------ callbacks from the scanner
    def _on_result(self, r: ScanResult) -> None:
        self.mu_app.scan_results.append(r)
        if self._page_gone:  # app quitting while the scan finishes
            return
        table = self.query_one("#scan-table", DataTable)
        table.add_row(*self._row(r))
        table.move_cursor(row=table.row_count - 1)  # follow the scan
        if self._responded(r):
            found = self.query_one("#found-table", DataTable)
            found.add_row(*self._found_row(r))
            self._update_found_title()

    def _on_progress(self, s: ScanSummary) -> None:
        self.mu_app.scan_summary = s
        self._show_summary(s)

    # ------------------------------------------------------------------ actions
    def action_start(self) -> None:
        self._start()

    def _start(self, custom: ScanStep | None = None) -> None:
        """Start a scan: the automatic sweep, or (custom) exactly one baud rate / function."""
        if self.scanner is not None:
            self.notify("A scan is already running.", severity="warning")
            return
        settings, errors = self.read_form()
        if errors:
            self._notes("Cannot start:\n• " + "\n• ".join(escape(e) for e in errors), "error")
            return
        cm = self.mu_app.connection
        hosts: list[str] = []
        if settings.tcp_hosts:
            try:
                hosts = parse_hosts(settings.tcp_hosts)
            except HostListError as exc:
                self._notes(f"TCP hosts: {escape(str(exc))}", "error")
                return
            framing = "tcp"
        elif cm.connected and cm.modbus is not None:
            framing = cm.modbus.framing
        else:
            self._notes("Not connected. Pick the mode and press Connect (F8) first, or enter TCP hosts.", "error")
            return
        try:
            units = unit_range(settings, framing)
        except ValueError as exc:
            self._notes(escape(str(exc)), "error")
            return
        self.mu_app.settings.scan = settings
        try:
            self.mu_app.store.save(self.mu_app.settings)
        except (OSError, ValueError) as exc:
            self.mu_app.log_event(f"Could not save scan settings: {exc}", "warn")

        scan_settings = settings
        if custom is not None:  # one combination only, no sweep
            from dataclasses import replace

            scan_settings = replace(settings, function=custom.function, auto_sweep=False)
            steps = [custom if framing == "rtu" and not hosts else ScanStep(None, custom.function)]
        elif hosts:
            steps = build_steps(settings, "tcp")
        else:
            steps = build_steps(settings, framing, cm.baudrate)
        self._restore_baud = cm.baudrate if not hosts else None

        best, worst = estimate_seconds(settings, len(units), max(len(hosts), 1), len(steps))
        self.mu_app.scan_results = []
        self.mu_app.scan_summary = None
        self._rebuild_table()
        what = f"Scanning {len(units)} Unit ID(s) ({units.start}-{units.stop - 1})" \
            + (f" on {len(hosts)} host(s)" if hosts else "")
        if len(steps) > 1:
            what += (f", {len(steps)} baud/function combinations (all of them - Stop when you have your devices)"
                     f" (first: {steps[0].label() if steps[0].baudrate else ScanStep(cm.baudrate, steps[0].function).label()})")
        elif custom is not None:
            what += f" with {ScanStep(custom.baudrate, custom.function).label()}"
        self._notes(f"{what} - worst case about {_duration(worst)} if nothing answers. Ctrl+X stops.")
        self.scanner = DeviceScanner(scan_settings, self._on_result, self._on_progress)
        self.scanner.on_step = self._on_step
        self._set_running(True)
        self.mu_app.log_event(
            f"Scan started: IDs {units.start}-{units.stop - 1}, FC{settings.function:02d} "
            f"@{settings.address} x{settings.count}, {settings.strategy}, timeout {settings.timeout * 1000:g} ms, "
            f"{len(steps)} step(s): {', '.join(s.label() for s in steps[:6])}{' …' if len(steps) > 6 else ''}"
            + (f", hosts: {settings.tcp_hosts}" if hosts else ""))
        self.run_worker(self._run(hosts, steps, custom is not None), group="scan", exclusive=True)

    def _on_step(self, s: ScanSummary) -> None:
        self.mu_app.log_event(f"Scan step {s.steps_done + 1}/{s.steps_total}: {s.step}")
        self._show_summary(s)

    async def _run(self, hosts: list[str], steps: list[ScanStep], custom: bool = False) -> None:
        scanner = self.scanner
        assert scanner is not None
        cm = self.mu_app.connection
        summary: ScanSummary | None = None
        try:
            if hosts:
                tcp = self.mu_app.settings.for_mode(CommunicationMode.MODBUS_TCP)
                assert isinstance(tcp, TcpSettings)
                summary = await scanner.scan_hosts(hosts, tcp)
            else:
                client = cm.modbus
                if client is None:
                    raise RuntimeError("connection closed before the scan started")
                summary = await scanner.scan_client(client, steps=steps, set_baudrate=cm.set_baudrate)
        except Exception as exc:  # noqa: BLE001 - report anything unexpected, never crash the UI
            self._notes(f"Scan aborted: {escape(str(exc))}", "error")
            self.mu_app.log_event(f"Scan aborted: {exc}", "error")
        finally:
            self.scanner = None
            self._set_running(False)
        if summary is None or self._page_gone:
            await self._restore_baudrate()
            return
        self._show_summary(summary)
        level = "warn" if summary.notes or summary.stopped else "ok"
        lines = [f"{'Stopped' if summary.stopped else 'Finished'}: {summary.confirmed} confirmed, "
                 f"{summary.unverified} unverified, {summary.no_response} no response, {summary.errors} errors."]
        if summary.found_steps:
            lines.append(f"Devices found with: {'; '.join(summary.found_steps)} "
                         f"({len(summary.tried)} of {summary.steps_total} combinations scanned).")
        elif len(summary.tried) > 1:
            lines.append(f"Tried {len(summary.tried)} combinations: {', '.join(summary.tried)}.")
        lines += [f"⚠ {n}" for n in summary.notes]
        bauds = sorted({r.baudrate for r in self.mu_app.scan_results if r.confirmed and r.baudrate})
        if len(bauds) > 1:
            level = "warn"
            lines.append(f"⚠ Devices answer at different baud rates ({', '.join(map(str, bauds))}). The link goes back "
                         f"to {self._restore_baud} baud; Change Unit ID switches to the selected device's baud rate.")
        if summary.confirmed:
            lines.append("A confirmed Unit ID means something answered at that address - "
                         "not necessarily a separate physical device.")
        self._notes("\n".join(escape(line) for line in lines), level)
        self.mu_app.log_event(lines[0], "ok" if not summary.stopped else "warn")
        for n in summary.notes:
            self.mu_app.log_event(f"Scan note: {n}", "warn")

        if len(bauds) == 1 and bauds[0] != self._restore_baud:
            # every device found uses one (other) baud rate: put the link there and offer to save it
            try:
                await self.mu_app.connection.set_baudrate(bauds[0])
            except LinkError as exc:
                self.mu_app.log_event(f"Could not switch to {bauds[0]} baud: {exc}", "warn")
                await self._restore_baudrate()
                return
            self._offer_save_baud(bauds[0])
            return
        if summary.confirmed:
            await self._restore_baudrate()
            return
        if not summary.confirmed:
            await self._restore_baudrate()
            if not summary.stopped and not self.mu_app.connection.connected and not hosts:
                return
            if not summary.stopped and (len(summary.tried) > 1 or custom or not self.read_form()[0].auto_sweep):
                self._offer_custom(summary, hosts)

    async def _restore_baudrate(self) -> None:
        """Put the serial link back to the baud rate it had before the sweep."""
        cm = self.mu_app.connection
        baud, self._restore_baud = self._restore_baud, None
        if baud is None or cm.baudrate is None or cm.baudrate == baud:
            return
        try:
            await cm.set_baudrate(baud)
            self.mu_app.log_event(f"Serial link back at {baud} baud")
        except LinkError as exc:
            self.mu_app.log_event(f"Could not restore {baud} baud: {exc}", "warn")
        if not self._page_gone:
            self._describe_connection()

    def _offer_save_baud(self, baud: int) -> None:
        """The device answered at another baud rate: the link stays there; offer to save it."""
        self._restore_baud = None
        self._describe_connection()
        saved = self.mu_app.settings.for_mode(CommunicationMode.MODBUS_RTU)
        if not isinstance(saved, SerialSettings) or saved.baudrate == baud:
            return
        self.mu_app.log_event(f"Device answered at {baud} baud - the connection stays at {baud} baud", "ok")

        def answer(yes: bool | None) -> None:
            if not yes:
                self.mu_app.log_event(f"Kept the saved baud rate {saved.baudrate} (live link stays at {baud})")
                return
            from dataclasses import replace

            new = replace(saved, baudrate=baud)
            try:
                self.mu_app.save_mode_settings(CommunicationMode.MODBUS_RTU, new)
            except (OSError, ValueError) as exc:
                self.notify(f"Could not save: {exc}", severity="error")
            self._describe_connection()

        self.app.push_screen(ConfirmScreen(
            f"The device answered at [b]{baud} baud[/b] (saved setting: {saved.baudrate}).\n\n"
            f"The connection stays at {baud} baud for now, so you can change Unit IDs right away.\n"
            f"Save {baud} baud as the MODBUS RTU default?\nNew setting: {escape(new_summary(saved, baud))}",
            yes_label="Save"), answer)

    def _offer_custom(self, summary: ScanSummary, hosts: list[str]) -> None:
        cm = self.mu_app.connection
        serial = not hosts and cm.baudrate is not None
        tried = f"{len(summary.tried)} combination(s)" if summary.tried else "the scan"
        message = (f"[b]Nothing answered[/b] on {tried}.\n"
                   + ("Try a custom baud rate and/or function? (parity / stop bits stay as configured - "
                      "change them with F2 if needed)" if serial else "Try another read function?"))

        def answer(step: ScanStep | None) -> None:
            if step is not None:
                self._start(custom=step)

        self.app.push_screen(CustomScanScreen(message, cm.baudrate if serial else None,
                                              self.read_form()[0].function), answer)

    def _set_running(self, running: bool) -> None:
        if self._page_gone:  # page closed / app quitting while the scan ran
            return
        self.query_one("#start", Button).disabled = running
        self.query_one("#stop", Button).disabled = not running

    def action_stop(self) -> None:
        if self.scanner is not None:
            self.scanner.stop()
            self._notes("Stopping after the current request ...", "warn")

    def action_back(self) -> None:
        if self.scanner is not None:
            self.scanner.stop()
            self.mu_app.log_event("Scan stopped (left the scanner page)", "warn")
            if self._restore_baud is not None:
                self.app.run_worker(self._restore_baudrate(), group="baud-restore")
        self.app.pop_screen()

    def action_export(self) -> None:
        results, summary = self.mu_app.scan_results, self.mu_app.scan_summary
        if not results or summary is None:
            self.notify("Nothing to export yet.", severity="warning")
            return
        try:
            path = export_csv(results, summary, self.mu_app.data_paths.scans_dir,
                              label=str(self.query_one("#scan-target", Static).render()))
        except OSError as exc:
            self.notify(f"Export failed: {exc}", severity="error")
            return
        self.mu_app.log_event(f"Scan results exported to {path}", "ok")
        self.notify(f"Saved {path}", timeout=8)

    def action_change_id(self) -> None:
        """Open the Unit ID manager for the selected responded device (or the highlighted row)."""
        from .unit_id import UnitIdScreen

        if self.scanner is not None:
            self.notify("Stop the scan first.", severity="warning")
            return
        found = self.query_one("#found-table", DataTable)
        table = self.query_one("#scan-table", DataTable)
        selected: ScanResult | None = None
        if table.has_focus and 0 <= table.cursor_row < len(self.mu_app.scan_results):
            selected = self.mu_app.scan_results[table.cursor_row]
        else:
            devices = self.found_results()
            if devices and 0 <= found.cursor_row < len(devices):
                selected = devices[found.cursor_row]
        unit = selected.unit if selected is not None and selected.unit >= 0 else None
        baud = selected.baudrate if selected is not None else None
        cm = self.mu_app.connection
        if baud and cm.baudrate is not None and cm.baudrate != baud and not selected.host:
            self.run_worker(self._switch_then_change_id(baud, unit), group="connection", exclusive=True)
            return
        self.app.push_screen(UnitIdScreen(unit))

    async def _switch_then_change_id(self, baud: int, unit: int | None) -> None:
        """The selected device answered at another baud rate: switch the live link, then open F9."""
        from .unit_id import UnitIdScreen

        try:
            await self.mu_app.connection.set_baudrate(baud)
        except LinkError as exc:
            self.notify(f"Cannot switch to {baud} baud: {exc}", severity="error")
            return
        self.mu_app.log_event(f"Link switched to {baud} baud for Unit ID {unit}")
        self._describe_connection()
        self.app.push_screen(UnitIdScreen(unit))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"start": self.action_start, "stop": self.action_stop,
                   "export": self.action_export, "back": self.action_back, "connect": self.action_connect,
                   "settings": self.action_settings, "disconnect": self.app.action_disconnect,
                   "change-id": self.action_change_id}.get(event.button.id or "")
        if handler:
            handler()
