"""Hyperice BLE: local Bluetooth monitoring and control for Hyperice Venom 2."""

import probatio

from homeassistant.const import ATTR_DEVICE_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .const import (
    ATTR_DURATION_MINUTES,
    ATTR_HEAT,
    ATTR_VIBRATION,
    DOMAIN,
    SERVICE_START_ROUTINE,
)
from .coordinator import HypericeConfigEntry, HypericeCoordinator
from .protocol import (
    DEFAULT_DURATION_MINUTES,
    DURATION_STEP_MINUTES,
    MAX_DURATION_MINUTES,
    MIN_DURATION_MINUTES,
    HeatChoice,
    VibrationChoice,
)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


def _valid_duration_minutes(value: int) -> int:
    if value % DURATION_STEP_MINUTES != 0:
        raise probatio.Invalid(
            f"Duration must be a multiple of {DURATION_STEP_MINUTES} minutes"
        )
    return value


START_ROUTINE_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_DEVICE_ID): cv.string,
        probatio.Optional(ATTR_HEAT, default=HeatChoice.LOW.value): probatio.In(
            [choice.value for choice in HeatChoice]
        ),
        probatio.Optional(
            ATTR_VIBRATION, default=VibrationChoice.STEADY.value
        ): probatio.In([choice.value for choice in VibrationChoice]),
        probatio.Optional(
            ATTR_DURATION_MINUTES, default=DEFAULT_DURATION_MINUTES
        ): probatio.All(
            probatio.Coerce(int),
            probatio.Range(min=MIN_DURATION_MINUTES, max=MAX_DURATION_MINUTES),
            _valid_duration_minutes,
        ),
    }
)


def _coordinator_for_device(hass: HomeAssistant, device_id: str) -> HypericeCoordinator:
    device = dr.async_get(hass).async_get(device_id)
    entry = (
        hass.config_entries.async_get_entry(device.config_entry_id)
        if device is not None and device.config_entry_id is not None
        else None
    )
    if entry is not None and entry.domain == DOMAIN:
        coordinator = getattr(entry, "runtime_data", None)
        if isinstance(coordinator, HypericeCoordinator):
            return coordinator
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="device_not_found",
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's service action."""
    del config

    async def _async_start_routine(call: ServiceCall) -> None:
        coordinator = _coordinator_for_device(hass, call.data[ATTR_DEVICE_ID])
        await coordinator.async_start_routine(
            heat=HeatChoice(call.data[ATTR_HEAT]),
            vibration=VibrationChoice(call.data[ATTR_VIBRATION]),
            duration_minutes=call.data[ATTR_DURATION_MINUTES],
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_START_ROUTINE,
        _async_start_routine,
        schema=START_ROUTINE_SCHEMA,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HypericeConfigEntry) -> bool:
    """Set up a Hyperice Venom 2 wrap from a config entry."""
    coordinator = HypericeCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HypericeConfigEntry) -> bool:
    """Unload a config entry."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
    return unloaded
