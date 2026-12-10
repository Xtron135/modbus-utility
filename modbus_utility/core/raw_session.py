"""Raw terminal session state: packets, counters, history (no UI, no I/O).

Received chunks that arrive within ``rx_gap`` seconds of each other are merged
into one packet (serial drivers deliver a frame in several pieces). Every
packet keeps its exact bytes; views are rendered from them on demand.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

from .transport import TrafficRecord


@dataclass
class Packet:
    time: datetime
    direction: str  # TX | RX
    data: bytearray
    masked: tuple[tuple[int, int], ...] = ()
    last: datetime | None = None
    note: str = ""
    seq: int = 0


@dataclass
class Counters:
    tx_bytes: int = 0
    rx_bytes: int = 0
    tx_packets: int = 0
    rx_packets: int = 0


@dataclass
class RawSession:
    rx_gap: float = 0.05
    max_packets: int = 2000
    packets: deque = field(default_factory=deque)
    counters: Counters = field(default_factory=Counters)
    history: list[str] = field(default_factory=list)
    max_history: int = 100
    next_seq: int = 1

    def __post_init__(self) -> None:
        self.packets = deque(self.packets, maxlen=self.max_packets)

    def set_limits(self, rx_gap: float | None = None, max_packets: int | None = None) -> None:
        if rx_gap is not None:
            if not 0 <= rx_gap <= 5:
                raise ValueError("RX packet gap must be 0-5000 ms")
            self.rx_gap = rx_gap
        if max_packets is not None:
            if not 10 <= max_packets <= 100_000:
                raise ValueError("buffer must hold 10-100000 packets")
            self.max_packets = max_packets
            self.packets = deque(self.packets, maxlen=max_packets)

    def add(self, record: TrafficRecord) -> tuple[Packet, bool]:
        """Add a traffic record. Returns (packet, merged) - merged=True if appended to the last RX packet."""
        if record.direction == "RX":
            self.counters.rx_bytes += len(record.data)
            last = self.packets[-1] if self.packets else None
            if (last is not None and last.direction == "RX" and last.last is not None
                    and (record.time - last.last).total_seconds() <= self.rx_gap):
                offset = len(last.data)
                last.data.extend(record.data)
                last.masked += tuple((a + offset, b + offset) for a, b in record.masked)
                last.last = record.time
                return last, True
            self.counters.rx_packets += 1
        else:
            self.counters.tx_bytes += len(record.data)
            self.counters.tx_packets += 1
        packet = Packet(record.time, record.direction, bytearray(record.data), record.masked, record.time,
                        record.note, self.next_seq)
        self.next_seq += 1
        self.packets.append(packet)
        return packet, False

    def clear(self) -> None:
        self.packets.clear()
        self.counters = Counters()

    def remember(self, text: str) -> None:
        if not text:
            return
        if text in self.history:
            self.history.remove(text)
        self.history.append(text)
        del self.history[:-self.max_history]
