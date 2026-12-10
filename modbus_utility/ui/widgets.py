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


STATE_BADGES = {
    "connected": (" ● CONNECTED ", "bold black on green"),
    "connecting": (" ◌ CONNECTING ", "bold black on yellow"),
    "disconnecting": (" ◌ DISCONNECTING ", "bold black on yellow"),
    "lost": (" ✖ CONNECTION LOST ", "bold white on dark_orange3"),
    "disconnected": (" ○ DISCONNECTED ", "bold white on red3"),
}


class ConnectionStatus(Static):
    """One-line connection status indicator (filled in by the app)."""

    DEFAULT_CSS = """
    ConnectionStatus { height: 1; padding: 0 1; background: $panel; }
    """

    def on_mount(self) -> None:
        refresh = getattr(self.app, "refresh_status", None)
        if refresh:
            refresh()

    def show(self, state: str, title: str | None, detail: str | None) -> None:
        label, style = STATE_BADGES.get(state, STATE_BADGES["disconnected"])
        text = Text()
        text.append(label, style=style)
        text.append("  ")
        text.append(title or "No mode selected", style="bold")
        if detail:
            text.append(f"  {detail}", style="dim")
        self.update(text)


class TrafficMonitor(RichLog):
    """Live TX/RX monitor: timestamp, direction, length and the exact bytes in HEX."""

    DEFAULT_CSS = """
    TrafficMonitor { height: 10; border: round $secondary; }
    """

    def __init__(self, **kwargs) -> None:
        super().__init__(wrap=False, markup=False, highlight=False, max_lines=2000, **kwargs)
        self.border_title = "Traffic monitor (HEX)"

    def on_mount(self) -> None:
        for record in list(getattr(self.app, "traffic", []))[-200:]:
            self.add_record(record)

    def add_record(self, record) -> None:
        line = Text()
        line.append(record.time.strftime("%H:%M:%S.%f")[:-3] + " ", style="dim")
        line.append(f"{record.direction} ", style="bold green" if record.direction == "TX" else "bold cyan")
        line.append(f"[{len(record.data):>3}] ", style="dim")
        line.append(record.hex(mask=True))
        if record.note:
            line.append(f"  {record.note}", style="italic dim")
        self.write(line)


class ConfirmScreen(ModalScreen[bool]):
    """Yes/No confirmation dialog (Esc = No)."""

    BINDINGS = [Binding("escape,n", "answer(False)", "No"), Binding("y", "answer(True)", "Yes")]
    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    ConfirmScreen > Vertical {
        width: 80%; max-width: 100; min-width: 50; height: auto; max-height: 90%;
        border: thick $warning; background: $surface; padding: 1 2;
    }
    ConfirmScreen Horizontal { height: auto; margin-top: 1; }
    ConfirmScreen Button { margin-right: 2; }
    """

    def __init__(self, question: str, yes_label: str = "Yes") -> None:
        super().__init__()
        self.question = question
        self.yes_label = yes_label

    def compose(self) -> ComposeResult:
        from textual.containers import Horizontal
        from textual.widgets import Button

        with Vertical():
            yield Static(self.question)
            with Horizontal():
                yield Button(f"{self.yes_label} (Y)", id="yes", variant="warning")
                yield Button("Cancel (N/Esc)", id="no")

    def on_mount(self) -> None:
        self.query_one("#no").focus()

    def on_button_pressed(self, event) -> None:
        self.dismiss(event.button.id == "yes")

    def action_answer(self, value: bool) -> None:
        self.dismiss(value)


HELP_TEXT = """\
# Modbus Utility - Help

## Keyboard shortcuts

| Key | Action |
|-----|--------|
| **F1** | This help |
| **F2** | Connection configuration for the selected mode |
| **F3** | Modbus device scanner |
| **F4** | Raw communication *(Stage 6)* |
| **F5** | Refresh (re-detect serial ports) |
| **F6** | Device profile library (Ctrl+N new, Ctrl+E edit, Ctrl+D duplicate, Del delete, Ctrl+O import, Ctrl+W export) |
| **F7** | HEX command builder (Ctrl+B build, Ctrl+R send) |
| **F8** | Connect (on a configuration page) |
| **F9** | Unit ID manager (change a device's Modbus Unit ID) |
| **F10** | Disconnect |
| **Ctrl+P** | Connection profiles (on a configuration page) |
| **Ctrl+T** | Modbus test read (on a Modbus configuration page) |
| **Esc** | Back / close |
| **Ctrl+S** | Save configuration (on configuration pages) |
| **Tab / Shift+Tab** | Move between fields |
| **1-5** | Pick a communication mode on the main menu |
| **Q** / **Ctrl+Q** | Quit |

## Main menu
Pick a communication mode with the arrow keys and press **Enter** (or **F2**)
to open its configuration page. Settings are saved per mode and restored on
the next start.

## Scanner (F3)
Connect in MODBUS RTU or MODBUS TCP first (or enter a TCP host list), set the
Unit ID range and press **Ctrl+R**. **Ctrl+X** stops, **Ctrl+E** exports CSV.
CONFIRMED = valid reply or Modbus exception; UNVERIFIED = garbled/CRC/wrong-unit
reply. A confirmed ID is not proof of a separate physical device.

## Unit ID manager (F9)
Connect in MODBUS RTU/TCP, enter the current and new Unit ID, pick a device
profile and press **Ctrl+B** to preview the exact bytes (passwords shown as
`**`). **Ctrl+R** checks that the new ID is free, asks for confirmation, sends
the profile's commands and then verifies that the device answers at the new
ID. Success is only reported after that verification. **Ctrl+F** verifies
again (e.g. after a power cycle). From the scanner, **Ctrl+U** opens this page
for the highlighted Unit ID. There is no standard Modbus ID-change command:
the registers/packets always come from the profile and the device manual.

## Device profiles (F6) and HEX builder (F7)
A profile holds one device family's ID-change procedure: password settings,
command steps, checksum and verification. Profiles are JSON text files
(`.txt`) in your data folder (`DeviceProfile/`); shipped examples are
read-only - duplicate one to adapt it. Export leaves stored passwords out
unless you tick the box. The HEX builder turns a template such as
`[CURRENT_ID] 41 [PASSWORD] [NEW_ID] [CRC16]` into bytes, shows each field,
and can send it over the current connection after confirmation.

## Connecting
Open a mode's configuration page, check the settings and press **F8**. The
status bar turns green when the port/socket is open. For serial modes an open
port does not prove a device is attached: use **Ctrl+T** (test read) on the
Modbus pages to confirm a reply. **F10** disconnects from any page.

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
    "raw": (6, "Raw RS485 / RS232 / TCP terminal: HEX, ASCII, UTF-8 and decimal TX, "
               "decoded RX (INT/UINT/FLOAT, byte & word order), timestamps, counters."),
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
