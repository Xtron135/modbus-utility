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
Write functions (FC06, FC16) and vendor-specific packets are sent only by the
Unit ID manager (F9) and the HEX command builder (F7), always after a preview
and a confirmation. The scanner and the test read never write.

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
kept as raw bytes with a timestamp. The raw terminal (F4) joins received chunks
into packets: a new packet starts when the gap since the last chunk exceeds the
configured RX gap. Serial reads arrive in driver-sized pieces, so a gap of 2-4
character times plus USB latency (20-50 ms) works for most devices.

## Unit ID change and vendor packets

* Modbus defines **no** Unit ID change function. Writing the ID is always a
  vendor-specific procedure:
  - a register write (FC06/FC16),
  - often preceded by an unlock/password write,
  - often followed by a "save to EEPROM" command and/or a restart.
* Profile steps use the same client as reads:
  - Modbus steps (`modbus_write`, `read`, `raw` with `frame: modbus`) are framed by
    `ModbusClient.transact()`: Unit ID + CRC on RTU, MBAP header on TCP.
  - Complete vendor packets (`frame: none`) go through `ModbusClient.exchange()`.
    It sends the bytes unchanged. The reply ends at the first inter-frame gap on RTU,
    or at the MBAP length (or a gap) on TCP.
* RTU broadcast (Unit 0) gets no reply by definition. The tool does not wait for one.
* Verification reads the new ID and accepts only a normal (non-exception) reply.
  Gateway exceptions 0Ah/0Bh mean "no device" everywhere in the program.
* On Modbus TCP the Unit ID usually addresses devices behind a gateway. A
  native TCP device often ignores it, so changing it may have no visible effect.
  The IP address is never changed by this tool.

## Password masking

`Link.write(data, masked=ranges)` records which TX bytes are secret. While such
a packet is being exchanged, the link also masks the same byte sequence when it
appears in received data, because many devices echo FC06 writes. Displays render
masked bytes as `**`. The original bytes still go on the wire unchanged, and
checksums are calculated over the real password.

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
