"""Select entities for Hyperice BLE heat and vibration controls."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HypericeConfigEntry, HypericeCoordinator
from .entity import HypericeEntity, async_remove_stale_entities
from .protocol import HeatChoice, VibrationChoice


@dataclass(frozen=True, kw_only=True)
class HypericeSelectDescription(SelectEntityDescription):
    """Describes a select control entity for a Hyperice Venom 2 wrap."""

    current_fn: Callable[[HypericeCoordinator], str | None]
    select_fn: Callable[[HypericeCoordinator, str], Awaitable[None]]


SELECTS: tuple[HypericeSelectDescription, ...] = (
    HypericeSelectDescription(
        key="heat",
        options=[choice.value for choice in HeatChoice],
        current_fn=lambda c: c.state.heat.value if c.state.heat else None,
        select_fn=lambda c, option: c.async_set_heat(HeatChoice(option)),
    ),
    HypericeSelectDescription(
        key="vibration",
        options=[choice.value for choice in VibrationChoice],
        current_fn=lambda c: c.state.vibration.value if c.state.vibration else None,
        select_fn=lambda c, option: c.async_set_vibration(VibrationChoice(option)),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HypericeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Hyperice BLE select entities in control mode."""
    coordinator = entry.runtime_data
    wanted = SELECTS if coordinator.control_enabled else ()
    async_remove_stale_entities(
        hass, coordinator, "select", (desc.key for desc in wanted)
    )
    if wanted:
        async_add_entities(HypericeSelect(coordinator, desc) for desc in wanted)


class HypericeSelect(HypericeEntity, SelectEntity):
    """Select control entity for heat level or vibration pattern."""

    entity_description: HypericeSelectDescription
    _needs_session = True

    def __init__(
        self,
        coordinator: HypericeCoordinator,
        description: HypericeSelectDescription,
    ) -> None:
        """Initialize the select entity."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def current_option(self) -> str | None:
        """Return the currently selected option."""
        return self.entity_description.current_fn(self.coordinator)

    async def async_select_option(self, option: str) -> None:
        """Write the chosen option to the wrap."""
        await self.entity_description.select_fn(self.coordinator, option)
