"""Reusable widgets and small screens."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Header, Markdown, RichLog, Static

@dataclass(frozen=True)
class Event:
    time: datetime
    level: str
    message: str


LEVEL_STYLES = {"info": "cyan", "ok": "green", "warn": "yellow", "error": "bold red"}


class EventLog(RichLog):
    """Timestamped event / error log panel."""

    DEFAULT_CSS = """
    EventLog { height: 8; border: round $primary-darken-2; }
    """

    def __init__(self, **kwargs) -> None:
        super().__init__(wrap=True, markup=False, highlight=False, max_lines=1000, **kwargs)
        self.border_title = "Event log"
        self._shown = 0

    def on_mount(self) -> None:
        self.sync()

    def sync(self) -> None:
        """Render any app events not yet shown (idempotent)."""
        events: list[Event] = getattr(self.app, "events", [])
        for event in events[self._shown:]:
            line = Text()
            line.append(event.time.strftime("%H:%M:%S "), style="dim")
            line.append(f"{event.level.upper():<5} ", style=LEVEL_STYLES.get(event.level, ""))
            line.append(event.message)
            self.write(line)
        self._shown = len(events)


class ConnectionStatus(Static):
    """One-line connection status indicator."""

    DEFAULT_CSS = """
    ConnectionStatus { height: 1; padding: 0 1; background: $panel; }
    """

    def show(self, mode_title: str | None, summary: str | None, connected: bool = False) -> None:
        text = Text()
        if connected:
            text.append(" ● CONNECTED ", style="bold black on green")
        else:
            text.append(" ○ DISCONNECTED ", style="bold white on red3")
        text.append("  ")
        text.append(mode_title or "No mode selected", style="bold")
        if summary:
            text.append(f"  {summary}", style="dim")
        self.update(text)


HELP_TEXT = """\
# Modbus Utility - Help

## Keyboard shortcuts

| Key | Action |
|-----|--------|
| **F1** | This help |
| **F2** | Connection configuration for the selected mode |
| **F3** | Scan devices *(Stage 3)* |
| **F4** | Raw communication *(Stage 6)* |
| **F5** | Refresh (re-detect serial ports) |
| **F6** | Device profiles *(Stage 5)* |
| **F7** | HEX command builder *(Stage 5)* |
| **F10** | Disconnect |
| **Esc** | Back / close |
| **Ctrl+S** | Save configuration (on configuration pages) |
| **Tab / Shift+Tab** | Move between fields |
| **1-5** | Pick a communication mode on the main menu |
| **Q** / **Ctrl+Q** | Quit |

## Main menu
Pick a communication mode with the arrow keys and press **Enter** (or **F2**)
to open its configuration page. Settings are saved per mode and restored on
the next start.

## Where is my data?
Settings, logs and device profiles are stored outside the program folder so
updates never overwrite them (see docs/INSTALLATION.md, *User data*).
"""


class HelpScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape,f1,q", "dismiss", "Close")]
    DEFAULT_CSS = """
    HelpScreen { align: center middle; }
    HelpScreen > VerticalScroll {
        width: 90%; max-width: 100; height: 85%;
        border: thick $primary; background: $surface; padding: 0 1;
    }
    """

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Markdown(HELP_TEXT)

    def action_dismiss(self, result: None = None) -> None:  # type: ignore[override]
        self.dismiss(None)


PLANNED_FEATURES: dict[str, tuple[int, str]] = {
    "scan": (3, "Modbus device scanner: Unit ID range scan (RTU/TCP), retries, "
                "progress, stop, and a results table that separates confirmed responses from unverified IDs."),
    "raw": (6, "Raw RS485 / RS232 / TCP terminal: HEX, ASCII, UTF-8 and decimal TX, "
               "decoded RX (INT/UINT/FLOAT, byte & word order), timestamps, counters."),
    "profiles": (5, "Device command profile library: create, edit, duplicate, delete, "
                    "import/export human-readable .txt profiles with validation."),
    "builder": (5, "HEX command builder: templates with placeholders, password insertion, "
                   "CRC16/checksums, multi-step sequences and packet preview."),
}


class PlannedFeatureScreen(Screen[None]):
    """Shown for menu entries that belong to a later development stage."""

    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, feature: str, title: str) -> None:
        super().__init__()
        self.feature = feature
        self.feature_title = title

    def compose(self) -> ComposeResult:
        stage, text = PLANNED_FEATURES[self.feature]
        yield Header()
        with Vertical(id="planned"):
            yield Static(f"[b]{self.feature_title}[/b]", classes="page-title")
            yield Static(f"Planned for development [b]Stage {stage}[/b]. Not available in this build.\n\n{text}")
            yield Static("\nPress [b]Esc[/b] to go back.", classes="dim")
        yield Footer()
