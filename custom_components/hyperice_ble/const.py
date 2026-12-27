"""Constants for the Hyperice BLE integration."""

from enum import StrEnum

DOMAIN = "hyperice_ble"
MANUFACTURER = "Hyperice"
MODEL_VENOM_2_NAME = "Venom 2"

CONF_DISPLAY_SUFFIX = "display_suffix"
CONF_MODE = "mode"
CONF_OFFLINE_INPUT = "offline_input"
CONF_REDIRECT_URL = "redirect_url"
CONF_SESSION_GREETING = "session_greeting"

SERVICE_START_ROUTINE = "start_routine"
ATTR_DURATION_MINUTES = "duration_minutes"
ATTR_HEAT = "heat"
ATTR_VIBRATION = "vibration"

# Timing intervals in seconds.
COMMAND_TIMEOUT = 10.0
GREETING_REJECTED_RETRY = 300.0
GREETING_SHORT_SESSION_THRESHOLD = 4.2
READ_ONLY_POLL_INTERVAL = 30.0
RECONNECT_MIN = 5.0
RECONNECT_MAX = 60.0
RSSI_REPORT_INTERVAL = 30.0
STABLE_SESSION = 15.0
IN_RANGE_TIMEOUT = 90.0


class Mode(StrEnum):
    """Operating mode of a configured Hyperice wrap."""

    READ_ONLY = "read_only"
    CONTROL = "control"


DEFAULT_MODE = Mode.READ_ONLY


def device_title(display_suffix: str | None) -> str:
    """Return the human-readable title for a Venom 2 wrap."""
    if display_suffix:
        return f"{MODEL_VENOM_2_NAME} ({display_suffix})"
    return MODEL_VENOM_2_NAME
