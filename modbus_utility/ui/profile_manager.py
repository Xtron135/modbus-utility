"""Device profile library (F6): browse, search, create, edit, duplicate, delete, import, export."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from rich.markup import escape
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    Select,
    Static,
    TextArea,
)

from ..config.device_profiles import (
    AUTH_METHODS,
    EXPECTS,
    PROTOCOLS,
    STEP_TYPES,
    AuthConfig,
    DeviceProfile,
    ProcedureStep,
    ProfileEntry,
    ProfileError,
    SerialDefaults,
    VerifyConfig,
    profile_from_dict,
)
from ..config.settings import BAUD_RATES, PARITIES
from ..core.checksum import CHECKSUMS
from ..core.command_builder import PASSWORD_ENCODINGS, PASSWORD_TRANSFORMS, PasswordSpec
from ..core.device_id_manager import PlanError, build_plan
from .widgets import ConfirmScreen, ConnectionStatus

if TYPE_CHECKING:
    from .app import ModbusUtilityApp

NARROW = 110


def profile_details(entry: ProfileEntry | None) -> Text:
    """Readable summary of a profile (password value never shown)."""
    text = Text()
    if entry is None:
        text.append("No profile selected.", style="dim")
        return text
    p = entry.profile
    text.append(f"{p.name}\n", style="bold")
    if p.manufacturer or p.model:
        text.append(f"{p.manufacturer} {p.model}".strip() + "\n")
    text.append(("Shipped example (read-only - duplicate it to edit)" if entry.builtin else f"File: {entry.path}")
                + "\n", style="dim")
    if p.description:
        text.append(p.description + "\n")
    s = p.serial
    stop = int(s.stopbits) if float(s.stopbits).is_integer() else s.stopbits
    text.append(f"\nProtocol: {PROTOCOLS[p.protocol]}\nSerial defaults: {s.baudrate} {s.bytesize}{s.parity}{stop}\n"
                f"Default Unit ID: {p.default_unit}   allowed new IDs: {p.new_id_min}-{p.new_id_max}\n"
                f"Timeout {p.timeout_ms} ms, retries {p.retries}, default checksum {p.checksum}\n")
    pw = p.auth.password
    text.append(f"Auth: {AUTH_METHODS[p.auth.method]}\n")
    if p.auth.method != "none":
        text.append(f"  password: {pw.encoding}, length {pw.length or 'natural'}, byte order {pw.byte_order}, "
                    f"transform {pw.transform}; value {'STORED (hidden)' if p.has_password else 'not stored'}\n")
    if p.parameters:
        text.append("Parameters: " + ", ".join(f"{k}={v}" for k, v in p.parameters.items()) + "\n")
    text.append("\nProcedure:\n", style="bold")
    for i, st in enumerate(p.procedure):
        if st.type == "delay":
            body = f"wait {st.delay_ms} ms"
        elif st.type == "modbus_write":
            body = f"FC{st.function:02d} register {st.register} = {st.values}"
        elif st.type == "read":
            body = f"read FC{st.function:02d} register {st.register} x{st.count}" + (
                f" expect {st.values}" if st.values else "")
        else:
            body = f"{'PDU' if st.frame == 'modbus' else 'packet'} {st.template}"
        target = "" if st.type == "delay" else f" -> {st.target}"
        text.append(f"  {i + 1}. {st.title(i)}{target}: {body}\n")
    v = p.verify
    text.append("Verify: " + (f"FC{v.function:02d} register {v.register} x{v.count} on the new ID after {v.delay_ms} ms"
                               + (f", expect {v.expect_values}" if v.expect_values else "") if v.enabled else "disabled")
                + "\n")
    if p.requires_power_cycle:
        text.append("Needs a power cycle before the new ID is active.\n", style="yellow")
    for w in entry.warnings:
        text.append(f"⚠ {w}\n", style="yellow")
    if p.notes:
        text.append(f"\nNotes:\n{p.notes}\n", style="dim")
    return text


# ---------------------------------------------------------------------------- path prompt
class PathPromptScreen(ModalScreen["tuple[Path, bool] | None"]):
    """Ask for a file path (import) or a target path + password choice (export)."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    PathPromptScreen { align: center middle; }
    PathPromptScreen > Vertical {
        width: 90%; max-width: 100; height: auto; border: thick $primary; background: $surface; padding: 1 2;
    }
    PathPromptScreen Horizontal { height: auto; margin-top: 1; }
    PathPromptScreen Button { margin-right: 1; }
    #prompt-warning { color: $warning; height: auto; }
    """

    def __init__(self, title: str, default: str, export: bool, has_password: bool = False) -> None:
        super().__init__()
        self.title_text = title
        self.default = default
        self.export = export
        self.has_password = has_password

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(f"[b]{escape(self.title_text)}[/b]")
            yield Input(self.default, id="path", placeholder="file or folder path")
            if self.export:
                yield Checkbox("Include the stored password (plain text in the exported file)", False,
                               id="include_pw", disabled=not self.has_password)
                yield Static("" if self.has_password else "This profile has no stored password.",
                             id="prompt-warning")
            with Horizontal():
                yield Button("OK", id="ok", variant="primary")
                yield Button("Cancel (Esc)", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#path", Input).focus()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        self.query_one("#prompt-warning", Static).update(
            "⚠ The password will be readable by anyone who gets this file. Share it only over trusted channels."
            if event.value else "")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._ok()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._ok()
        else:
            self.dismiss(None)

    def _ok(self) -> None:
        text = self.query_one("#path", Input).value.strip()
        if not text:
            self.query_one("#path", Input).focus()
            return
        include = bool(self.export and self.query_one("#include_pw", Checkbox).value)
        self.dismiss((Path(text).expanduser(), include))

    def action_cancel(self) -> None:
        self.dismiss(None)


class NamePromptScreen(ModalScreen["str | None"]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    NamePromptScreen { align: center middle; }
    NamePromptScreen > Vertical { width: 70; height: auto; border: thick $primary; background: $surface; padding: 1 2; }
    """

    def __init__(self, title: str, default: str) -> None:
        super().__init__()
        self.title_text, self.default = title, default

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(f"[b]{escape(self.title_text)}[/b]")
            yield Input(self.default, id="name", max_length=64)

    def on_mount(self) -> None:
        self.query_one("#name", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


# ---------------------------------------------------------------------------- library
class ProfileManagerScreen(Screen[None]):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("ctrl+n", "new", "New", priority=True),
        Binding("ctrl+e", "edit", "Edit", priority=True),
        Binding("ctrl+d", "duplicate", "Duplicate", priority=True),
        Binding("ctrl+o", "import", "Import", priority=True),
        Binding("ctrl+w", "export", "Export", priority=True),
        Binding("ctrl+u", "use", "Use for ID change", priority=True),
        Binding("delete", "delete", "Delete"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.entries: list[ProfileEntry] = []
        self.shown: list[ProfileEntry] = []

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        yield Header()
        yield ConnectionStatus(id="status")
        with Horizontal(id="pm-top"):
            yield Label("Search")
            yield Input(placeholder="name, manufacturer or model", id="search")
        with Horizontal(id="pm-body"):
            with Vertical(id="pm-left"):
                yield DataTable(id="pm-table", cursor_type="row", zebra_stripes=True)
                with Horizontal(classes="button-row"):
                    yield Button("New (Ctrl+N)", id="new", variant="success")
                    yield Button("Edit (Ctrl+E)", id="edit", variant="primary")
                    yield Button("Duplicate (Ctrl+D)", id="duplicate")
                    yield Button("Delete (Del)", id="delete", variant="error")
                with Horizontal(classes="button-row"):
                    yield Button("Import (Ctrl+O)", id="import")
                    yield Button("Export (Ctrl+W)", id="export")
                    yield Button("Use for ID change (Ctrl+U)", id="use", variant="warning")
                    yield Button("Back (Esc)", id="back")
                yield Static("", id="pm-message")
            with VerticalScroll(id="pm-details-box"):
                yield Static("", id="pm-details")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = "Device profiles"
        table = self.query_one("#pm-table", DataTable)
        table.add_columns("Name", "Manufacturer", "Model", "Auth", "Steps", "Source")
        self.query_one("#pm-details-box").border_title = "Details"
        self.reload()
        table.focus()

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < NARROW, "narrow")

    # ------------------------------------------------------------------ data
    def reload(self, select: str | None = None) -> None:
        self.entries, problems = self.mu_app.device_profiles.list()
        for p in problems:
            self.mu_app.log_event(f"Device profile skipped: {p}", "warn")
        if problems:
            self._message(f"{len(problems)} invalid profile file(s) skipped - see the event log.", "warn")
        self._fill(select)

    def _fill(self, select: str | None = None) -> None:
        term = self.query_one("#search", Input).value.strip().casefold()
        self.shown = [e for e in self.entries if not term or term in
                        " ".join((e.profile.name, e.profile.manufacturer, e.profile.model)).casefold()]
        table = self.query_one("#pm-table", DataTable)
        table.clear()
        for e in self.shown:
            p = e.profile
            table.add_row(p.name, p.manufacturer, p.model, p.auth.method, str(len(p.procedure)),
                          Text("example", style="yellow") if e.builtin else Text("user", style="green"))
        if select is not None:
            for i, e in enumerate(self.shown):
                if e.profile.name.casefold() == select.casefold():
                    table.move_cursor(row=i)
        self._show_details()

    def selected(self) -> ProfileEntry | None:
        table = self.query_one("#pm-table", DataTable)
        if not self.shown or not 0 <= table.cursor_row < len(self.shown):
            return None
        return self.shown[table.cursor_row]

    def _show_details(self) -> None:
        self.query_one("#pm-details", Static).update(profile_details(self.selected()))

    def _message(self, text: str, level: str = "info") -> None:
        msg = self.query_one("#pm-message", Static)
        msg.set_classes(f"msg-{level}" if level != "info" else "")
        msg.update(escape(text))

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search":
            self._fill()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._show_details()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_edit()

    # ------------------------------------------------------------------ actions
    def action_new(self) -> None:
        profile = DeviceProfile(name="New profile", procedure=[
            ProcedureStep(type="modbus_write", name="Write new Unit ID", function=6, register=0,
                          values="[NEW_ID:u16]")])
        self.app.push_screen(ProfileEditorScreen(profile, None, builtin=False), self._after_edit)

    def action_edit(self) -> None:
        entry = self.selected()
        if entry is None:
            return
        self.app.push_screen(ProfileEditorScreen(entry.profile.copy(), entry.profile.name, entry.builtin),
                             self._after_edit)

    def _after_edit(self, name: str | None) -> None:
        if name:
            self.reload(select=name)
            self._message(f"Saved '{name}'.", "ok")

    def action_duplicate(self) -> None:
        entry = self.selected()
        if entry is None:
            return
        original = entry.profile.name

        def done(new_name: str | None) -> None:
            if not new_name:
                return
            try:
                self.mu_app.device_profiles.duplicate(original, new_name)
            except (OSError, ProfileError) as exc:
                self._message(f"Duplicate failed: {exc}", "error")
                return
            self.mu_app.log_event(f"Device profile '{original}' duplicated as '{new_name}'", "ok")
            self.reload(select=new_name)
            self._message(f"Created '{new_name}'.", "ok")

        self.app.push_screen(NamePromptScreen("Name for the copy", f"{original} copy"[:64]), done)

    def action_delete(self) -> None:
        entry = self.selected()
        if entry is None:
            return
        if entry.builtin:
            self._message("Shipped examples cannot be deleted (they are part of the program).", "warn")
            return
        name = entry.profile.name

        def done(yes: bool | None) -> None:
            if not yes:
                return
            try:
                self.mu_app.device_profiles.delete(name)
            except OSError as exc:
                self._message(f"Delete failed: {exc}", "error")
                return
            self.mu_app.log_event(f"Device profile '{name}' deleted", "warn")
            self.reload()
            self._message(f"Deleted '{name}'.", "ok")

        self.app.push_screen(ConfirmScreen(f"Delete device profile '{name}'?\n{entry.path}", yes_label="Delete"), done)

    def action_import(self) -> None:
        def done(result) -> None:
            if result is None:
                return
            path, _ = result
            self._import(path, overwrite=False)

        self.app.push_screen(PathPromptScreen("Import profile from a .txt file", str(Path.home()) + "/",
                                              export=False), done)

    def _import(self, path: Path, overwrite: bool) -> None:
        store = self.mu_app.device_profiles
        try:
            profile, warnings = store.import_file(path, overwrite=overwrite)
        except FileExistsError as exc:
            def again(yes: bool | None) -> None:
                if yes:
                    self._import(path, overwrite=True)
            if "already exists" in str(exc) and not overwrite:
                entry = None
                try:
                    from ..config.device_profiles import load_profile_file

                    entry = store.find(load_profile_file(path)[0].name)
                except ProfileError:
                    pass
                if entry is not None and not entry.builtin:
                    self.app.push_screen(ConfirmScreen(f"{exc}. Replace it?", yes_label="Replace"), again)
                    return
            self._message(f"Import failed: {exc}", "error")
            return
        except ProfileError as exc:
            self._message("Import rejected (invalid profile):\n• " + "\n• ".join(exc.errors[:12]), "error")
            self.mu_app.log_event(f"Profile import rejected: {path}: {exc}", "error")
            return
        self.mu_app.log_event(f"Device profile '{profile.name}' imported from {path}", "ok")
        for w in warnings:
            self.mu_app.log_event(f"Profile '{profile.name}': {w}", "warn")
        self.reload(select=profile.name)
        self._message(f"Imported '{profile.name}'" + (f" ({len(warnings)} warning(s))" if warnings else "."), "ok")

    def action_export(self) -> None:
        entry = self.selected()
        if entry is None:
            return
        profile = entry.profile

        def done(result) -> None:
            if result is None:
                return
            path, include_pw = result
            self._export(profile, path, include_pw, overwrite=False)

        self.app.push_screen(PathPromptScreen(f"Export '{profile.name}' to (file or folder)",
                                              str(Path.home()) + "/", export=True,
                                              has_password=profile.has_password), done)

    def _export(self, profile: DeviceProfile, path: Path, include_pw: bool, overwrite: bool) -> None:
        from ..config.device_profiles import DeviceProfileStore

        try:
            written = DeviceProfileStore.export(profile, path, include_password=include_pw, overwrite=overwrite)
        except FileExistsError as exc:
            def again(yes: bool | None) -> None:
                if yes:
                    self._export(profile, path, include_pw, overwrite=True)
            self.app.push_screen(ConfirmScreen(f"{exc}. Overwrite?", yes_label="Overwrite"), again)
            return
        except OSError as exc:
            self._message(f"Export failed: {exc}", "error")
            return
        note = " INCLUDING the password" if include_pw and profile.has_password else \
            (" (password excluded)" if profile.has_password else "")
        self.mu_app.log_event(f"Device profile '{profile.name}' exported to {written}{note}",
                              "warn" if include_pw else "ok")
        self._message(f"Exported to {written}{note}.", "warn" if include_pw and profile.has_password else "ok")

    def action_use(self) -> None:
        entry = self.selected()
        if entry is None:
            return
        from .unit_id import UnitIdScreen

        self.app.push_screen(UnitIdScreen(None, profile_name=entry.profile.name))

    def action_back(self) -> None:
        self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"new": self.action_new, "edit": self.action_edit, "duplicate": self.action_duplicate,
                   "delete": self.action_delete, "import": self.action_import, "export": self.action_export,
                   "use": self.action_use, "back": self.action_back}.get(event.button.id or "")
        if handler:
            handler()


