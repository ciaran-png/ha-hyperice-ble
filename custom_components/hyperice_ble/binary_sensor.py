"""Binary sensors for Hyperice BLE."""

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HypericeConfigEntry, HypericeCoordinator
from .entity import HypericeEntity, async_remove_stale_entities
from .protocol import HeatChoice, SessionState


@dataclass(frozen=True, kw_only=True)
class HypericeBinarySensorDescription(BinarySensorEntityDescription):
    """Describes one binary sensor of a Hyperice Venom 2 wrap."""

    is_on_fn: Callable[[HypericeCoordinator], bool | None]
    always_available: bool = False


BINARY_SENSORS: tuple[HypericeBinarySensorDescription, ...] = (
    HypericeBinarySensorDescription(
        key="connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        is_on_fn=lambda c: c.in_session,
        always_available=True,
    ),
    HypericeBinarySensorDescription(
        key="heating",
        device_class=BinarySensorDeviceClass.HEAT,
        is_on_fn=lambda c: (
            None
            if c.state.session_state is None
            else (
                c.state.session_state is SessionState.RUNNING
                and c.state.heat not in (None, HeatChoice.OFF)
            )
        ),
    ),
    HypericeBinarySensorDescription(
        key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        entity_category=EntityCategory.DIAGNOSTIC,
        is_on_fn=lambda c: (
            None
            if c.state.session_state is None
            else c.state.session_state is SessionState.CHARGING
        ),
        always_available=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HypericeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Hyperice BLE binary sensors."""
    coordinator = entry.runtime_data
    async_remove_stale_entities(
        hass,
        coordinator,
        "binary_sensor",
        (desc.key for desc in BINARY_SENSORS),
    )
    async_add_entities(
        HypericeBinarySensor(coordinator, desc) for desc in BINARY_SENSORS
    )


class HypericeBinarySensor(HypericeEntity, BinarySensorEntity):
    """Binary sensor entity for a Hyperice Venom 2 wrap."""

    entity_description: HypericeBinarySensorDescription

    def __init__(
        self,
        coordinator: HypericeCoordinator,
        description: HypericeBinarySensorDescription,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._always_available = description.always_available

    @property
    def is_on(self) -> bool | None:
        """Return the current binary sensor state."""
        return self.entity_description.is_on_fn(self.coordinator)
