"""The five communication modes offered by the main menu."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Transport(str, Enum):
    SERIAL = "serial"
    TCP = "tcp"


@dataclass(frozen=True)
class ModeInfo:
    key: str
    number: int
    title: str
    transport: Transport
    summary: str
    default_tcp_port: int = 502


class CommunicationMode(Enum):
    MODBUS_RTU = ModeInfo(
        "modbus_rtu", 1, "MODBUS RTU (RS485)", Transport.SERIAL,
        "Modbus RTU master over RS485 / RS232 serial lines. Unit ID scanning and ID change.",
    )
    MODBUS_TCP = ModeInfo(
        "modbus_tcp", 2, "MODBUS TCP (Ethernet)", Transport.TCP,
        "Modbus TCP client (MBAP framing). Scan Unit IDs behind a device or gateway.",
        default_tcp_port=502,
    )
    RAW_RS485 = ModeInfo(
        "raw_rs485", 3, "RAW RS485 (Non-Modbus)", Transport.SERIAL,
        "Free-form RS485 terminal for proprietary protocols, with HEX/ASCII and decoded views.",
    )
    RAW_RS232 = ModeInfo(
        "raw_rs232", 4, "RAW RS232 (HEX / ASCII)", Transport.SERIAL,
        "Free-form RS232 terminal: send/receive HEX or ASCII with timestamps.",
    )
    RAW_TCP = ModeInfo(
        "raw_tcp", 5, "RAW TCP (Non-Modbus)", Transport.TCP,
        "Free-form TCP socket client (e.g. serial device servers in raw mode).",
        default_tcp_port=4001,
    )

    @property
    def info(self) -> ModeInfo:
        return self.value

    @property
    def key(self) -> str:
        return self.value.key

    @property
    def title(self) -> str:
        return self.value.title

    @property
    def is_serial(self) -> bool:
        return self.value.transport is Transport.SERIAL

    @property
    def is_modbus(self) -> bool:
        return self in (CommunicationMode.MODBUS_RTU, CommunicationMode.MODBUS_TCP)

    @classmethod
    def from_key(cls, key: str) -> "CommunicationMode":
        for mode in cls:
            if mode.key == key:
                return mode
        raise KeyError(key)