# ---------------------------------------------------------------------------- editor
STEP_SAMPLES = {
    "modbus_write": {"type": "modbus_write", "name": "Write new Unit ID", "target": "current", "function": 6,
                     "register": 0, "values": "[NEW_ID:u16]"},
    "raw": {"type": "raw", "name": "Vendor command", "target": "current", "frame": "none",
            "template": "[CURRENT_ID] 41 [PASSWORD] [NEW_ID] [CRC16]", "expect": "pattern",
            "pattern": "?? 41 00 ...", "check_crc": True},
    "read": {"type": "read", "name": "Read back", "target": "new", "function": 3, "register": 0, "count": 1,
             "values": "[NEW_ID:u16]"},
    "delay": {"type": "delay", "name": "Wait for save", "delay_ms": 500},
}
STEP_HELP = (
    "Steps (JSON list). Fields: type (" + ", ".join(STEP_TYPES) + "), name, target (current|new|broadcast|ID), "
    "function, register, count, values (write data / expected read data template), template + frame (none|modbus) "
    "for raw, expect (" + ", ".join(EXPECTS) + "), pattern, check_crc, timeout_ms, retries, delay_ms."
)


def _opts(mapping: dict[str, str]) -> list[tuple[str, str]]:
    return [(f"{k} - {v}", k) for k, v in mapping.items()]


