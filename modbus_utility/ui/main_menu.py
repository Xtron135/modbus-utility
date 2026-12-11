"""Main dashboard: communication mode selection."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, OptionList, Static
from textual.widgets.option_list import Option

from ..core.modes import CommunicationMode
from .widgets import ConnectionStatus, EventLog

if TYPE_CHECKING:
    from .app import ModbusUtilityApp

BANNER = "M O D B U S   U T I L I T Y"
NARROW_WIDTH = 90


class MainMenuScreen(Screen[None]):
    """Dashboard titled MODBUS UTILITY with the five communication modes."""

    BINDINGS = [
        Binding("1", "pick(1)", show=False),
        Binding("2", "pick(2)", show=False),
        Binding("3", "pick(3)", show=False),
        Binding("4", "pick(4)", show=False),
        Binding("5", "pick(5)", show=False),
    ]

    @property
    def mu_app(self) -> "ModbusUtilityApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        yield Header()
        yield ConnectionStatus(id="status")
        with Horizontal(id="menu-body"):
            with Vertical(id="menu-left"):
                yield Static(BANNER, id="banner")
                yield Static("Select communication mode  (↑/↓ + Enter, or 1-5)", classes="dim")
                yield OptionList(
                    *[Option(f" {m.info.number}.  {m.title}", id=m.key) for m in CommunicationMode],
                    id="mode-list",
                )
            with Vertical(id="menu-right"):
                with Vertical(id="main-tools") as tools:
                    tools.border_title = "Main tools"
                    yield Button("▶  SCAN DEVICES  (F3)", id="tool-scan", variant="success", classes="big-tool")
                    yield Button("▶  CHANGE UNIT ID  (F9)", id="tool-unit-id", variant="warning",
                                 classes="big-tool")
                    with Horizontal(id="more-tools"):
                        yield Button("Raw terminal (F4)", id="tool-raw")
                        yield Button("Profiles (F6)", id="tool-profiles")
                        yield Button("HEX builder (F7)", id="tool-builder")
                yield Static(id="mode-details")
        yield EventLog(id="event-log")
        yield Footer()

    def on_mount(self) -> None:
        mode_list = self.query_one("#mode-list", OptionList)
        last = self.mu_app.settings.last_mode
        index = 0
        if last:
            for i, mode in enumerate(CommunicationMode):
                if mode.key == last:
                    index = i
        mode_list.highlighted = index
        mode_list.focus()
        self.refresh_view()

    def on_screen_resume(self) -> None:
        self.refresh_view()

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < NARROW_WIDTH, "narrow")

    # ------------------------------------------------------------------ helpers
    def highlighted_mode(self) -> CommunicationMode:
        mode_list = self.query_one("#mode-list", OptionList)
        index = mode_list.highlighted or 0
        return list(CommunicationMode)[index]

    def refresh_view(self) -> None:
        mode = self.highlighted_mode()
        app = self.mu_app
        saved = mode.key in app.settings.modes
        settings = app.settings.for_mode(mode) if saved else None
        details = Text()
        details.append(f"{mode.title}\n", style="bold")
        details.append(f"{mode.info.summary}\n\n")
        details.append("Transport: ", style="dim")
        details.append(f"{'Serial (RS232/RS485)' if mode.is_serial else 'TCP/IP (Ethernet)'}\n")
        details.append("Saved configuration: ", style="dim")
        details.append(f"{settings.summary() if settings else 'none yet (defaults)'}\n\n")
        details.append("Enter / F2", style="bold cyan")
        details.append(" configure and connect (F8)\n")
        details.append("Main tools: ", style="dim")
        details.append("Scan devices (F3) and Change Unit ID (F9) for Modbus; Raw terminal (F4) for raw modes.\n")
        if app.simulate:
            details.append("\nSIMULATION MODE: connections go to virtual devices.", style="bold yellow")
        self.query_one("#mode-details", Static).update(details)
        app.refresh_status()

    # ------------------------------------------------------------------ events
    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.refresh_view()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.mu_app.open_configuration(CommunicationMode.from_key(str(event.option.id)))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        app = self.mu_app
        action = {"tool-scan": app.action_scan, "tool-unit-id": app.action_unit_id, "tool-raw": app.action_raw,
                  "tool-profiles": app.action_profiles, "tool-builder": app.action_builder}.get(event.button.id or "")
        if action is not None:
            action()

    def action_pick(self, number: int) -> None:
        mode_list = self.query_one("#mode-list", OptionList)
        mode_list.highlighted = number - 1
        self.mu_app.open_configuration(list(CommunicationMode)[number - 1])
