# Changelog

## 0.2.0, 2026-12-26

- **One-time Hyperice sign-in at setup (`hyperice_account.py`):** replaces manual Bluetooth packet-log inspection with a built-in setup menu offering direct Hyperice email/password sign-in, browser PKCE sign-in for Google, Apple, or two-factor accounts, pasting an existing 32-character greeting, or zero-login read-only mode. Email, password, OAuth tokens, and the model key are discarded immediately after computing the wrap's 16-byte `0xFEE2` greeting and logging out; all operation afterward stays on local Bluetooth.
- **Live physical button-press confirmation (`verify.py`):** before enabling local heating/vibration controls (and optionally in read-only mode), Home Assistant connects over Bluetooth and waits up to 30 seconds for a physical press of the pod's vibration (wavy) or heat button, verifying both physical possession of the wrap and greeting acceptance while restoring the prior idle LED state afterward.

## 0.1.0, 2026-12-26

First release.

- **Hyperice Venom 2 wraps (`manufacturer_id: 2234`, model `13`):** automatic Bluetooth discovery through ESPHome Bluetooth proxies and local adapters, naming each wrap by its 6-character identifier (`Venom 2 (CCBBAA)`).
- **Read-only mode (default, no session greeting needed):** connects briefly while the wrap is powered on, reads firmware revision (`0x2A26`), battery level (`0x2A19`), live wrap temperature (`b8690002` in `0.1 °F`, converted to `°C` or `°F` by Home Assistant), session state (`b8690005`), heat setting (`b8690001`), vibration setting (`b869000a`), remaining time (`b8690004`), and fault state (`b8690007`), and disconnects cleanly without writing to the wrap.
- **Local control mode (with the owner's 16-byte `0xFEE2` session greeting):** keeps a persistent notification session open while the wrap is awake, reflects physical pod Heat and Vibration button presses within `~250 ms`, streams `1 Hz` wrap temperature and remaining-time countdown, and adds `Heat level`, `Vibration pattern`, `Session duration` (`5..30 min` in `5 min` steps), `Start session`, `Pause session`, `Stop session`, and the `hyperice_ble.start_routine` service action.
- **Battery load-sag handling:** holds the resting battery reading while the heater and motors are active (`running`) so transient voltage sag under load does not skew battery history, updating immediately on `idle`, `charging`, or a `low_battery` fault.
- **Thermal and firmware safety:** enforces the app's `5..30 minute` duration and `0..3` heat/vibration bounds, refuses writes to firmware-update (`0xFEE1`, `0xFE59`) and read-only status registers (`b8690002`, `b8690003`, `b8690006`), and documents on-device mid-session disconnect and 18V charger behavior.
- **Diagnostics download:** includes GATT service/characteristic layout, operating counters, and current sensor values with Bluetooth addresses, device suffixes, and session greetings redacted.
- Verified on retail **Hyperice Venom 2 Back** (firmware `1.9.6`) and tested against Home Assistant `2026.10.4` and `2026.12.3`.
