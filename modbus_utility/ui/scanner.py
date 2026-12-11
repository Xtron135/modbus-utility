"""Modbus device scanner page (F3)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Checkbox, DataTable, Footer, Header, Input, Label, ProgressBar, Select, Static

from ..config.settings import SCAN_STRATEGIES, ScanSettings, TcpSettings
from ..core.device_scanner import (
    CONFIRMED_STATES,
    DeviceScanner,
    ScanResult,
    ScanSummary,
    estimate_seconds,
    unit_range,
)
from ..core.ip_ranges import HostListError, parse_hosts
from ..core.modbus_protocol import READ_FUNCTIONS
from ..core.modes import CommunicationMode
from ..core.scan_export import export_csv
from .widgets import ConnectionStatus, TrafficMonitor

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


class FormRow(Horizontal):
    DEFAULT_CSS = """
    FormRow { height: auto; }
    FormRow > Label { width: 16; padding: 1 1 0 0; text-align: right; }
    FormRow > Input, FormRow > Select { width: 1fr; }
    """

    def __init__(self, label: str, *children, **kwargs) -> None:
        super().__init__(Label(label), *children, **kwargs)


class ScannerScreen(Screen[None]):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        # priority: these must work while the cursor is in an input field
        Binding("ctrl+r", "start", "Start", priority=True),
        Binding("ctrl+x", "stop", "Stop", priority=True),
        Binding("ctrl+e", "export", "Export", priority=True),
        Binding("ctrl+o", "toggle_only", "Only responding", show=False, priority=True),
        Binding("ctrl+u", "change_id", "Change ID", priority=True),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.scanner: DeviceScanner | None = None
        self.only_responding = False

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
                yield Static("[b]Scan settings[/b] (read-only requests)", classes="section-title")
                yield FormRow("Start Unit ID", Input(str(s.start_unit), type="integer", id="start_unit"))
                yield FormRow("End Unit ID", Input(str(s.end_unit), type="integer", id="end_unit"))
                yield FormRow("Function", Select([(f"{int(fc):02d} {name}", int(fc)) for fc, (name, _) in READ_FUNCTIONS.items()],
                                                 value=s.function, allow_blank=False, id="function"))
                yield FormRow("Register addr", Input(str(s.address), type="integer", id="address"))
                yield FormRow("Count", Input(str(s.count), type="integer", id="count"))
                yield FormRow("Timeout (ms)", Input(f"{s.timeout * 1000:g}", type="number", id="timeout"))
                yield FormRow("Retries", Input(str(s.retries), type="integer", id="retries"))
                yield FormRow("Strategy", Select([(v, k) for k, v in SCAN_STRATEGIES.items()],
                                                 value=s.strategy, allow_blank=False, id="strategy"))
                yield FormRow("Delay (ms)", Input(f"{s.delay * 1000:g}", type="number", id="delay"))
                yield Checkbox("Read device identification (FC43)", s.read_device_id, id="read_device_id")
                yield FormRow("TCP hosts", Input(s.tcp_hosts, id="tcp_hosts",
                                                  placeholder="blank = connected device"))
                yield Static("Multiple hosts: 192.168.1.10, 192.168.1.20-30, 10.0.0.0/28 "
                             "(uses the MODBUS TCP port/timeouts)", classes="dim hint")
                with Horizontal(id="scan-buttons"):
                    yield Button("Start (Ctrl+R)", id="start", variant="success")
                    yield Button("Stop (Ctrl+X)", id="stop", variant="error", disabled=True)
                with Horizontal(id="scan-buttons2"):
                    yield Button("Export CSV (Ctrl+E)", id="export")
                    yield Button("Back (Esc)", id="back")
            with Vertical(id="scan-results"):
                yield Static("", id="scan-target")
                yield ProgressBar(total=1, show_eta=True, id="scan-progress")
                yield Static("", id="scan-counters")
                yield Checkbox("Only show responding / unverified IDs (Ctrl+O)", False, id="only")
                yield DataTable(id="scan-table", zebra_stripes=True, cursor_type="row")
                yield Static("", id="scan-notes")
        yield TrafficMonitor(id="traffic")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = "Modbus device scanner"
        table = self.query_one("#scan-table", DataTable)
        table.add_columns("Target", "Unit", "Status", "ms", "FC", "Tries", "Device info", "Details", "Error")
        self.mu_app.refresh_status()
        self._describe_target()
        # restore the last scan of this session
        if self.mu_app.scan_results:
            self._rebuild_table()
            self._show_summary(self.mu_app.scan_summary)
        self.query_one("#start_unit", Input).focus()

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < NARROW, "narrow")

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
            text = ("[b]No Modbus connection.[/b] Connect in MODBUS RTU or MODBUS TCP (F2, then F8), "
                    "or enter TCP hosts.")
        self.query_one("#scan-target", Static).update(text)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "tcp_hosts":
            self._describe_target()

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
        )
        if not errors:
            errors = settings.validate()
        return settings, errors

    def _notes(self, text: str, level: str = "info") -> None:
        notes = self.query_one("#scan-notes", Static)
        notes.set_classes(f"msg-{level}" if level != "info" else "")
        notes.update(text)

    def _row(self, r: ScanResult) -> tuple:
        return (
            r.host or "-",
            "" if r.unit < 0 else str(r.unit),
            Text(r.status.upper(), style=STATUS_STYLE.get(r.status, "")),
            "" if r.elapsed_ms is None else f"{r.elapsed_ms:.0f}",
            f"{r.function:02d}",
            str(r.attempts),
            r.device_info,
            r.details,
            r.error,
        )

    def _visible(self, r: ScanResult) -> bool:
        return not self.only_responding or r.status in (*CONFIRMED_STATES, "unverified", "error")

    def _rebuild_table(self) -> None:
        table = self.query_one("#scan-table", DataTable)
        table.clear()
        for r in self.mu_app.scan_results:
            if self._visible(r):
                table.add_row(*self._row(r))

    def _show_summary(self, s: ScanSummary | None) -> None:
        if s is None:
            return
        bar = self.query_one("#scan-progress", ProgressBar)
        bar.update(total=max(s.total, 1), progress=s.done)
        state = "STOPPED" if s.stopped else ("RUNNING" if self.scanner and s.duration_s == 0 else "DONE")
        text = Text()
        text.append(f"{state}  ", style="bold")
        text.append(f"{s.done}/{s.total} IDs   ")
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
        if self._visible(r):
            table = self.query_one("#scan-table", DataTable)
            table.add_row(*self._row(r))
            if r.confirmed or r.status == "unverified":
                table.move_cursor(row=table.row_count - 1)

    def _on_progress(self, s: ScanSummary) -> None:
        self.mu_app.scan_summary = s
        self._show_summary(s)

    # ------------------------------------------------------------------ actions
    def action_start(self) -> None:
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
            self._notes("Not connected in a Modbus mode. Connect first (F2 → F8) or enter TCP hosts.", "error")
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

        best, worst = estimate_seconds(settings, len(units), max(len(hosts), 1))
        self.mu_app.scan_results = []
        self.mu_app.scan_summary = None
        self.query_one("#scan-table", DataTable).clear()
        self._notes(f"Scanning {len(units)} Unit ID(s)" + (f" on {len(hosts)} host(s)" if hosts else "")
                    + f" - worst case about {worst:.0f} s if nothing answers.")
        self.scanner = DeviceScanner(settings, self._on_result, self._on_progress)
        self._set_running(True)
        self.mu_app.log_event(
            f"Scan started: IDs {settings.start_unit}-{settings.end_unit}, FC{settings.function:02d} "
            f"@{settings.address} x{settings.count}, {settings.strategy}, timeout {settings.timeout * 1000:g} ms"
            + (f", hosts: {settings.tcp_hosts}" if hosts else ""))
        self.run_worker(self._run(hosts), group="scan", exclusive=True)

    async def _run(self, hosts: list[str]) -> None:
        scanner = self.scanner
        assert scanner is not None
        summary: ScanSummary | None = None
        try:
            if hosts:
                tcp = self.mu_app.settings.for_mode(CommunicationMode.MODBUS_TCP)
                assert isinstance(tcp, TcpSettings)
                summary = await scanner.scan_hosts(hosts, tcp)
            else:
                client = self.mu_app.connection.modbus
                if client is None:
                    raise RuntimeError("connection closed before the scan started")
                summary = await scanner.scan_client(client)
        except Exception as exc:  # noqa: BLE001 - report anything unexpected, never crash the UI
            self._notes(f"Scan aborted: {escape(str(exc))}", "error")
            self.mu_app.log_event(f"Scan aborted: {exc}", "error")
        finally:
            self.scanner = None
            self._set_running(False)
        if summary is not None:
            self._show_summary(summary)
            level = "warn" if summary.notes or summary.stopped else "ok"
            lines = [f"{'Stopped' if summary.stopped else 'Finished'}: {summary.confirmed} confirmed, "
                     f"{summary.unverified} unverified, {summary.no_response} no response, {summary.errors} errors."]
            lines += [f"⚠ {n}" for n in summary.notes]
            lines.append("A confirmed Unit ID means something answered at that address - "
                         "not necessarily a separate physical device.")
            self._notes("\n".join(escape(line) for line in lines), level)
            self.mu_app.log_event(lines[0], "ok" if not summary.stopped else "warn")
            for n in summary.notes:
                self.mu_app.log_event(f"Scan note: {n}", "warn")

    def _set_running(self, running: bool) -> None:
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
        """Open the Unit ID manager for the highlighted result."""
        from .unit_id import UnitIdScreen

        if self.scanner is not None:
            self.notify("Stop the scan first.", severity="warning")
            return
        table = self.query_one("#scan-table", DataTable)
        visible = [r for r in self.mu_app.scan_results if self._visible(r)]
        unit = None
        if visible and 0 <= table.cursor_row < len(visible):
            r = visible[table.cursor_row]
            if r.unit >= 0:
                unit = r.unit
        self.app.push_screen(UnitIdScreen(unit))

    def action_toggle_only(self) -> None:
        box = self.query_one("#only", Checkbox)
        box.value = not box.value

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "only":
            self.only_responding = event.value
            self._rebuild_table()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"start": self.action_start, "stop": self.action_stop,
                   "export": self.action_export, "back": self.action_back}.get(event.button.id or "")
        if handler:
            handler()
