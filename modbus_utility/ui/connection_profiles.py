"""Connection profile manager screen: save, load and delete named connection settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList, Static
from textual.widgets.option_list import Option

from ..config.connection_profiles import ConnectionProfile, ProfileError
from ..config.settings import ConnectionSettings
from ..core.modes import CommunicationMode
from .widgets import ConfirmScreen

if TYPE_CHECKING:
    from .app import ModbusUtilityApp


class ConnectionProfilesScreen(ModalScreen[None]):
    BINDINGS = [
        Binding("escape", "close", "Close"),
        Binding("delete", "delete", "Delete"),
    ]
    DEFAULT_CSS = """
    ConnectionProfilesScreen { align: center middle; }
    ConnectionProfilesScreen > Vertical {
        width: 96%; max-width: 110; height: 90%; border: thick $primary; background: $surface; padding: 0 1;
    }
    #profile-list { height: 1fr; border: round $primary-darken-1; }
    #profile-buttons, #save-row { height: auto; margin-top: 1; }
    #profile-buttons Button, #save-row Button { margin-right: 1; }
    #save-row Label { padding: 1 1 0 0; }
    #save-name { width: 1fr; }
    #profile-message { height: auto; min-height: 1; }
    """

    def __init__(self, mode: CommunicationMode, current: ConnectionSettings | None) -> None:
        super().__init__()
        self.mode = mode
        self.current = current
        self.profiles: list[ConnectionProfile] = []

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("[b]Connection profiles[/b] - named connection settings for any mode", classes="page-title")
            yield OptionList(id="profile-list")
            with Horizontal(id="profile-buttons"):
                yield Button("Load (Enter)", id="load", variant="primary")
                yield Button("Delete (Del)", id="delete", variant="error")
                yield Button("Close (Esc)", id="close")
            with Horizontal(id="save-row"):
                yield Label("Save current form as")
                yield Input(placeholder="profile name, e.g. Plant A - line 2", id="save-name", max_length=64)
                yield Button("Save profile", id="save", variant="success")
            yield Static("", id="profile-message")

    def on_mount(self) -> None:
        self.reload()
        if self.current is None:
            self.query_one("#save", Button).disabled = True
            self._message("The configuration form has errors - fix them to save it as a profile.", "warn")
        self.query_one("#profile-list", OptionList).focus()

    # ------------------------------------------------------------------ helpers
    def _message(self, text: str, level: str) -> None:
        msg = self.query_one("#profile-message", Static)
        msg.set_classes(f"msg-{level}")
        msg.update(escape(text))

    def reload(self, select: str | None = None) -> None:
        profiles, problems = self.mu_app.profiles.list()
        self.profiles = profiles
        options = self.query_one("#profile-list", OptionList)
        options.clear_options()
        if not profiles:
            options.add_option(Option("(no saved profiles yet)", id="__none__", disabled=True))
        for i, p in enumerate(profiles):
            options.add_option(Option(f"{p.name:<28.28}  {p.mode.title:<24}  {p.settings.summary()}", id=str(i)))
            if select and p.name == select:
                options.highlighted = i
        if profiles and options.highlighted is None:
            options.highlighted = 0
        for problem in problems:
            self.mu_app.log_event(f"Connection profile skipped: {problem}", "warn")
        if problems:
            self._message(f"{len(problems)} unreadable profile file(s) skipped - see event log.", "warn")

    def selected(self) -> ConnectionProfile | None:
        options = self.query_one("#profile-list", OptionList)
        if options.highlighted is None or not self.profiles:
            return None
        return self.profiles[options.highlighted]

    # ------------------------------------------------------------------ actions
    def action_close(self) -> None:
        self.dismiss(None)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.action_load()

    def action_load(self) -> None:
        profile = self.selected()
        if profile is None:
            self._message("Nothing selected.", "warn")
            return
        try:
            self.mu_app.save_mode_settings(profile.mode, profile.settings)
        except (OSError, ValueError) as exc:
            self._message(f"Cannot load: {exc}", "error")
            return
        self.mu_app.log_event(f"Loaded connection profile '{profile.name}' ({profile.summary()})", "ok")
        if self.mu_app.connection.connected:
            self.mu_app.notify("Profile loaded into the form. The current connection is unchanged "
                               "until you connect again (F8).", timeout=6)
        self.dismiss(None)
        self.mu_app.open_configuration(profile.mode)

    def action_delete(self) -> None:
        profile = self.selected()
        if profile is None:
            return

        def done(confirmed: bool | None) -> None:
            if not confirmed:
                return
            try:
                self.mu_app.profiles.delete(profile.name)
            except (ProfileError, OSError) as exc:
                self._message(str(exc), "error")
                return
            self.mu_app.log_event(f"Deleted connection profile '{profile.name}'", "warn")
            self._message(f"Deleted '{profile.name}'.", "ok")
            self.reload()

        self.app.push_screen(ConfirmScreen(f"Delete connection profile '{escape(profile.name)}'?\n"
                                           "This cannot be undone.", "Delete"), done)

    def action_save(self) -> None:
        if self.current is None:
            return
        name = self.query_one("#save-name", Input).value
        profile = ConnectionProfile(name=name, mode=self.mode, settings=self.current)

        def write(overwrite: bool) -> None:
            try:
                self.mu_app.profiles.save(profile, overwrite=overwrite)
            except (ProfileError, OSError) as exc:
                self._message(str(exc), "error")
                return
            self.mu_app.log_event(f"Saved connection profile '{profile.name}' ({profile.summary()})", "ok")
            self._message(f"Saved '{profile.name}'.", "ok")
            self.reload(select=profile.name)

        try:
            exists = self.mu_app.profiles.exists(name)
        except ProfileError as exc:
            self._message(str(exc), "error")
            return
        if exists:
            self.app.push_screen(
                ConfirmScreen(f"A profile named '{escape(name.strip())}' (or a similar file name) exists.\n"
                              "Overwrite it?", "Overwrite"),
                lambda ok: write(True) if ok else None,
            )
        else:
            write(False)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "save-name":
            self.action_save()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"load": self.action_load, "delete": self.action_delete,
                   "close": self.action_close, "save": self.action_save}.get(event.button.id or "")
        if handler:
            handler()
