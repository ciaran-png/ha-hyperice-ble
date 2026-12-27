"""Protocol constants and enumerations for Hyperice Venom 2 Bluetooth GATT."""

from enum import IntEnum, StrEnum

# Bluetooth SIG Company ID advertised by modern Hyperice devices.
HYPERICE_MANUFACTURER_ID = 0x08BA  # 2234

# First byte of manufacturer data (0x08BA) identifying the product family.
MODEL_VENOM_2 = 13
MODEL_VENOM_GO = 14

ADVERTISED_NAME_VENOM_2 = "Venom 2"
DFU_NAME_SUFFIX = "DfuTarg"

# Standard Bluetooth GATT services and characteristics.
UUID_DEVICE_INFO_SERVICE = "0000180a-0000-1000-8000-00805f9b34fb"
UUID_FIRMWARE_REVISION = "00002a26-0000-1000-8000-00805f9b34fb"
UUID_BATTERY_SERVICE = "0000180f-0000-1000-8000-00805f9b34fb"
UUID_BATTERY_LEVEL = "00002a19-0000-1000-8000-00805f9b34fb"
UUID_NORDIC_DFU_SERVICE = "0000fe59-0000-1000-8000-00805f9b34fb"
UUID_NORDIC_BUTTONLESS_DFU = "8ec90002-f315-4f60-9fb8-838830daea50"

# Hyperice session greeting and firmware-update characteristics (service 0xFEE0).
UUID_SESSION_SERVICE = "0000fee0-0000-1000-8000-00805f9b34fb"
UUID_DFU_TRIGGER = "0000fee1-0000-1000-8000-00805f9b34fb"
UUID_SESSION_GREETING = "0000fee2-0000-1000-8000-00805f9b34fb"

# 4-byte little-endian firmware-update mode trigger refused by user controls.
FIRMWARE_UPDATE_MODE_BYTES = b"\xef\xbe\xad\xde"
MODEL_KEY_LENGTH = 16
GREETING_PREFIX_LENGTH = 8
SESSION_GREETING_LENGTH = 16
SESSION_GREETING_TIMEOUT_SECONDS = 3.37
GREETING_DIGEST_INDICES: tuple[int, ...] = (29, 6, 14, 20, 0, 11, 28, 18)

# Venom 2 primary service and characteristics (verified on retail FW 1.9.6).
UUID_VENOM2_SERVICE = "b8690000-e392-4446-8ee4-ebdacad66d4d"
UUID_VENOM2_HEAT = "b8690001-e392-4446-8ee4-ebdacad66d4d"
UUID_VENOM2_MEASURED_TEMP = "b8690002-e392-4446-8ee4-ebdacad66d4d"
UUID_VENOM2_STATUS_0003 = "b8690003-e392-4446-8ee4-ebdacad66d4d"
UUID_VENOM2_REMAINING_TIME = "b8690004-e392-4446-8ee4-ebdacad66d4d"
UUID_VENOM2_STATE = "b8690005-e392-4446-8ee4-ebdacad66d4d"
UUID_VENOM2_STATUS_0006 = "b8690006-e392-4446-8ee4-ebdacad66d4d"
UUID_VENOM2_FAULT = "b8690007-e392-4446-8ee4-ebdacad66d4d"
UUID_VENOM2_VIBRATION = "b869000a-e392-4446-8ee4-ebdacad66d4d"

VENOM2_NOTIFY_UUIDS: tuple[str, ...] = (
    UUID_VENOM2_STATE,
    UUID_BATTERY_LEVEL,
    UUID_VENOM2_REMAINING_TIME,
    UUID_VENOM2_HEAT,
    UUID_VENOM2_VIBRATION,
    UUID_VENOM2_FAULT,
    UUID_VENOM2_MEASURED_TEMP,
)

VENOM2_READ_UUIDS: tuple[str, ...] = (
    UUID_FIRMWARE_REVISION,
    UUID_VENOM2_STATE,
    UUID_BATTERY_LEVEL,
    UUID_VENOM2_REMAINING_TIME,
    UUID_VENOM2_HEAT,
    UUID_VENOM2_VIBRATION,
    UUID_VENOM2_FAULT,
    UUID_VENOM2_MEASURED_TEMP,
)

