# Hyperice Venom Bluetooth Protocol Notes

This document summarizes the Bluetooth Low Energy protocol implemented by `ha-hyperice-ble`. Every statement distinguishes what was observed on retail hardware (**Hyperice Venom 2 Back**, Model `22000 001-00`, firmware `1.9.6`, recorded `2026-12-26` and replayed in `tests/fixtures/`) from static protocol notes for untested models.

## Advertising and discovery

When powered on and unconnected, Venom 2 Back transmits a **29-byte** connectable `ADV_IND` packet every **`312.5 ms` (`500 * 0.625 ms`) plus `0..10 ms` `advDelay`**, with an empty `0-byte` scan response (`SCAN_RSP`):

```text
02 01 06                         Flags: 0x06 (LE General Discoverable)
03 03 0a 18                      Complete 16-bit Service UUIDs: 0x180A
0a ff ba 08 0d <mac_le: 6 B>     Manufacturer Data: Company 0x08BA (2234),
                                 model 13 (0x0D = Venom 2), 6-byte address LE
08 09 56 65 6e 6f 6d 20 32       Complete Local Name: "Venom 2"
```

- **Single central:** While a Bluetooth central is connected, the wrap stops advertising until that connection closes.
- **Idle shutoff:** If powered on in `idle` state without starting a session, the wrap powers off automatically after about nine minutes (`~530 s`).
- **18V charger cutoff:** Plugging in the 18V DC charger emits `state = 0x03` (`charging`), closes any open BLE connection `~66 ms` later, and keeps the radio off while charging.

## GATT table (Venom 2 Back, firmware `1.9.6`)

The wrap uses unencrypted `Security Mode 1, Level 1` (no OS pairing or bonding) and exposes one GATT characteristic per setting or reading with raw little-endian values and no framing header or checksum:

| Service / Characteristic | Properties | Width | Meaning |
| --- | --- | --- | --- |
| **`b8690000-e392-4446-8ee4-ebdacad66d4d`** | Primary | — | Venom 2 control and telemetry service |
| `b8690001-e392-4446-8ee4-ebdacad66d4d` | `read, write, notify` | `u8` | Heat level: `0=off`, `1=low (45 °C / 113 °F)`, `2=medium (50 °C / 122 °F)`, `3=high (55 °C / 131 °F)` |
| `b8690002-e392-4446-8ee4-ebdacad66d4d` | `read, notify` | `u16le` | Measured wrap temperature in **`0.1 °F`**, notified at `1.0 Hz` (`0x02C2` = `70.6 °F` ambient; `0x046A` = `113.0 °F` / `45.0 °C` at Level 1 steady state) |
| `b8690003-e392-4446-8ee4-ebdacad66d4d` | `read, notify` | `u16le` | Read-only status register (`0x0000` cold, `0x0019` after heating); never written |
| `b8690004-e392-4446-8ee4-ebdacad66d4d` | `read, write, notify` | `u16le` | Remaining session time in seconds (`300..1800`, default `900`); notifies `1.0 Hz` countdown while `running` |
| `b8690005-e392-4446-8ee4-ebdacad66d4d` | `read, write, notify` | `u8` | Session state: `0=initializing` (app note), `1=idle` (pause/stop), `2=running` (start/resume), `3=charging` |
| `b8690006-e392-4446-8ee4-ebdacad66d4d` | `read, notify` | `u8` | Read-only status register (`0x00`); never written |
| `b8690007-e392-4446-8ee4-ebdacad66d4d` | `read, write, notify` | `u8` | Fault code: `0=none` (observed); `1=low_battery`, `2=sensor_out_of_bounds`, `3=sensor_not_changing`, `4=unknown_fault` (from app reference) |
| `b869000a-e392-4446-8ee4-ebdacad66d4d` | `read, write, notify` | `u8` | Vibration pattern: `0=off`, `1=steady`, `2=intermittent`, `3=pattern` |
| **`0000180a-0000-1000-8000-00805f9b34fb`** | Primary | — | Device Information Service |
| `00002a26-0000-1000-8000-00805f9b34fb` | `read` | UTF-8 | Firmware revision (`"1.9.6"`) |
| **`0000fee0-0000-1000-8000-00805f9b34fb`** | Primary | — | Session greeting and firmware update service |
| `0000fee2-0000-1000-8000-00805f9b34fb` | `write, notify` | `16 B` | Session greeting (`ATT_WRITE_REQ` within `3.37 s` of connect) |
| `0000fee1-0000-1000-8000-00805f9b34fb` | `read, write, notify` | `8 B / 4 B` | Read returns an 8-byte hardware ID; writing `ef be ad de` enters firmware update mode (**refused by `ha-hyperice-ble`**) |
| **`0000180f-0000-1000-8000-00805f9b34fb`** | Primary | — | Battery Service |
| `00002a19-0000-1000-8000-00805f9b34fb` | `read, notify` | `u8` | Battery percentage (`0..100 %`); dips under active heater/motor load and rebounds on `idle` |

## Session greeting (`0xFEE2`) and `3.37 s` timeout

- Right after connecting, all readable characteristics can be read for **`~3.37 seconds`** (`3.367 s` measured in `venom2_gatt_and_timeout.json`). Read-only mode reads the state within `~1.5 s` and disconnects cleanly without writing anything.
- To hold a persistent notification and control session open past `3.37 s`, the client writes a **16-byte session greeting** (`ATT_WRITE_REQ`, Write With Response) to `0000fee2-0000-1000-8000-00805f9b34fb`. Because the 8-byte prefix is chosen by the client rather than requested by the wrap, a 16-byte greeting computed once during setup (from the owner's one-time Hyperice sign-in or pasted by the owner) remains valid across subsequent local sessions (`venom2_session_greeting.json`).

## Mid-session connection loss

If the Bluetooth connection drops while `b8690005` is `2` (`running`), **heating and vibration continue on the wrap** until `b8690004` counts down to `0` (`venom2_session_greeting.json`). Never rely on disconnecting Bluetooth to turn off heat.

## Untested Venom Go notes (static app reading only)

`ha-hyperice-ble` does **not** enable or claim support for **Venom Go** (`0x08BA` model `14`), as no physical Venom Go hardware has been tested. Static app notes indicate Venom Go uses a separate `6e69XXXX-4c2c-a68f-8345-b3cc783fb113` characteristic family where state `0x01` is `waiting` (waiting for magnetic pad attachment), shifting `idle` to `0x02`, `running` to `0x03`, and `sleeping` to `0x04`.
