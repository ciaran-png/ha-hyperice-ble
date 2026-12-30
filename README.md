# Hyperice BLE for Home Assistant

[![HACS: custom repository](https://img.shields.io/badge/HACS-custom%20repository-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Validate](https://github.com/ciaran-png/ha-hyperice-ble/actions/workflows/validate.yml/badge.svg)](https://github.com/ciaran-png/ha-hyperice-ble/actions/workflows/validate.yml)
[![Tests](https://github.com/ciaran-png/ha-hyperice-ble/actions/workflows/ci.yml/badge.svg)](https://github.com/ciaran-png/ha-hyperice-ble/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Local Bluetooth integration for **Hyperice Venom 2** heat-and-vibration wraps: live wrap temperature (`0.1 °F` / `°C` precision), battery level, remaining session time, physical button updates, and optional local heat, vibration, duration, start, pause, and stop controls. After setup, Home Assistant communicates directly over Bluetooth with zero cloud polling—either in zero-login **Read-only** mode, or in **Local control** mode via a one-time Hyperice sign-in (credentials and tokens are discarded immediately) plus a live physical button press on the wrap in your hands.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-dark.png">
    <img src="docs/images/dashboard-light.png" alt="Home Assistant dashboard for a Hyperice Venom 2 wrap showing live wrap temperature, target temperature, heating state, remaining time, heat and vibration controls, duration, start/pause/stop buttons, and battery" width="860">
  </picture>
  <br>
  <sub>All screenshots show simulated Venom 2 wraps with placeholder addresses and values; the underlying GATT registers, live temperature curve, and button notifications were verified on retail Venom 2 Back hardware (<a href="#how-well-is-it-tested">How well is it tested?</a>).</sub>
</p>

## Contents

- [Two ways to use a wrap](#two-ways-to-use-a-wrap)
- [How well is it tested?](#how-well-is-it-tested)
- [Screenshots](#screenshots)
- [Requirements](#requirements)
- [Installation](#installation)
- [Setup](#setup)
- [Entities](#entities)
- [Actions](#actions)
- [Example automations](#example-automations)
- [Thermal safety and what is sent to the wrap](#thermal-safety-and-what-is-sent-to-the-wrap)
- [Limitations](#limitations)
- [Troubleshooting](#troubleshooting)
- [Help verify your wrap](#help-verify-your-wrap)
- [Development](#development)
- [Credits](#credits)
- [License and disclaimer](#license-and-disclaimer)

## Two ways to use a wrap

You choose how to set up the wrap when adding it, and can switch modes anytime under **Configure**.

| | Read-only mode | Local control mode |
| --- | --- | --- |
| **For** | Monitoring temperature, battery, and session state with no account sign-in | Controlling heat, vibration, duration, start, pause, and stop from Home Assistant |
| **How** | Connects briefly every 30 seconds while the wrap is powered on, reads all sensors inside the `3.37 s` open window, and disconnects | Writes your wrap's 16-byte `0xFEE2` greeting on connect and keeps live notifications open while the wrap is on |
| **Setup** | Optional button-press check on the wrap, or add immediately | Sign in to Hyperice once (email/password or browser SSO link for Google/Apple/2FA—password, tokens, and model key are discarded immediately) or paste an existing 32-character greeting, then press the vibration or heat button on the wrap to confirm it is yours |
| **You get** | Live wrap temperature, target temperature, battery, remaining time, session state, heat setting, vibration setting, fault, connectivity | Live `1 Hz` wrap temperature and countdown, physical button updates within `~250 ms`, plus Heat, Vibration, Duration, Start, Pause, Stop, and `hyperice_ble.start_routine` |
| **Sent to the wrap** | Nothing (zero writes) | Session greeting (`0xFEE2`) and user heat, vibration, duration, and state writes |

## How well is it tested?

All Bluetooth hardware results below come from one retail **Hyperice Venom 2 Back** (Model `22000 001-00`, firmware `1.9.6`), recorded on `2026-12-26` and replayed in the automated test suite (`tests/fixtures/`).

**Verified on hardware (Venom 2 Back, firmware `1.9.6`)**

| Area | Result |
| --- | --- |
| Discovery | `29-byte` connectable `ADV_IND` every `312.5 ms` (`+0..10 ms` `advDelay`) with Company ID `0x08BA` (`2234`), model `13` (`0x0D`), 6-byte device address, Service `0x180A`, and name `"Venom 2"` |
| Read-only window | Without `0xFEE2`, all GATT characteristics read cleanly on connect and the peripheral closes the link at `3.367 s` |
| Local control session | Writing the wrap's 16-byte `0xFEE2` greeting held the session open (`12.67 s+` and full multi-minute runs) across repeated reconnects, including after the Hyperice app connected in between |
| Live wrap temperature | Characteristic `b8690002` streamed `1.0 Hz` temperature in `0.1 °F`: `70.6 °F` (`21.4 °C`) at room temperature, `113.0 °F` (`45.0 °C`) at Level 1 steady state, and `92.3 -> 90.3 °F` during cooldown |
| Controls and echoes | Every `ATT_WRITE_REQ` across Heat (`0..3`), Vibration (`0..3`), Duration (`300..1800 s` in `300 s` steps), Start (`0x02`), and Pause/Stop (`0x01`) echoed an `ATT_NOTIFY` within `35–65 ms` |
| Physical pod buttons | Pressing the pod's Heat (`1 -> 2 -> 3`) and Vibration (`steady -> intermittent -> pattern`) buttons pushed BLE notifications within `~200–260 ms` (used by setup's live physical ownership check) |
| Battery under load | `0x2A19` dipped `100% -> 40%` under heater and motor load while `running` and returned to `93%` on `idle`; the integration holds resting battery during `running` so graphs stay steady |
| Mid-session disconnect | Dropping Bluetooth while `running` left heating (`113.0 °F`) and countdown (`853 -> 751 s`) running on the wrap until stopped or expired |
| 18V charger cutoff | Plugging in the 18V charger notified `state = 0x03` (`charging`), closed BLE `+66 ms` later, and stopped advertising while charging |

**Not tested on hardware yet**

- **One-time Hyperice account sign-in (`hyperice_account.py`):** implemented from `com.hyperice.app` `v2.8.1`'s Okta OAuth2 PKCE configuration, `v1/auth/okta-token-exchange`, and `v1/device/salts` schemas and unit-tested against mocked responses; live sign-in against `auth.hyperice.com` has not yet been exercised from Home Assistant. If Okta requires SSO or two-factor authentication, use **Sign in with a browser link** or **Paste a greeting you already have**.
- **Venom 2 Leg (`22100 001-00`) and Venom 2 Shoulder (`22200 001-21/22`):** the Hyperice app uses the same `Venom 2` (`model 13`) entry and GATT layout for Back, Leg, and Shoulder, but physical Leg and Shoulder wraps have not been tested yet.
- **Venom Go (`model 14`):** uses a separate `6e69...` GATT service in static protocol notes ([docs/protocol.md](docs/protocol.md)) and is **not** enabled or claimed as supported.
- **Fault codes `1..4`** (`low_battery`, `sensor_out_of_bounds`, `sensor_not_changing`, `unknown_fault`): only `0` (`none`) occurred on the healthy retail unit; fault labels come from the Hyperice app.
- **Firmware revisions newer than `1.9.6`.**

## Screenshots

All screenshots below come from simulated Venom 2 wraps in Home Assistant.

**Discovery.** Powered-on wraps within Bluetooth range appear automatically under *Discovered*, named by their 6-character identifier.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/discovery-dark.png">
    <img src="docs/images/discovery-light.png" alt="Two discovered Hyperice Venom 2 wraps shown under Discovered in Home Assistant" width="760">
  </picture>
</p>

**Local control mode**, with Heat level, Vibration pattern, Session duration, Start, Pause, Stop, live Wrap temperature, Remaining time, and Battery.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/device-control-dark.png">
    <img src="docs/images/device-control-light.png" alt="Device page of a Hyperice Venom 2 wrap in local control mode showing controls, sensors, and diagnostic entities" width="760">
  </picture>
</p>

**Read-only mode**, reading Wrap temperature, Battery, Session state, Heat setting, Vibration setting, and Remaining time with zero writes to the wrap.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/device-read-only-dark.png">
    <img src="docs/images/device-read-only-light.png" alt="Device page of a Hyperice Venom 2 wrap in read-only mode showing sensors and diagnostic entities" width="760">
  </picture>
</p>

## Requirements

- Home Assistant `2026.10.0` or newer with Bluetooth enabled (a local adapter or an [ESPHome Bluetooth proxy](https://esphome.io/projects/?type=bluetooth) with `active: true`).
- A **Hyperice Venom 2** wrap (Venom 2 Back verified on hardware; first-generation non-Bluetooth Venom wraps have no radio).

## Installation

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ciaran-png&repository=ha-hyperice-ble&category=integration)

On Home Assistant 2026.11 and newer, with the built-in Marketplace:

1. Go to **Settings > Marketplace**, choose **Add from link** and enter `https://github.com/ciaran-png/ha-hyperice-ble` (or click the button above). Home Assistant asks you to connect a GitHub account for repositories outside the catalog.
2. Install **Hyperice BLE**. Home Assistant goes straight to its setup. No restart is needed, unless it asks for one.

On Home Assistant 2026.10, with HACS:

1. Open **HACS** in Home Assistant, add `https://github.com/ciaran-png/ha-hyperice-ble` as a custom repository of category **Integration** (or click the button above), and install **Hyperice BLE**.
2. Restart Home Assistant.

## Setup

1. Unplug the 18V charger from the wrap and press its power button so the blue indicator blinks. (Close the Hyperice phone app so it does not grab the single Bluetooth slot.)
2. Go to **Settings -> Devices & services**: Home Assistant discovers `Venom 2 (<6-char ID>)` automatically, or click **Add Integration -> Hyperice BLE**.
3. Choose how to set up the wrap:
   - **Sign in to Hyperice once (local control):** enter your Hyperice email and password once. Home Assistant computes the 16-byte Bluetooth greeting for this wrap, logs out, and immediately forgets your password, tokens, and model key.
   - **Sign in with a browser link:** if your Hyperice account uses Google, Apple, or two-factor sign-in, open the sign-in link in your browser and paste the `com.okta.hyperice:/login?code=...` redirect URL.
   - **Paste a greeting you already have:** paste a saved 32-character hexadecimal `0xFEE2` greeting with zero network requests.
   - **Read-only (no sign-in needed):** read wrap temperature, battery, remaining time, and state locally with zero writes.
4. **Confirm on the wrap:** before enabling local heating/vibration controls (and optionally in read-only mode), Home Assistant connects over Bluetooth and waits up to 30 seconds for you to **press the vibration (wavy) button or heat button once on the Venom 2 pod**, restoring the idle LED state right after confirming so you never add a neighbor's or roommate's wrap by mistake.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/setup-mode-dark.png">
    <img src="docs/images/setup-mode-light.png" alt="Setup menu showing signal strength, Bluetooth proxy name, Bluetooth address, and four setup choices" width="560">
  </picture>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/setup-login-dark.png">
    <img src="docs/images/setup-login-light.png" alt="One-time Hyperice sign-in dialog explaining that credentials and tokens are discarded right after computing the Bluetooth greeting" width="560">
  </picture>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/setup-verify-dark.png">
    <img src="docs/images/setup-verify-light.png" alt="Live Bluetooth verification dialog asking the user to press the vibration or heat button once on the Venom 2 wrap" width="560">
  </picture>
</p>

## Entities

### Both modes

| Entity | Type | Notes |
| --- | --- | --- |
| Battery | Sensor, % | Holds the resting idle reading while heater/motors run so load sag does not skew history |
| Wrap temperature | Sensor, °F | Live `0.1 °F` (`1 Hz` in control mode) reading from `b8690002`, converted to your Home Assistant temperature unit |
| Target temperature | Sensor, °C | `45 °C` (`113 °F`), `50 °C` (`122 °F`), `55 °C` (`131 °F`), or unknown when heat is off |
| Remaining time | Sensor, s | Remaining or staged session seconds (`1 Hz` countdown while running) |
| Session state | Sensor | `Initializing`, `Idle`, `Running`, or `Charging` |
| Heating | Binary sensor | On while `Session state` is `Running` and heat is above `Off` |
| Connectivity | Binary sensor | Diagnostic; on while an active GATT session is open |
| Charging | Binary sensor | Diagnostic; turns on when the 18V charger is plugged in |
| Fault | Sensor | Diagnostic; `None`, `Low battery`, `Temperature sensor out of bounds`, `Temperature sensor not changing`, `Unknown fault` |
| Signal strength | Sensor, dBm | Diagnostic, disabled by default |
| Last sync | Sensor, time | Diagnostic, disabled by default |

### Read-only mode only

| Entity | Type | Notes |
| --- | --- | --- |
| Heat setting | Sensor | `Off`, `Low (45 °C)`, `Medium (50 °C)`, or `High (55 °C)` |
| Vibration setting | Sensor | `Off`, `Steady`, `Intermittent`, or `Pattern` |

### Local control mode only

| Entity | Type | Notes |
| --- | --- | --- |
| Heat level | Select | Sets `Off`, `Low (45 °C)`, `Medium (50 °C)`, or `High (55 °C)` |
| Vibration pattern | Select | Sets `Off`, `Steady`, `Intermittent`, or `Pattern` |
| Session duration | Number, min | Slider from `5` to `30` minutes in `5`-minute steps |
| Start session | Button | Starts or resumes the session (requires heat or vibration enabled) |
| Pause session | Button | Pauses heating, vibration, and countdown while keeping staged settings |
| Stop session | Button | Sets heat and vibration to `Off` and returns the wrap to `Idle` |

## Actions

`hyperice_ble.start_routine` configures duration, heat, and vibration and starts the wrap in a single call (local control mode):

```yaml
action: hyperice_ble.start_routine
data:
  device_id: 0123456789abcdef0123456789abcdef
  heat: low
  vibration: steady
  duration_minutes: 15
```

## Example automations

Notify when a pre-heated wrap reaches target temperature:

```yaml
alias: Venom 2 ready at 44 C
triggers:
  - trigger: numeric_state
    entity_id: sensor.venom_2_ccbbaa_wrap_temperature
    above: 111
conditions:
  - condition: state
    entity_id: binary_sensor.venom_2_ccbbaa_heating
    state: "on"
actions:
  - action: notify.mobile_app_phone
    data:
      message: "Venom 2 wrap is warm and ready."
```

## Thermal safety and what is sent to the wrap

Because a Venom 2 wrap heats up to **`55 °C` (`131 °F`)**, follow Hyperice's safety instructions at all times (never leave a heating wrap unattended, never sleep while wearing it, and avoid high heat on bare skin):

- **Physical button confirmation before control:** Setup requires a live physical press of the pod's vibration or heat button before saving local heating/vibration control, preventing accidental control of another wrap in range.
- **On-device disconnect behavior:** If Bluetooth disconnects mid-session, **the wrap continues heating on its internal timer** until `Remaining time` reaches `0`. Never rely on turning off Bluetooth or unloading the integration to stop heat—use `Stop session` or the physical power button.
- **Strict range limits:** `ha-hyperice-ble` only sends heat values `0..3` and durations `300..1800 s` (`5..30 min`), matching the official app.
- **Refused non-user registers:** Writes to firmware-update characteristics (`0xFEE1`, `0xFE59`, `8ec90002-...`) and read-only status registers (`b8690002`, `b8690003`, `b8690006`) are hard-blocked in `custom_components/hyperice_ble/protocol/`.

## Limitations

- **Wake button required:** When powered off, after ~9 minutes idle, or while plugged into its 18V charger, the wrap turns its Bluetooth radio completely off. You must press the physical power button on the pod before Bluetooth can connect.
- **One connection at a time:** Close the Hyperice app on your phone while Home Assistant is using the wrap in local control mode.

## Troubleshooting

- **Wrap not found during setup:** Unplug the 18V charger, press the pod's power button so the blue LED blinks, and ensure the Hyperice phone app is closed.
- **No button press detected during verification:** Make sure the blue LED on the pod is blinking (not solid off or on the charger), then tap the wavy vibration button or heat button once while the spinner is shown.
- **Repair notice *"closed the session after receiving the greeting"*:** Open **Configure** on the integration entry and run **Sign in to Hyperice once** (or **Sign in with a browser link**) to refresh the greeting for this wrap.

## Help verify your wrap

If you try `ha-hyperice-ble` with a **Venom 2 Leg**, **Venom 2 Shoulder**, another Venom 2 firmware version, or want to report an issue:

- Submit a [Device report](https://github.com/ciaran-png/ha-hyperice-ble/issues/new?template=device_report.yml)
- Or open an issue from [the issue tracker](https://github.com/ciaran-png/ha-hyperice-ble/issues/new/choose)

When you click **Download diagnostics** on the device page in Home Assistant, Bluetooth addresses, the 6-character suffix, and your `session_greeting` are automatically redacted.

## Development

```bash
python -m pip install -r requirements_test.txt
ruff check .
ruff format --check .
pytest --cov=custom_components.hyperice_ble --cov-report=term-missing
python scripts/audit_no_secrets.py
```

Protocol details are in [docs/protocol.md](docs/protocol.md), and release notes are in [CHANGELOG.md](CHANGELOG.md).

## Credits

- [Taxom/pyhypervolt](https://github.com/Taxom/pyhypervolt) (MIT License) for earlier community protocol documentation on the Hyperice Hypervolt 2 massager, referenced for comparison in [docs/protocol.md](docs/protocol.md).

## License and disclaimer

Released under the [MIT License](LICENSE). Not affiliated with, endorsed by, or sponsored by Hyperice, Inc. Use at your own risk and always follow the manufacturer's thermal safety instructions.
