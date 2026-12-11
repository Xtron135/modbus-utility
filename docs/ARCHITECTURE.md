# Architecture

```
run.sh / run.bat ─► main.py ─► modbus_utility.setup.bootstrap ──(valid)──► .venv python main.py ─► modbus_utility.ui.app
   find Python        old-syntax    platform_detector                          (MODBUS_UTILITY_BOOTSTRAPPED=1)
   3.11+              version gate  environment_checker
                                    dependency_manager
```

## Layers

| Package | Role | May import |
|---|---|---|
| `modbus_utility.setup` | First-run setup manager. **Standard library only** - runs with the system Python before dependencies exist. | stdlib |
| `modbus_utility.config` | Settings dataclasses, validation, atomic JSON persistence, user-data paths. Stdlib only. | `core.modes` |
| `modbus_utility.core` | Communication layer: links (`transport`, `raw_serial`, `raw_tcp`), Modbus framing/client, connection manager, serial port discovery. Never imports UI code. | `config`, pyserial |
| `modbus_utility.ui` | Textual screens/widgets. No protocol logic; blocking work runs in Textual workers (threads/async). | everything above |

## Startup sequence

1. Launcher finds Python 3.11+ and runs `main.py` with it.
2. `main.py` (Python-2-safe syntax at module level) rejects old interpreters with
   a readable message.
3. `bootstrap.run()` builds an `EnvironmentReport`; if not ready it offers
   Automatic / Manual / Quit; after a successful install it re-verifies.
4. `bootstrap.launch_app()` starts `main.py` again with `.venv`'s interpreter
   and `MODBUS_UTILITY_BOOTSTRAPPED=1`, so the second process skips the check
   and starts `ui.app.run_app()`. When `main.py` is run directly with the venv
   interpreter, the check runs in-process and the app starts without a second
   process.

## UI structure

* `ModbusUtilityApp` - global bindings (F1-F10, Q), settings store, event list,
  logging.
* `MainMenuScreen` - dashboard: mode list, mode details, connection status,
  event log. Adds the `narrow` class below 90 columns (stacked layout).
* `ConfigurationScreen(mode)` - serial or TCP form, validation, save; serial
  ports are enumerated in a worker thread.
* `ScannerScreen` - scan settings form, progress, results table, notes, CSV export.
* `ConnectionProfilesScreen` (modal) - save/load/delete named connection settings.
* `UnitIdScreen` (F9) - Unit ID change: form, preview, duplicate check, execution, result log.
* `ProfileManagerScreen` (F6), `ProfileEditorScreen`, `PathPromptScreen`, `NamePromptScreen` - profile library.
* `HexBuilderScreen` (F7) - template builder and sender.
* `RawTerminalScreen` (F4) - raw TX/RX terminal with decoded views.
* `HelpScreen`, `ConfirmScreen` (modals).

## Communication layer (Stage 2)

```
UI (ConfigurationScreen) ──► ConnectionManager ──► Link (SerialLink | TcpLink) ──► port / socket
                                   │                    ▲  TrafficRecord (TX/RX raw bytes)
                                   └─► ModbusClient ────┘  (RTU or TCP framing, modbus_protocol)
```

* `Link` = raw bytes only; reader thread (serial) or asyncio task (TCP) feeds an
  RX buffer; listeners get every chunk unchanged (traffic monitor, later the raw terminal).
* `ModbusClient` serialises transactions with an asyncio lock and returns a
  `TransactionResult` (raw TX/RX, timing, status) instead of raising for device problems.
* `ConnectionManager` owns the one active link, broadcasts `StateChange`s and
  turns an unexpected link death into the `lost` state.
* All of it runs on Textual's event loop; the UI starts connect/test operations as
  workers so the interface never freezes.

## Scanner (Stage 3)

`DeviceScanner` (core) is UI-free. It takes `ScanSettings` and either a connected
`ModbusClient` (`scan_client`) or a host list plus `TcpSettings` (`scan_hosts`,
one `TcpLink` per host). Results and progress are reported through callbacks
(`on_result`, `on_progress`); `stop()` ends the scan after the request in flight.
`ScannerScreen` runs it as a Textual worker and fills a `DataTable` live.
`analyse()` produces the post-scan notes (one device answering every ID,
collisions, gateway behaviour). `scan_export.export_csv()` writes the results.

## Persistence

`settings.json` (schema_version 1) in the user-data folder; written atomically
(temp file + fsync + rename). Unknown keys are ignored; invalid values fall back
to defaults per mode with warnings shown in the event log; unreadable files are
backed up, never silently discarded.

## Unit ID change (Stage 4)

```
DeviceProfile (config/device_profiles)  ──► build_plan() ──► IdChangePlan (all packets, masked previews)
        templates ─► command_builder.build()                       │
                                                                    ▼
UnitIdScreen ──► probe_unit() (duplicate check) ──► IdChangeExecutor.run() ──► ModbusClient.transact()/exchange()
                                                         │ steps in order, stop on failure
                                                         └─► verify(): read NEW id, compare data, check OLD id
```

* `command_builder` - whitelist template parser (HEX, quoted text, placeholders,
  number formats, checksums), `PasswordSpec` encoding, response patterns. Each
  `BuiltCommand` keeps segment boundaries, so password bytes can be masked.
* `ModbusClient.transact(..., masked=...)` / `exchange()` pass the masked ranges
  to `Link.write()`. The link sets `TrafficRecord.masked`, and while a secret is
  being sent it masks the same bytes when they are echoed in received data.
* `device_id_manager` builds everything before sending (`PlanError` lists every
  problem), runs the steps, and reports `IdChangeOutcome` states:
  verified / verify-failed / unverified / step-failed / stopped.

## Profiles, builder, raw terminal (Stages 5-6)

* `config/device_profiles` - dataclasses, `profile_from_dict()` validation
  (errors and warnings), `DeviceProfileStore` (user folder plus read-only
  `profiles/examples`, atomic writes, import/export, duplicate).
* `ConnectionManager.packet_client()` - a `ModbusClient` usable on raw links too
  (replies end at an inter-byte gap), used by the HEX builder.
* `core/data_decoder` - TX encoders and RX views (byte/word order). Pure functions.
* `core/raw_session` - joins RX chunks into packets by gap, counters, history.
  The app passes every traffic chunk to a screen's `traffic_batch()`.

## Simulation (Stage 7)

`core/simulator.SimulatedLink` is a `Link` whose "device" runs in-process:
`SimBus` emulates Modbus RTU/TCP units 1, 5 and 17 (FC01-06, 16, 43 and vendor
FC41h), and `echo` serves the raw modes. `ConnectionManager(simulate=True)`
(the `--simulate` flag) creates these links instead of serial ports and sockets.
Everything above the link is the production code path.
