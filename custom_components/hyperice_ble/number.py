"""Number entity for Hyperice BLE session duration control."""

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HypericeConfigEntry, HypericeCoordinator
from .entity import HypericeEntity, async_remove_stale_entities
from .protocol import DURATION_STEP_MINUTES, MAX_DURATION_MINUTES, MIN_DURATION_MINUTES

DURATION_NUMBER = NumberEntityDescription(
    key="duration",
    device_class=NumberDeviceClass.DURATION,
    native_min_value=MIN_DURATION_MINUTES,
    native_max_value=MAX_DURATION_MINUTES,
    native_step=DURATION_STEP_MINUTES,
    native_unit_of_measurement=UnitOfTime.MINUTES,
    mode=NumberMode.SLIDER,
)

NUMBERS: tuple[NumberEntityDescription, ...] = (DURATION_NUMBER,)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HypericeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Hyperice BLE duration number entity in control mode."""
    coordinator = entry.runtime_data
    wanted = NUMBERS if coordinator.control_enabled else ()
    async_remove_stale_entities(
        hass, coordinator, "number", (desc.key for desc in wanted)
    )
    if wanted:
        async_add_entities(
            HypericeDurationNumber(coordinator, DURATION_NUMBER) for _ in (1,)
        )


class HypericeDurationNumber(HypericeEntity, NumberEntity):
    """Slider setting the session duration in 5-minute steps (5..30 minutes)."""

    entity_description: NumberEntityDescription
    _needs_session = True

    def __init__(
        self,
        coordinator: HypericeCoordinator,
        description: NumberEntityDescription,
    ) -> None:
        """Initialize the duration number entity."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        """Return the configured session duration in minutes (5..30)."""
        return self.coordinator.state.duration_minutes

    async def async_set_native_value(self, value: float) -> None:
        """Write the requested session duration in minutes to the wrap."""
        minutes = round(value / DURATION_STEP_MINUTES) * DURATION_STEP_MINUTES
        clamped = max(MIN_DURATION_MINUTES, min(MAX_DURATION_MINUTES, minutes))
        await self.coordinator.async_set_duration_minutes(clamped)