# Characteristics that user controls must never write to.
NON_USER_WRITE_UUIDS: frozenset[str] = frozenset(
    {
        UUID_DFU_TRIGGER,
        UUID_NORDIC_DFU_SERVICE,
        UUID_NORDIC_BUTTONLESS_DFU,
        UUID_VENOM2_MEASURED_TEMP,
        UUID_VENOM2_STATUS_0003,
        UUID_VENOM2_STATUS_0006,
        UUID_BATTERY_LEVEL,
        UUID_FIRMWARE_REVISION,
    }
)

ALLOWED_VENOM2_WRITE_UUIDS: frozenset[str] = frozenset(
    {
        UUID_SESSION_GREETING,
        UUID_VENOM2_HEAT,
        UUID_VENOM2_VIBRATION,
        UUID_VENOM2_REMAINING_TIME,
        UUID_VENOM2_STATE,
    }
)

MIN_DURATION_MINUTES = 5
MAX_DURATION_MINUTES = 30
DEFAULT_DURATION_MINUTES = 15
DURATION_STEP_MINUTES = 5
MIN_DURATION_SECONDS = MIN_DURATION_MINUTES * 60
MAX_DURATION_SECONDS = MAX_DURATION_MINUTES * 60
DEFAULT_DURATION_SECONDS = DEFAULT_DURATION_MINUTES * 60


class HeatChoice(StrEnum):
    """Heat setting names exposed in Home Assistant."""

    OFF = "off"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class VibrationChoice(StrEnum):
    """Vibration pattern names exposed in Home Assistant."""

    OFF = "off"
    STEADY = "steady"
    INTERMITTENT = "intermittent"
    PATTERN = "pattern"


class SessionState(StrEnum):
    """Operating state values reported by Venom 2 characteristic b8690005."""

    INITIALIZING = "initializing"
    IDLE = "idle"
    RUNNING = "running"
    CHARGING = "charging"


class FaultKind(StrEnum):
    """Fault values reported by Venom 2 characteristic b8690007."""

    NONE = "none"
    LOW_BATTERY = "low_battery"
    SENSOR_OUT_OF_BOUNDS = "sensor_out_of_bounds"
    SENSOR_NOT_CHANGING = "sensor_not_changing"
    UNKNOWN_FAULT = "unknown_fault"


class WireState(IntEnum):
    """Wire byte values on Venom 2 characteristic b8690005."""

    INITIALIZING = 0
    IDLE = 1
    RUNNING = 2
    CHARGING = 3


HEAT_TO_WIRE: dict[HeatChoice, int] = {
    HeatChoice.OFF: 0,
    HeatChoice.LOW: 1,
    HeatChoice.MEDIUM: 2,
    HeatChoice.HIGH: 3,
}
WIRE_TO_HEAT: dict[int, HeatChoice] = {v: k for k, v in HEAT_TO_WIRE.items()}

HEAT_TARGET_CELSIUS: dict[HeatChoice, int | None] = {
    HeatChoice.OFF: None,
    HeatChoice.LOW: 45,
    HeatChoice.MEDIUM: 50,
    HeatChoice.HIGH: 55,
}

VIBRATION_TO_WIRE: dict[VibrationChoice, int] = {
    VibrationChoice.OFF: 0,
    VibrationChoice.STEADY: 1,
    VibrationChoice.INTERMITTENT: 2,
    VibrationChoice.PATTERN: 3,
}
WIRE_TO_VIBRATION: dict[int, VibrationChoice] = {
    v: k for k, v in VIBRATION_TO_WIRE.items()
}

WIRE_TO_SESSION_STATE: dict[int, SessionState] = {
    0: SessionState.INITIALIZING,
    1: SessionState.IDLE,
    2: SessionState.RUNNING,
    3: SessionState.CHARGING,
}

WIRE_TO_FAULT: dict[int, FaultKind] = {
    0: FaultKind.NONE,
    1: FaultKind.LOW_BATTERY,
    2: FaultKind.SENSOR_OUT_OF_BOUNDS,
    3: FaultKind.SENSOR_NOT_CHANGING,
    4: FaultKind.UNKNOWN_FAULT,
}
