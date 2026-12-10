"""TCP client link (asyncio streams)."""

from __future__ import annotations

import asyncio
import socket

from ..config.settings import TcpSettings
from .transport import Link, LinkError


class TcpLink(Link):
    def __init__(self, settings: TcpSettings) -> None:
        super().__init__()
        self.settings = settings
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
        self.peer: str = ""

    @property
    def description(self) -> str:
        return self.settings.summary()

    async def _open_impl(self) -> None:
        s = self.settings
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(s.host, s.port), timeout=s.connect_timeout
            )
        except asyncio.TimeoutError as exc:
            raise LinkError(f"connection to {s.summary()} timed out after {s.connect_timeout} s") from exc
        except ConnectionRefusedError as exc:
            raise LinkError(f"connection to {s.summary()} refused (nothing listening on that port?)") from exc
        except socket.gaierror as exc:
            raise LinkError(f"cannot resolve host '{s.host}': {exc.strerror or exc}") from exc
        except OSError as exc:
            raise LinkError(f"cannot connect to {s.summary()}: {exc.strerror or exc}") from exc
        sock = self._writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        peer = self._writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if peer else s.summary()
        self._task = asyncio.create_task(self._read_loop(), name=f"tcp-rx {s.summary()}")

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while True:
                data = await self._reader.read(4096)
                if not data:
                    self._on_lost("remote side closed the connection")
                    return
                self._on_data(data)
        except asyncio.CancelledError:
            raise
        except OSError as exc:
            self._on_lost(f"connection error: {exc}")

    async def _write_impl(self, data: bytes) -> None:
        if self._writer is None:
            raise LinkError("not connected")
        try:
            self._writer.write(data)
            await asyncio.wait_for(self._writer.drain(), timeout=self.settings.connect_timeout)
        except asyncio.TimeoutError as exc:
            raise LinkError("send timed out") from exc
        except OSError as exc:
            raise LinkError(f"send failed: {exc}") from exc

    async def _close_impl(self) -> None:
        task, self._task = self._task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=2)
            except (asyncio.TimeoutError, OSError):
                pass

    def _on_lost(self, reason: str) -> None:
        super()._on_lost(reason)
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
