"""Sensors for Hyperice BLE."""

from collections.abc import Callable
from dataclasses import dataclass
import datetime as dt

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HypericeConfigEntry, HypericeCoordinator
from .entity import HypericeEntity, async_remove_stale_entities
from .protocol import FaultKind, HeatChoice, SessionState, VibrationChoice


@dataclass(frozen=True, kw_only=True)
class HypericeSensorDescription(SensorEntityDescription):
    """Describes one sensor of a Hyperice Venom 2 wrap."""

    value_fn: Callable[[HypericeCoordinator], int | float | str | dt.datetime | None]
    exists_fn: Callable[[HypericeCoordinator], bool] = lambda _c: True
    always_available: bool = False


SENSORS: tuple[HypericeSensorDescription, ...] = (
    HypericeSensorDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.state.battery,
    ),
    HypericeSensorDescription(
        key="wrap_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda c: c.state.wrap_temperature_f,
    ),
    HypericeSensorDescription(
        key="target_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda c: c.target_temperature_c,
    ),
    HypericeSensorDescription(
        key="remaining_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_display_precision=0,
        value_fn=lambda c: c.state.remaining_seconds,
    ),
    HypericeSensorDescription(
        key="session_state",
        device_class=SensorDeviceClass.ENUM,
        options=[state.value for state in SessionState],
        value_fn=lambda c: (
            c.state.session_state.value if c.state.session_state else None
        ),
        always_available=True,
    ),
    HypericeSensorDescription(
        key="heat_setting",
        device_class=SensorDeviceClass.ENUM,
        options=[choice.value for choice in HeatChoice],
        value_fn=lambda c: c.state.heat.value if c.state.heat else None,
        exists_fn=lambda c: not c.control_enabled,
    ),
    HypericeSensorDescription(
        key="vibration_setting",
        device_class=SensorDeviceClass.ENUM,
        options=[choice.value for choice in VibrationChoice],
        value_fn=lambda c: c.state.vibration.value if c.state.vibration else None,
        exists_fn=lambda c: not c.control_enabled,
    ),
    HypericeSensorDescription(
        key="fault",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=[fault.value for fault in FaultKind],
        value_fn=lambda c: c.state.fault.value if c.state.fault else None,
    ),
    HypericeSensorDescription(
        key="rssi",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda c: c.state.rssi,
    ),
    HypericeSensorDescription(
        key="last_sync",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda c: c.state.last_sync,
        always_available=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HypericeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Hyperice BLE sensors."""
    coordinator = entry.runtime_data
    wanted = [desc for desc in SENSORS if desc.exists_fn(coordinator)]
    async_remove_stale_entities(
        hass, coordinator, "sensor", (desc.key for desc in wanted)
    )
    async_add_entities(HypericeSensor(coordinator, desc) for desc in wanted)


class HypericeSensor(HypericeEntity, SensorEntity):
    """Sensor entity for a Hyperice Venom 2 wrap."""

    entity_description: HypericeSensorDescription

    def __init__(
        self,
        coordinator: HypericeCoordinator,
        description: HypericeSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._always_available = description.always_available

    @property
    def native_value(self) -> int | float | str | dt.datetime | None:
        """Return the current sensor value."""
        return self.entity_description.value_fn(self.coordinator)
