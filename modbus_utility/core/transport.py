"""Byte-level asynchronous links (serial or TCP) shared by every mode.

A Link moves raw bytes only. Every transmitted and received chunk is kept
unchanged in a TrafficRecord (timestamp + direction + bytes) and handed to
listeners (traffic monitor, logs, later the raw terminal), so the original
bytes are always preserved regardless of how they are displayed.
"""

from __future__ import annotations

import asyncio
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable


class LinkError(Exception):
    """Opening, reading or writing the link failed."""


class PortBusyError(LinkError):
    """The serial port is already in use (by this or another program)."""


class LinkClosedError(LinkError):
    """Operation on a link that is not open (or was lost)."""


@dataclass(frozen=True)
class TrafficRecord:
    time: datetime
    direction: str  # "TX" | "RX"
    data: bytes
    note: str = ""
    #: (start, end) byte ranges holding secrets (passwords) - displays show them as **
    masked: tuple[tuple[int, int], ...] = ()

    def hex(self, mask: bool = True) -> str:
        from .command_builder import masked_hex

        return masked_hex(self.data, self.masked if mask else ())


@dataclass
class LinkStats:
    tx_bytes: int = 0
    rx_bytes: int = 0
    tx_chunks: int = 0
    rx_chunks: int = 0
    opened_at: float = field(default_factory=time.monotonic)

    def summary(self) -> str:
        return f"TX {self.tx_bytes} B / RX {self.rx_bytes} B"


TrafficListener = Callable[[TrafficRecord], None]
LostListener = Callable[[str], None]


class _PortRegistry:
    """Process-wide guard: one Link per serial device (the OS lock covers other programs)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ports: set[str] = set()

    @staticmethod
    def _key(port: str) -> str:
        return port.strip().lower()

    def acquire(self, port: str) -> None:
        with self._lock:
            key = self._key(port)
            if key in self._ports:
                raise PortBusyError(f"{port} is already open in Modbus Utility")
            self._ports.add(key)

    def release(self, port: str) -> None:
        with self._lock:
            self._ports.discard(self._key(port))

    def in_use(self, port: str) -> bool:
        with self._lock:
            return self._key(port) in self._ports


PORT_REGISTRY = _PortRegistry()


class Link(ABC):
    """Asynchronous byte link. Must be used from one asyncio event loop."""

    #: unread received bytes kept for read_some(); older bytes are dropped beyond this
    max_buffer = 1_048_576

    def __init__(self) -> None:
        self.stats = LinkStats()
        self._rx_buffer = bytearray()
        self._rx_event: asyncio.Event | None = None
        self._traffic_listeners: list[TrafficListener] = []
        self._lost_listeners: list[LostListener] = []
        self._open = False
        self._loop: asyncio.AbstractEventLoop | None = None
        #: secrets being sent right now; their echo in received data is masked in traffic records
        self.rx_secrets: tuple[bytes, ...] = ()

    # ------------------------------------------------------------------ public API
    @property
    @abstractmethod
    def description(self) -> str: ...

    @property
    def is_open(self) -> bool:
        return self._open

    def add_traffic_listener(self, cb: TrafficListener) -> None:
        self._traffic_listeners.append(cb)

    def add_lost_listener(self, cb: LostListener) -> None:
        self._lost_listeners.append(cb)

    async def open(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._rx_event = asyncio.Event()
        self._rx_buffer.clear()
        self.stats = LinkStats()
        await self._open_impl()
        self._open = True

    async def close(self) -> None:
        if not self._open:
            return
        self._open = False
        await self._close_impl()

    async def set_baudrate(self, baudrate: int) -> None:
        """Change the baud rate of an open serial link (other settings stay). Raises LinkError."""
        if not self._open:
            raise LinkError("link is not open")
        await self._set_baudrate_impl(baudrate)
        self.clear_input()  # bytes received at the old speed are garbage now

    async def _set_baudrate_impl(self, baudrate: int) -> None:
        raise LinkError("this link has no baud rate")

    async def write(self, data: bytes, note: str = "",
                    masked: tuple[tuple[int, int], ...] = ()) -> None:
        if not self._open:
            raise LinkClosedError("link is not open")
        await self._write_impl(bytes(data))
        self.stats.tx_bytes += len(data)
        self.stats.tx_chunks += 1
        self._emit(TrafficRecord(datetime.now(), "TX", bytes(data), note, tuple(masked)))

    def clear_input(self) -> bytes:
        """Discard (and return) any unread received bytes."""
        stale = bytes(self._rx_buffer)
        self._rx_buffer.clear()
        if self._rx_event:
            self._rx_event.clear()
        return stale

    async def read_some(self, timeout: float) -> bytes:
        """Wait up to ``timeout`` s for data; return everything buffered (may be b'')."""
        if not self._rx_buffer and self._open:
            assert self._rx_event is not None
            self._rx_event.clear()
            try:
                await asyncio.wait_for(self._rx_event.wait(), timeout)
            except asyncio.TimeoutError:
                pass
        if not self._rx_buffer and not self._open:
            raise LinkClosedError("link closed")
        data = bytes(self._rx_buffer)
        self._rx_buffer.clear()
        return data

    # ------------------------------------------------------------------ for subclasses
    def _on_data(self, data: bytes) -> None:
        """Called on the event loop thread with received bytes."""
        if not data:
            return
        self._rx_buffer.extend(data)
        if len(self._rx_buffer) > self.max_buffer:
            # nobody is reading (e.g. raw terminal only watches traffic): keep the newest bytes
            del self._rx_buffer[:len(self._rx_buffer) - self.max_buffer]
        self.stats.rx_bytes += len(data)
        self.stats.rx_chunks += 1
        if self._rx_event:
            self._rx_event.set()
        masked: tuple[tuple[int, int], ...] = ()
        if self.rx_secrets:
            from .command_builder import secret_ranges

            masked = secret_ranges(bytes(data), self.rx_secrets)
        self._emit(TrafficRecord(datetime.now(), "RX", bytes(data), "", masked))

    def _on_lost(self, reason: str) -> None:
        """Called on the event loop thread when the link dies unexpectedly."""
        if not self._open:
            return
        self._open = False
        if self._rx_event:
            self._rx_event.set()
        for cb in list(self._lost_listeners):
            cb(reason)

    def _emit(self, record: TrafficRecord) -> None:
        for cb in list(self._traffic_listeners):
            try:
                cb(record)
            except Exception:  # noqa: BLE001 - a faulty listener must not break I/O
                pass

    @abstractmethod
    async def _open_impl(self) -> None: ...

    @abstractmethod
    async def _close_impl(self) -> None: ...

    @abstractmethod
    async def _write_impl(self, data: bytes) -> None: ...
