"""Owns the single active connection and broadcasts its state.

Only one connection exists at a time. Requests and UI callbacks all run on the
asyncio loop (Textual's), so no extra locking is needed here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from enum import Enum
from typing import Callable

from ..config.settings import ConnectionSettings, SerialSettings, TcpSettings
from .modbus_client import ModbusClient
from .modes import CommunicationMode
from .raw_serial import SerialLink
from .raw_tcp import TcpLink
from .transport import Link, LinkError, TrafficListener

log = logging.getLogger(__name__)


class ConnectionState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTING = "disconnecting"
    LOST = "lost"


@dataclass(frozen=True)
class StateChange:
    state: ConnectionState
    mode: CommunicationMode | None
    message: str


StateListener = Callable[[StateChange], None]


class AlreadyConnectedError(LinkError):
    pass


def create_link(mode: CommunicationMode, settings: ConnectionSettings, simulate: bool = False) -> Link:
    if simulate:
        from .simulator import SimulatedLink

        kind = {CommunicationMode.MODBUS_RTU: "rtu", CommunicationMode.MODBUS_TCP: "tcp"}.get(mode, "echo")
        return SimulatedLink(kind, settings.summary(), settings if mode.is_serial else None)
    if mode.is_serial:
        if not isinstance(settings, SerialSettings):
            raise TypeError("serial mode needs SerialSettings")
        return SerialLink(settings)
    if not isinstance(settings, TcpSettings):
        raise TypeError("TCP mode needs TcpSettings")
    return TcpLink(settings)


class ConnectionManager:
    def __init__(self, simulate: bool = False) -> None:
        self.simulate = simulate
        self.state = ConnectionState.DISCONNECTED
        self.mode: CommunicationMode | None = None
        self.settings: ConnectionSettings | None = None
        self.link: Link | None = None
        self.modbus: ModbusClient | None = None
        self._packet_client: ModbusClient | None = None
        self.last_error = ""
        self._state_listeners: list[StateListener] = []
        self._traffic_listeners: list[TrafficListener] = []

    # ------------------------------------------------------------------ listeners
    def add_state_listener(self, cb: StateListener) -> None:
        self._state_listeners.append(cb)

    def add_traffic_listener(self, cb: TrafficListener) -> None:
        self._traffic_listeners.append(cb)

    def _set_state(self, state: ConnectionState, message: str) -> None:
        self.state = state
        log.info("connection %s: %s", state.value, message)
        change = StateChange(state, self.mode, message)
        for cb in list(self._state_listeners):
            try:
                cb(change)
            except Exception:  # noqa: BLE001
                log.exception("state listener failed")

    # ------------------------------------------------------------------ properties
    @property
    def connected(self) -> bool:
        return self.state is ConnectionState.CONNECTED

    @property
    def busy(self) -> bool:
        return self.state in (ConnectionState.CONNECTING, ConnectionState.DISCONNECTING)

    def packet_client(self) -> ModbusClient | None:
        """Client for sending complete packets on ANY open link (HEX builder, raw sends).

        Modbus modes reuse the Modbus client (shared lock); raw modes get a client
        whose replies end at an inter-byte gap (serial) or a gap/MBAP length (TCP).
        """
        if self.link is None or not self.connected or self.mode is None or self.settings is None:
            return None
        if self.modbus is not None:
            return self.modbus
        if self._packet_client is None or self._packet_client.link is not self.link:
            if isinstance(self.settings, SerialSettings):
                self._packet_client = ModbusClient(self.link, "rtu", self.settings.read_timeout,
                                                   self.settings.baudrate)
            else:
                self._packet_client = ModbusClient(self.link, "tcp", self.settings.receive_timeout)
        return self._packet_client

    def describe(self) -> str:
        if self.link is None or self.mode is None:
            return ""
        return f"{self.link.description}  {self.link.stats.summary()}"

    # ------------------------------------------------------------------ actions
    async def connect(self, mode: CommunicationMode, settings: ConnectionSettings) -> list[str]:
        """Open the link for ``mode``. Returns informational notes. Raises LinkError."""
        if self.connected or self.busy:
            raise AlreadyConnectedError(f"already {self.state.value} ({self.mode.title if self.mode else ''}); "
                                        "disconnect first")
        errors = settings.validate()
        if errors:
            raise LinkError("invalid settings: " + "; ".join(errors))
        self.mode, self.settings = mode, settings
        link = create_link(mode, settings, self.simulate)
        for cb in self._traffic_listeners:
            link.add_traffic_listener(cb)
        link.add_lost_listener(self._on_lost)
        self._set_state(ConnectionState.CONNECTING, f"opening {link.description}")
        try:
            await link.open()
        except LinkError as exc:
            self.last_error = str(exc)
            self.link = None
            self._set_state(ConnectionState.DISCONNECTED, f"connect failed: {exc}")
            raise
        except Exception as exc:  # noqa: BLE001 - unexpected OS errors become LinkErrors
            self.last_error = str(exc)
            self.link = None
            self._set_state(ConnectionState.DISCONNECTED, f"connect failed: {exc}")
            raise LinkError(str(exc)) from exc
        self.link = link
        self.modbus = None
        if mode is CommunicationMode.MODBUS_RTU:
            assert isinstance(settings, SerialSettings)
            self.modbus = ModbusClient(link, "rtu", settings.read_timeout, settings.baudrate)
        elif mode is CommunicationMode.MODBUS_TCP:
            assert isinstance(settings, TcpSettings)
            self.modbus = ModbusClient(link, "tcp", settings.receive_timeout)
        notes = list(getattr(link, "notes", []))
        if isinstance(link, TcpLink) and link.peer:
            notes.append(f"connected to {link.peer}")
        if mode.is_serial and not self.simulate:
            notes.append("serial port opened - a Modbus/RS485 device is only confirmed by a reply")
        self._set_state(ConnectionState.CONNECTED, f"{mode.title}: {link.description}")
        return notes

    async def set_baudrate(self, baudrate: int) -> None:
        """Switch the open Modbus RTU link to another baud rate (used by the scanner's auto sweep).

        Only the live link changes; the saved configuration is not touched. Raises LinkError.
        """
        if self.link is None or not self.connected or not isinstance(self.settings, SerialSettings):
            raise LinkError("no open serial connection")
        await self.link.set_baudrate(baudrate)
        for client in (self.modbus, self._packet_client):
            if client is not None and client.link is self.link:
                client.baudrate = baudrate
        self.settings = replace(self.settings, baudrate=baudrate)
        self._set_state(ConnectionState.CONNECTED, f"{self.mode.title if self.mode else ''}: {self.link.description}")

    @property
    def baudrate(self) -> int | None:
        """Baud rate of the open serial link (None for TCP / not connected)."""
        if self.connected and isinstance(self.settings, SerialSettings):
            return self.settings.baudrate
        return None

    async def disconnect(self, reason: str = "disconnected by user") -> bool:
        """Close the active link. Returns False if there was nothing to close."""
        link = self.link
        if link is None or self.state is ConnectionState.DISCONNECTING:
            if self.state is ConnectionState.LOST:
                self._set_state(ConnectionState.DISCONNECTED, "cleared lost connection")
                return True
            return False
        self._set_state(ConnectionState.DISCONNECTING, reason)
        try:
            await link.close()
        finally:
            self.link = None
            self.modbus = None
            self._set_state(ConnectionState.DISCONNECTED, reason)
        return True

    def _on_lost(self, reason: str) -> None:
        self.last_error = reason
        self.link = None
        self.modbus = None
        self._set_state(ConnectionState.LOST, reason)
