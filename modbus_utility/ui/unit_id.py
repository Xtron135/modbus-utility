"""Unit ID manager page (F9): change a device's Modbus Unit ID with a profile."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Footer, Header, Input, Label, RichLog, Select, Static

from ..config.device_profiles import AUTH_METHODS, DeviceProfile, ProfileEntry
from ..core.device_id_manager import (
    IdChangeExecutor,
    IdChangeOutcome,
    IdChangePlan,
    PlanError,
    StepOutcome,
    build_plan,
    probe_unit,
)
from .widgets import ConfirmScreen, ConnectionStatus, TrafficMonitor

if TYPE_CHECKING:
    from .app import ModbusUtilityApp

MANUAL = "__manual__"
NARROW = 110
STEP_STYLE = {"ok": "bold green", "sent": "green", "waited": "cyan", "failed": "bold red", "stopped": "yellow"}
STATE_STYLE = {"verified": "bold black on green", "unverified": "bold black on yellow",
               "verify-failed": "bold white on red3", "step-failed": "bold white on red3",
               "stopped": "bold black on yellow"}


class FormRow(Horizontal):
    DEFAULT_CSS = """
    FormRow { height: auto; }
    FormRow > Label { width: 16; padding: 1 1 0 0; text-align: right; }
    FormRow > Input, FormRow > Select { width: 1fr; }
    """

    def __init__(self, label: str, *children, **kwargs) -> None:
        super().__init__(Label(label), *children, **kwargs)


class UnitIdScreen(Screen[None]):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("ctrl+b", "preview", "Preview", priority=True),
        Binding("ctrl+r", "execute", "Change ID", priority=True),
        Binding("ctrl+x", "stop", "Stop", priority=True),
        Binding("ctrl+f", "verify", "Verify", priority=True),
    ]

    def __init__(self, unit: int | None = None, profile_name: str | None = None) -> None:
        super().__init__()
        self.initial_unit = unit
        self.profile_name = profile_name
        self.entries: list[ProfileEntry] = []
        self.executor: IdChangeExecutor | None = None
        self.last_plan: IdChangePlan | None = None
        self.busy = False

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        yield Header()
        yield ConnectionStatus(id="status")
        with Horizontal(id="uid-body"):
            with VerticalScroll(id="uid-form"):
                yield Static("[b]Change Modbus Unit ID[/b]", classes="section-title")
                yield Static("Writes device configuration. Nothing is sent until you confirm the preview.",
                             classes="dim hint")
                yield FormRow("Device", Select([], prompt="Manual entry", id="device"))
                yield FormRow("Current ID", Input("", type="integer", id="current_id", placeholder="1-247"))
                yield FormRow("New ID", Input("", type="integer", id="new_id", placeholder="1-247"))
                yield FormRow("Profile", Select([], prompt="(no profiles)", id="profile"))
                yield FormRow("Password", Input("", password=True, id="password"))
                yield Checkbox("Show password in preview", False, id="reveal")
                yield Checkbox("Check that the new ID is free first", True, id="check_free")
                with Horizontal(classes="button-row"):
                    yield Button("Preview (Ctrl+B)", id="preview", variant="primary")
                    yield Button("Change ID (Ctrl+R)", id="execute", variant="warning")
                with Horizontal(classes="button-row"):
                    yield Button("Stop (Ctrl+X)", id="stop", variant="error", disabled=True)
                    yield Button("Verify (Ctrl+F)", id="verify")
                    yield Button("Back (Esc)", id="back")
                yield Static("", id="uid-profile")
            with Vertical(id="uid-right"):
                with VerticalScroll(id="uid-preview-box"):
                    yield Static("Fill in the IDs, pick a profile and press Ctrl+B to preview.", id="uid-preview")
                yield RichLog(id="uid-log", wrap=True, markup=False, highlight=False, max_lines=500)
        yield TrafficMonitor(id="traffic")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = "Unit ID manager"
        self.query_one("#uid-preview-box").border_title = "Command preview"
        self.query_one("#uid-log", RichLog).border_title = "Result"
        self.reload_profiles(self.profile_name)
        self._fill_devices()
        if self.initial_unit is not None:
            self.query_one("#current_id", Input).value = str(self.initial_unit)
        self.mu_app.refresh_status()
        self.query_one("#current_id", Input).focus()

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < NARROW, "narrow")

    # ------------------------------------------------------------------ data
    def reload_profiles(self, select: str | None = None) -> None:
        entries, problems = self.mu_app.device_profiles.list()
        self.entries = entries
        sel = self.query_one("#profile", Select)
        current = select or (sel.value if isinstance(sel.value, str) else None)
        options = [(("[example] " if e.builtin else "") + e.profile.label(), e.profile.name) for e in entries]
        sel.set_options(options)
        names = [e.profile.name for e in entries]
        if current in names:
            sel.value = current
        elif names:
            sel.value = names[0]
        for p in problems:
            self.mu_app.log_event(f"Device profile skipped: {p}", "warn")
        self._show_profile()

    def _fill_devices(self) -> None:
        options = []
        for r in self.mu_app.scan_results:
            if r.confirmed and r.unit >= 0:
                where = f" @ {r.host}" if r.host else ""
                options.append((f"Unit {r.unit}{where} - {r.status}{' ' + r.device_info if r.device_info else ''}",
                                f"{r.host}|{r.unit}"))
        self.query_one("#device", Select).set_options(options)

    def selected_profile(self) -> DeviceProfile | None:
        value = self.query_one("#profile", Select).value
        for e in self.entries:
            if e.profile.name == value:
                return e.profile
        return None

    def _show_profile(self) -> None:
        p = self.selected_profile()
        box = self.query_one("#uid-profile", Static)
        pw = self.query_one("#password", Input)
        if p is None:
            box.update("No device profile. Create one in Device Profiles (F6).")
            return
        lines = [f"[b]{escape(p.label())}[/b]", escape(p.description)] if p.description else [f"[b]{escape(p.label())}[/b]"]
        lines.append(f"Auth: {escape(AUTH_METHODS.get(p.auth.method, p.auth.method))}")
        lines.append(f"Steps: {len(p.procedure)}; protocol: {p.protocol.upper()}; "
                     f"new ID {p.new_id_min}-{p.new_id_max}")
        if p.requires_power_cycle:
            lines.append("[yellow]Needs a power cycle before the new ID is active.[/yellow]")
        if p.example:
            lines.append("[yellow]Example profile: verify registers/packets with the device manual.[/yellow]")
        if p.notes:
            lines.append(f"[dim]{escape(p.notes)}[/dim]")
        box.update("\n".join(lines))
        if p.uses_password():
            pw.disabled = False
            pw.placeholder = "leave blank to use the stored password" if p.has_password else "required"
        else:
            pw.disabled = True
            pw.placeholder = "not used by this profile"
        if not self.query_one("#current_id", Input).value.strip() and self.initial_unit is None:
            self.query_one("#current_id", Input).value = str(p.default_unit)

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "profile":
            self._show_profile()
        elif event.select.id == "device" and isinstance(event.value, str) and "|" in event.value:
            self.query_one("#current_id", Input).value = event.value.rsplit("|", 1)[1]

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "reveal" and self.last_plan is not None:
            self._render_plan(self.last_plan)

    # ------------------------------------------------------------------ helpers
    def _framing(self) -> str | None:
        cm = self.mu_app.connection
        return cm.modbus.framing if cm.connected and cm.modbus is not None else None

    def _plan(self) -> IdChangePlan | None:
        errors = []
        q = self.query_one
        values = {}
        for key, label in (("current_id", "Current ID"), ("new_id", "New ID")):
            text = q(f"#{key}", Input).value.strip()
            try:
                values[key] = int(text, 10)
            except ValueError:
                errors.append(f"{label}: enter a whole number")
        profile = self.selected_profile()
        if profile is None:
            errors.append("pick a device profile (create one with F6)")
        framing = self._framing()
        if framing is None:
            errors.append("not connected in MODBUS RTU or MODBUS TCP - connect first (F2, then F8)")
        if errors:
            self._preview_error(errors)
            return None
        assert profile is not None and framing is not None
        password = q("#password", Input).value or None
        try:
            plan = build_plan(profile, framing, values["current_id"], values["new_id"], password)
        except PlanError as exc:
            self._preview_error(exc.errors)
            return None
        self.last_plan = plan
        self._render_plan(plan)
        return plan

    def _preview_error(self, errors: list[str]) -> None:
        self.last_plan = None
        self.query_one("#uid-preview", Static).update(
            "[b red]Cannot build the command:[/b red]\n• " + "\n• ".join(escape(e) for e in errors))

    def _duplicate_warnings(self, plan: IdChangePlan) -> list[str]:
        hits = [r for r in self.mu_app.scan_results if r.confirmed and r.unit == plan.new_id]
        if hits:
            return [f"The last scan found a device answering at Unit ID {plan.new_id} "
                    f"({hits[0].host or 'this connection'}) - the new ID may be a DUPLICATE."]
        return []

    def _render_plan(self, plan: IdChangePlan) -> None:
        reveal = self.query_one("#reveal", Checkbox).value
        text = Text()
        for w in plan.warnings + self._duplicate_warnings(plan):
            text.append(f"⚠ {w}\n", style="bold yellow")
        for line in plan.preview_lines(mask=not reveal):
            style = "bold" if line[:2].rstrip(".").isdigit() else ("cyan" if line.lstrip().startswith("TX") else "")
            text.append(line + "\n", style=style)
        if plan.sends_password and not reveal:
            text.append("** = password bytes (hidden). The checksum is calculated with the real password.\n",
                        style="dim")
        self.query_one("#uid-preview", Static).update(text)

    def _log(self, text: str, style: str = "") -> None:
        self.query_one("#uid-log", RichLog).write(Text(text, style=style))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.query_one("#execute", Button).disabled = busy
        self.query_one("#verify", Button).disabled = busy
        self.query_one("#preview", Button).disabled = busy
        self.query_one("#stop", Button).disabled = not busy

    # ------------------------------------------------------------------ actions
    def action_preview(self) -> None:
        if not self.busy:
            self._plan()

    def action_execute(self) -> None:
        if self.busy:
            self.notify("An operation is already running.", severity="warning")
            return
        plan = self._plan()
        if plan is not None:
            self._set_busy(True)
            self.run_worker(self._execute(plan), group="unit-id", exclusive=True)

    async def _execute(self, plan: IdChangePlan) -> None:
        try:
            await self._execute_inner(plan)
        except Exception as exc:  # noqa: BLE001 - never crash the UI
            self._log(f"Aborted: {exc}", "bold red")
            self.mu_app.log_event(f"Unit ID change aborted: {exc}", "error")
        finally:
            self.executor = None
            self._set_busy(False)

    async def _execute_inner(self, plan: IdChangePlan) -> None:
        client = self.mu_app.connection.modbus
        if client is None:
            self._log("Not connected.", "bold red")
            return
        warnings = list(plan.warnings) + self._duplicate_warnings(plan)
        if self.query_one("#check_free", Checkbox).value:
            self._log(f"Checking whether Unit ID {plan.new_id} is free ...")
            probe = await probe_unit(client, plan.new_id, plan.verify, attempts=1)
            if probe.responded:
                warnings.append(f"Unit ID {plan.new_id} ALREADY ANSWERS on this connection - changing to it "
                                "creates a DUPLICATE ID.")
                self._log(f"Unit {plan.new_id} answers: {probe.message}", "bold yellow")
            elif probe.result is not None and probe.result.status == "link-error":
                self._log(f"Link error: {probe.message}", "bold red")
                return
            else:
                self._log(f"Unit {plan.new_id} did not answer - looks free.", "green")
        question = Text()
        question.append(f"Change Unit ID {plan.current_id} → {plan.new_id}\n", style="bold")
        question.append(f"Profile: {plan.profile.label()}\n")
        question.append(f"{sum(1 for s in plan.steps if s.kind != 'delay')} command(s) will be sent. "
                        "This writes to the device configuration.\n")
        for w in warnings:
            question.append(f"⚠ {w}\n", style="bold yellow")
        question.append("\nCheck the command preview. Continue?")
        confirmed = await self.app.push_screen_wait(ConfirmScreen(question, yes_label="Send"))
        if not confirmed:
            self._log("Cancelled - nothing was sent.", "yellow")
            return
        self.mu_app.log_event(f"Unit ID change started: {plan.current_id} -> {plan.new_id} "
                              f"(profile '{plan.profile.name}')", "warn")
        self._log(f"Sending to unit {plan.current_id} ...", "bold")
        self.executor = IdChangeExecutor(client, plan, self._on_step, lambda m: self._log(m, "cyan"))
        outcome = await self.executor.run()
        self._show_outcome(plan, outcome)

    def _on_step(self, s: StepOutcome) -> None:
        line = f"{s.index + 1}. {s.title}: {s.status.upper()} - {s.message}"
        if s.elapsed_ms:
            line += f" ({s.elapsed_ms:.0f} ms"
            line += f", {s.attempts} attempts)" if s.attempts > 1 else ")"
        self._log(line, STEP_STYLE.get(s.status, ""))
        if s.response:
            self._log(f"   RX {s.response}", "dim")
        self.mu_app.log_event(f"ID change step {line}", "ok" if s.ok else "error")

    def _show_outcome(self, plan: IdChangePlan, outcome: IdChangeOutcome) -> None:
        self._log(f" {outcome.state.upper()} ", STATE_STYLE.get(outcome.state, "bold"))
        self._log(outcome.message, "bold green" if outcome.success else "bold")
        for note in outcome.notes:
            self._log(f"⚠ {note}", "yellow")
        level = "ok" if outcome.success else ("warn" if outcome.state == "unverified" else "error")
        self.mu_app.log_event(f"Unit ID change {plan.current_id} -> {plan.new_id}: {outcome.state} - "
                              f"{outcome.message}", level)
        for note in outcome.notes:
            self.mu_app.log_event(f"Unit ID change note: {note}", "warn")
        if outcome.success:
            self.query_one("#current_id", Input).value = str(plan.new_id)
            self.query_one("#new_id", Input).value = ""
            self.notify(f"Unit ID changed to {plan.new_id} (verified).", timeout=8)

    def action_verify(self) -> None:
        if self.busy:
            return
        plan = self.last_plan or self._plan()
        client = self.mu_app.connection.modbus
        if plan is None or client is None:
            if client is None:
                self._log("Not connected.", "bold red")
            return
        self._set_busy(True)
        self.run_worker(self._verify(plan), group="unit-id", exclusive=True)

    async def _verify(self, plan: IdChangePlan) -> None:
        try:
            client = self.mu_app.connection.modbus
            assert client is not None
            executor = IdChangeExecutor(client, plan, None, lambda m: self._log(m, "cyan"))
            outcome = await executor.verify(wait=False)
            self._show_outcome(plan, outcome)
        except Exception as exc:  # noqa: BLE001
            self._log(f"Verify failed: {exc}", "bold red")
        finally:
            self._set_busy(False)

    def action_stop(self) -> None:
        if self.executor is not None:
            self.executor.stop()
            self._log("Stopping before the next step (a packet already sent cannot be recalled) ...", "yellow")

    def action_back(self) -> None:
        if self.executor is not None:
            self.executor.stop()
        self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"preview": self.action_preview, "execute": self.action_execute, "stop": self.action_stop,
                   "verify": self.action_verify, "back": self.action_back}.get(event.button.id or "")
        if handler:
            handler()
