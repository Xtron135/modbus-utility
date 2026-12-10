"""Serial port discovery (wraps pyserial's list_ports)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SerialPortInfo:
    device: str  # "COM3", "/dev/ttyUSB0", "/dev/serial0"
    description: str
    hwid: str

    @property
    def label(self) -> str:
        desc = self.description if self.description and self.description != "n/a" else ""
        return f"{self.device}  {desc}".rstrip()


def _sort_key(device: str) -> tuple[str, int, str]:
    """Natural sort so COM10 follows COM9 and ttyUSB10 follows ttyUSB9."""
    head = device.rstrip("0123456789")
    tail = device[len(head):]
    return (head, int(tail) if tail else -1, device)


def list_serial_ports() -> list[SerialPortInfo]:
    """Return the serial ports currently present on this machine.

    This can block for a moment on some systems; call it from a worker thread
    in the UI. Raises RuntimeError if pyserial is unavailable.
    """
    try:
        from serial.tools import list_ports
    except ImportError as exc:  # pragma: no cover - guarded by the bootstrap
        raise RuntimeError("pyserial is not installed") from exc
    ports = [SerialPortInfo(p.device, p.description or "", p.hwid or "") for p in list_ports.comports()]
    return sorted(ports, key=lambda p: _sort_key(p.device))