class ProfileEditorScreen(Screen["str | None"]):
    """Edit one profile. Dismisses with the saved profile name (or None)."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "save", "Save", priority=True),
        Binding("ctrl+b", "test", "Test build", priority=True),
    ]

    def __init__(self, profile: DeviceProfile, old_name: str | None, builtin: bool) -> None:
        super().__init__()
        self.profile = profile
        self.old_name = None if builtin else old_name
        self.builtin = builtin

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        p = self.profile
        pw = p.auth.password
        v = p.verify
        yield Header()
        with VerticalScroll(id="pe-form"):
            title = "Edit device profile" if self.old_name else "New device profile"
            if self.builtin:
                title = "Edit a copy of a shipped example (saved to your profile folder)"
            yield Static(f"[b]{title}[/b]", classes="page-title")
            yield Static("[b]Device[/b]", classes="section-title")
            yield self._row("Name", Input(p.name, id="name", max_length=64))
            yield self._row("Manufacturer", Input(p.manufacturer, id="manufacturer", max_length=80))
            yield self._row("Model", Input(p.model, id="model", max_length=80))
            yield self._row("Description", Input(p.description, id="description"))
            yield self._row("Protocol", Select(_opts(PROTOCOLS), value=p.protocol, allow_blank=False, id="protocol"))
            yield self._row("Default Unit ID", Input(str(p.default_unit), type="integer", id="default_unit"))
            yield self._row("New ID min / max", Input(str(p.new_id_min), type="integer", id="new_id_min"),
                            Input(str(p.new_id_max), type="integer", id="new_id_max"))
            yield Static("[b]Default serial settings[/b]", classes="section-title")
            bauds = sorted(set(BAUD_RATES) | {p.serial.baudrate})
            yield self._row("Baud rate", Select([(str(b), b) for b in bauds], value=p.serial.baudrate,
                                                allow_blank=False, id="baudrate"))
            yield self._row("Data/parity/stop",
                            Select([(str(b), b) for b in (5, 6, 7, 8)], value=p.serial.bytesize, allow_blank=False,
                                   id="bytesize"),
                            Select([(f"{k} {v_}", k) for k, v_ in PARITIES.items()], value=p.serial.parity,
                                   allow_blank=False, id="parity"),
                            Select([("1", 1.0), ("1.5", 1.5), ("2", 2.0)], value=p.serial.stopbits,
                                   allow_blank=False, id="stopbits"))
            yield Static("[b]Authentication / password[/b]", classes="section-title")
            yield self._row("Method", Select(_opts(AUTH_METHODS), value=p.auth.method, allow_blank=False, id="auth"))
            yield Checkbox("Password required", p.auth.password_required, id="password_required")
            yield self._row("Encoding", Select(_opts(PASSWORD_ENCODINGS), value=pw.encoding, allow_blank=False,
                                               id="pw_encoding"))
            yield self._row("Length (bytes)", Input(str(pw.length), type="integer", id="pw_length",
                                                    placeholder="0 = natural length"))
            yield self._row("Pad byte (hex)", Input(f"{pw.pad_byte:02X}", id="pw_pad", max_length=2),
                            Select([("pad right", "right"), ("pad left", "left")], value=pw.pad_side,
                                   allow_blank=False, id="pw_pad_side"))
            yield self._row("Byte order", Select([("big - as written", "big"), ("little - reversed", "little")],
                                                 value=pw.byte_order, allow_blank=False, id="pw_order"))
            yield self._row("Transform", Select(_opts(PASSWORD_TRANSFORMS), value=pw.transform, allow_blank=False,
                                                id="pw_transform"),
                            Input(f"{pw.xor_key:02X}", id="pw_xor", max_length=2, placeholder="XOR key"))
            yield self._row("Stored password", Input(pw.value, password=True, id="pw_value",
                                                     placeholder="blank = ask when changing an ID"))
            yield Static("A stored password is kept in plain text in the profile file in your data folder. "
                         "Exports leave it out unless you choose otherwise.", classes="dim hint")
            yield Static("[b]Commands[/b]", classes="section-title")
            yield self._row("Default checksum", Select([(f"{k} - {d}", k) for k, (_, d) in CHECKSUMS.items()],
                                                       value=p.checksum, allow_blank=False, id="checksum"))
            yield self._row("Timeout / retries", Input(str(p.timeout_ms), type="integer", id="timeout_ms"),
                            Input(str(p.retries), type="integer", id="retries"))
            yield self._row("Parameters", Input(", ".join(f"{k}={v_}" for k, v_ in p.parameters.items()),
                                                id="parameters", placeholder="name=value, e.g. save_cmd=165"))
            yield Static(escape(STEP_HELP), classes="dim hint")
            with Horizontal(classes="button-row"):
                yield Label("Add step: ")
                for kind in STEP_SAMPLES:
                    yield Button(kind, id=f"add-{kind}")
            yield TextArea(json.dumps([asdict(s) for s in p.procedure], indent=2), id="procedure",
                           show_line_numbers=True, soft_wrap=False, tab_behavior="indent")
            yield Static("[b]Verification on the new ID[/b]", classes="section-title")
            yield Checkbox("Verify after the change", v.enabled, id="verify_enabled")
            yield self._row("Read", Select([("03 Holding", 3), ("04 Input", 4)], value=v.function, allow_blank=False,
                                           id="verify_function"),
                            Input(str(v.register), type="integer", id="verify_register", placeholder="register"),
                            Input(str(v.count), type="integer", id="verify_count", placeholder="count"))
            yield self._row("Delay / attempts", Input(str(v.delay_ms), type="integer", id="verify_delay"),
                            Input(str(v.attempts), type="integer", id="verify_attempts"))
            yield self._row("Expect data", Input(v.expect_values, id="verify_expect",
                                                 placeholder="optional, e.g. [NEW_ID:u16]"))
            yield Checkbox("Also check whether the old ID still answers", v.check_old_id, id="verify_old")
            yield Checkbox("Device needs a power cycle before the new ID is active", p.requires_power_cycle,
                           id="power_cycle")
            yield Static("[b]Notes / instructions[/b]", classes="section-title")
            yield TextArea(p.notes, id="notes")
            yield Static("[b]Test build[/b] (nothing is sent)", classes="section-title")
            yield self._row("Current / new ID", Input("1", type="integer", id="test_current"),
                            Input("2", type="integer", id="test_new"))
            yield self._row("Framing", Select([("RTU", "rtu"), ("TCP", "tcp")], value="rtu", allow_blank=False,
                                              id="test_framing"),
                            Input("", password=True, id="test_password", placeholder="test password"))
            yield Static("", id="pe-message")
            with Horizontal(classes="button-row"):
                yield Button("Save (Ctrl+S)", id="save", variant="success")
                yield Button("Test build (Ctrl+B)", id="test", variant="primary")
                yield Button("Cancel (Esc)", id="cancel")
        yield Footer()

    @staticmethod
    def _row(label: str, *widgets) -> Horizontal:
        return Horizontal(Label(label), *widgets, classes="pe-row")

    def on_mount(self) -> None:
        self.sub_title = "Device profile editor"
        self.query_one("#name", Input).focus()

    # ------------------------------------------------------------------ form -> profile
    def read_form(self) -> DeviceProfile:
        """Build a profile from the form. Raises ProfileError with every problem found."""
        q = self.query_one
        errors: list[str] = []

        def num(widget_id: str, label: str) -> int:
            text = q(f"#{widget_id}", Input).value.strip()
            try:
                return int(text, 10)
            except ValueError:
                errors.append(f"{label}: '{text}' is not a whole number")
                return 0

        def hex_byte(widget_id: str, label: str) -> int:
            text = q(f"#{widget_id}", Input).value.strip() or "00"
            try:
                value = int(text, 16)
            except ValueError:
                value = -1
            if not 0 <= value <= 255:
                errors.append(f"{label}: '{text}' is not a HEX byte 00-FF")
                return 0
            return value

        params: dict[str, int] = {}
        for part in [x.strip() for x in q("#parameters", Input).value.split(",") if x.strip()]:
            key, sep, value = part.partition("=")
            try:
                params[key.strip()] = int(value.strip(), 0)
            except ValueError:
                errors.append(f"parameter '{part}': use name=number (decimal or 0x..)")
            if not sep:
                errors.append(f"parameter '{part}': missing '='")
        try:
            steps_raw = json.loads(q("#procedure", TextArea).text or "[]")
        except json.JSONDecodeError as exc:
            errors.append(f"steps: invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}")
            steps_raw = []
        data = {
            "format": "modbus-utility/device-profile", "version": 1,
            "name": q("#name", Input).value.strip(),
            "manufacturer": q("#manufacturer", Input).value.strip(),
            "model": q("#model", Input).value.strip(),
            "description": q("#description", Input).value.strip(),
            "protocol": q("#protocol", Select).value,
            "serial": asdict(SerialDefaults(baudrate=q("#baudrate", Select).value, bytesize=q("#bytesize", Select).value,
                                            parity=q("#parity", Select).value,
                                            stopbits=float(q("#stopbits", Select).value))),
            "default_unit": num("default_unit", "Default Unit ID"),
            "new_id_min": num("new_id_min", "New ID min"),
            "new_id_max": num("new_id_max", "New ID max"),
            "auth": asdict(AuthConfig(
                method=q("#auth", Select).value,
                password_required=q("#password_required", Checkbox).value,
                password=PasswordSpec(encoding=q("#pw_encoding", Select).value, length=num("pw_length", "Length"),
                                      pad_byte=hex_byte("pw_pad", "Pad byte"), pad_side=q("#pw_pad_side", Select).value,
                                      byte_order=q("#pw_order", Select).value,
                                      transform=q("#pw_transform", Select).value,
                                      xor_key=hex_byte("pw_xor", "XOR key"),
                                      value=q("#pw_value", Input).value))),
            "checksum": q("#checksum", Select).value,
            "timeout_ms": num("timeout_ms", "Timeout"),
            "retries": num("retries", "Retries"),
            "parameters": params,
            "procedure": steps_raw,
            "verify": asdict(VerifyConfig(enabled=q("#verify_enabled", Checkbox).value,
                                          function=q("#verify_function", Select).value,
                                          register=num("verify_register", "Verify register"),
                                          count=num("verify_count", "Verify count"),
                                          delay_ms=num("verify_delay", "Verify delay"),
                                          attempts=num("verify_attempts", "Verify attempts"),
                                          expect_values=q("#verify_expect", Input).value.strip(),
                                          check_old_id=q("#verify_old", Checkbox).value)),
            "requires_power_cycle": q("#power_cycle", Checkbox).value,
            "notes": q("#notes", TextArea).text.strip(),
            "example": False,
        }
        if errors:
            raise ProfileError(errors)
        profile, _ = profile_from_dict(data, "profile")
        return profile

    def _message(self, text: str | Text, level: str = "info") -> None:
        msg = self.query_one("#pe-message", Static)
        msg.set_classes(f"msg-{level}" if level != "info" else "")
        msg.update(text if isinstance(text, Text) else escape(text))

    # ------------------------------------------------------------------ actions
    def action_save(self) -> None:
        try:
            profile = self.read_form()
        except ProfileError as exc:
            self._message("Not saved:\n• " + "\n• ".join(exc.errors[:15]), "error")
            return
        store = self.mu_app.device_profiles
        existing = store.find(profile.name)
        renamed_onto_other = (existing is not None and not existing.builtin and
                              (self.old_name is None or existing.profile.name.casefold() != self.old_name.casefold()))

        def write(overwrite: bool) -> None:
            try:
                store.save(profile, overwrite=overwrite, old_name=self.old_name)
            except FileExistsError as exc:
                self._message(f"Not saved: {exc}", "error")
                return
            except (OSError, ProfileError) as exc:
                self._message(f"Not saved: {exc}", "error")
                return
            self.mu_app.log_event(f"Device profile '{profile.name}' saved", "ok")
            self.dismiss(profile.name)

        if renamed_onto_other:
            self.app.push_screen(ConfirmScreen(f"A profile named '{profile.name}' already exists. Replace it?",
                                               yes_label="Replace"), lambda yes: write(True) if yes else None)
            return
        write(overwrite=self.old_name is not None or (existing is not None and existing.builtin))

    def action_test(self) -> None:
        try:
            profile = self.read_form()
        except ProfileError as exc:
            self._message("Invalid profile:\n• " + "\n• ".join(exc.errors[:15]), "error")
            return
        q = self.query_one
        try:
            current = int(q("#test_current", Input).value.strip())
            new = int(q("#test_new", Input).value.strip())
        except ValueError:
            self._message("Test build: enter whole numbers for the IDs.", "error")
            return
        try:
            plan = build_plan(profile, str(q("#test_framing", Select).value), current, new,
                              q("#test_password", Input).value or None)
        except PlanError as exc:
            self._message("Test build failed:\n• " + "\n• ".join(exc.errors), "error")
            return
        text = Text("Profile is valid. Packets for this test:\n", style="green")
        for line in plan.preview_lines(mask=True):
            text.append(line + "\n")
        self._message(text)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("add-"):
            area = self.query_one("#procedure", TextArea)
            try:
                steps = json.loads(area.text or "[]")
                if not isinstance(steps, list):
                    raise ValueError
            except (json.JSONDecodeError, ValueError):
                self._message("Fix the step JSON first (it must be a list).", "error")
                return
            steps.append(dict(STEP_SAMPLES[bid[4:]]))
            area.text = json.dumps(steps, indent=2)
            return
        handler = {"save": self.action_save, "test": self.action_test, "cancel": self.action_cancel}.get(bid)
        if handler:
            handler()
