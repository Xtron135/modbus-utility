"""Serial (RS232 / RS485) link based on pyserial.

* Exclusive access: an in-process registry plus pyserial's OS-level exclusive
  lock (flock on POSIX; COM ports are always exclusive on Windows).
* Reading happens in a daemon thread, so the asyncio UI never blocks.
* RS485 direction control:
    - "auto": the adapter switches TX/RX itself (most USB-RS485 converters).
    - "rts_high_tx" / "rts_low_tx": first the OS/driver RS485 mode is tried
      (Linux TIOCSRS485, Windows RTS_CONTROL_TOGGLE). If the driver refuses,
      RTS is toggled in software around each write - which works but its timing
      depends on the OS, so the event log says so.
"""

from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import replace

from ..config.settings import SerialSettings
from .transport import PORT_REGISTRY, Link, LinkError, PortBusyError

_BUSY_HINTS = ("busy", "access is denied", "could not exclusively lock", "permissionerror(13", "resource temporarily unavailable")


class SerialLink(Link):
    def __init__(self, settings: SerialSettings) -> None:
        super().__init__()
        self.settings = replace(settings)  # own copy: the scanner may change the baud rate
        self._serial = None  # serial.Serial
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._write_lock = threading.Lock()
        self._software_rts: bool | None = None  # TX level when toggling RTS in software
        self.notes: list[str] = []

    @property
    def description(self) -> str:
        return self.settings.summary()

    async def _open_impl(self) -> None:
        port = self.settings.port.strip()
        if not port:
            raise LinkError("no serial port selected")
        PORT_REGISTRY.acquire(port)
        try:
            self._serial = await asyncio.get_running_loop().run_in_executor(None, self._open_blocking, port)
        except BaseException:
            PORT_REGISTRY.release(port)
            raise
        self._stop.clear()
        self._thread = threading.Thread(target=self._reader, name=f"serial-rx {port}", daemon=True)
        self._thread.start()

    def _open_blocking(self, port: str):
        import serial
        import serial.rs485

        s = self.settings
        try:
            ser = serial.serial_for_url(
                port,
                do_not_open=True,
                baudrate=s.baudrate,
                bytesize=s.bytesize,
                parity=s.parity,
                stopbits=s.stopbits,
                timeout=0.05,  # reader-thread poll interval
                write_timeout=s.write_timeout,
                exclusive=True,
            )
            ser.open()
        except (serial.SerialException, OSError, ValueError) as exc:
            text = str(exc)
            if any(h in text.lower() for h in _BUSY_HINTS):
                raise PortBusyError(f"{port} is in use by another program ({text})") from exc
            raise LinkError(f"cannot open {port}: {text}") from exc

        if s.rs485_direction != "auto":
            tx_high = s.rs485_direction == "rts_high_tx"
            try:
                ser.rs485_mode = serial.rs485.RS485Settings(rts_level_for_tx=tx_high, rts_level_for_rx=not tx_high)
                self.notes.append("RS485 direction: driver-controlled RTS")
            except (ValueError, OSError, serial.SerialException, NotImplementedError) as exc:
                if os.name == "nt":
                    ser.close()
                    raise LinkError(f"RS485 RTS mode not supported for {port} on Windows: {exc}") from exc
                self._software_rts = tx_high
                try:
                    ser.rts = not tx_high
                except (OSError, serial.SerialException) as exc2:
                    ser.close()
                    raise LinkError(f"cannot control RTS on {port}: {exc2}") from exc2
                self.notes.append("RS485 direction: driver has no RS485 mode, toggling RTS in software "
                                  "(timing depends on the OS)")
        return ser

    async def _set_baudrate_impl(self, baudrate: int) -> None:
        if not 50 <= baudrate <= 4_000_000:
            raise LinkError(f"invalid baud rate {baudrate}")
        await asyncio.get_running_loop().run_in_executor(None, self._set_baud_blocking, baudrate)
        self.settings.baudrate = baudrate

    def _set_baud_blocking(self, baudrate: int) -> None:
        import serial

        ser = self._serial
        if ser is None:
            raise LinkError("port not open")
        with self._write_lock:
            try:
                ser.baudrate = baudrate  # pyserial reconfigures the open port
            except (serial.SerialException, OSError, ValueError) as exc:
                raise LinkError(f"cannot set {baudrate} baud: {exc}") from exc

    def _reader(self) -> None:
        ser = self._serial
        loop = self._loop
        assert ser is not None and loop is not None
        while not self._stop.is_set():
            try:
                waiting = ser.in_waiting
                data = ser.read(waiting or 1)
            except Exception as exc:  # noqa: BLE001 - USB unplug etc.
                if not self._stop.is_set():
                    loop.call_soon_threadsafe(self._on_lost, f"serial port error: {exc}")
                return
            if data:
                loop.call_soon_threadsafe(self._on_data, data)

    async def _write_impl(self, data: bytes) -> None:
        await asyncio.get_running_loop().run_in_executor(None, self._write_blocking, data)

    def _write_blocking(self, data: bytes) -> None:
        import serial

        ser = self._serial
        if ser is None:
            raise LinkError("port not open")
        with self._write_lock:
            try:
                if self._software_rts is not None:
                    ser.rts = self._software_rts
                written = ser.write(data)
                if self._software_rts is not None:
                    ser.flush()  # wait until the bytes left the UART before switching back to RX
                    ser.rts = not self._software_rts
            except serial.SerialTimeoutException as exc:
                raise LinkError(f"write timeout after {self.settings.write_timeout} s") from exc
            except (serial.SerialException, OSError) as exc:
                raise LinkError(f"write failed: {exc}") from exc
            if written is not None and written != len(data):
                raise LinkError(f"only {written} of {len(data)} bytes written")

    async def _close_impl(self) -> None:
        self._stop.set()
        ser, self._serial = self._serial, None
        thread, self._thread = self._thread, None
        if thread is not None:
            await asyncio.get_running_loop().run_in_executor(None, thread.join, 1.0)
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001
                pass
        PORT_REGISTRY.release(self.settings.port.strip())

    def _on_lost(self, reason: str) -> None:
        was_open = self._open
        super()._on_lost(reason)
        if not was_open:
            return
        # Release the port synchronously so it can be reopened right away (e.g. after the
        # USB adapter is plugged back in), then close the handle without blocking the loop.
        self._stop.set()
        PORT_REGISTRY.release(self.settings.port.strip())
        ser, self._serial = self._serial, None
        if ser is not None:
            threading.Thread(target=_quiet_close, args=(ser,), daemon=True).start()


def _quiet_close(ser) -> None:
    try:
        ser.close()
    except Exception:  # noqa: BLE001
        pass


