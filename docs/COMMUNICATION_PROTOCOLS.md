# Communication protocols

## Modbus RTU (serial)

ADU: `[unit 1B][function 1B][data N B][CRC16 2B, low byte first]`

* CRC-16/MODBUS: polynomial 0xA001 (reflected 0x8005), init 0xFFFF
  (`core/checksum.py`, verified against the catalogue check value 0x4B37).
* Unit IDs 1-247 (0 = broadcast, not used for reads).
* Before each request the client waits until 3.5 character times have passed
  since the last received byte (1.75 ms above 19200 baud), clears stale input
  (reported as *discarded*) and sends.
* End of reply: as soon as the expected length is known (from the function code
  and byte count) or, for unknown functions, after an inter-character silence of
  max(20 ms, 4 × 3.5 char) - generous because USB adapters deliver bytes in bursts.

## Modbus TCP

ADU: MBAP `[transaction id 2B][protocol 0 2B][length 2B][unit 1B]` + PDU.

* Transaction id increments per request; replies with an old id (late answers to
  an earlier timed-out request) are skipped.
* Unit ID 0-255. Many direct TCP devices answer on 1 or 255; gateways map the
  unit ID to the serial device address.
* TCP_NODELAY is set so small requests leave immediately.

## Supported Modbus functions

| FC | Function | Max count |
|---|---|---|
| 01 | Read Coils | 2000 |
| 02 | Read Discrete Inputs | 2000 |
| 03 | Read Holding Registers | 125 |
| 04 | Read Input Registers | 125 |
| 43/14 | Read Device Identification | - |

Addresses are the 0-based protocol addresses (holding register "40001" = 0).
Write functions and vendor-specific sequences come with the Unit ID manager
(Stage 4) and the HEX command builder (Stage 5).

## Read Device Identification (FC 43 / MEI 14)

Request `2B 0E 01 00` (basic objects, starting at object 0). Response objects:
0 VendorName, 1 ProductCode, 2 MajorMinorRevision (3-6 in regular/extended).
Used by the scanner on confirmed IDs; unsupported devices answer exception 01.
RTU replies have no length field for this function, so the end of frame is found by
the inter-character silence.

## Result states

`ok`, `exception` (Modbus exception reply - the device exists), `timeout`,
`crc-error`, `wrong-unit`, `invalid`, `link-error`. `device_responded` is true
only for `ok` and `exception`; the scanner (Stage 3) uses it to separate
confirmed devices from unverified IDs.

## Raw modes

RAW RS485 / RS232 / TCP open the same links without framing. Every TX/RX chunk is
kept as raw bytes with a timestamp; the interactive raw terminal is Stage 6.

## Serial port access

* One link per port inside the application, plus pyserial's OS lock
  (`exclusive=True`: flock on Linux/macOS; Windows COM ports are exclusive anyway).
* pyserial URLs work as port names, e.g. `loop://` (loopback, useful for testing)
  or `socket://host:port` / `rfc2217://host:port` for serial device servers.

## Why not pymodbus' client?

The client needs the exact raw bytes of every exchange, precise error classes for
scanning, RS485 RTS control, and must later send vendor-specific non-Modbus
packets on the same open port. pymodbus' client hides the transport and reconnects
on its own, so the project implements the (small) framing itself. pymodbus' server
is used in the tests as an independent reference device.
