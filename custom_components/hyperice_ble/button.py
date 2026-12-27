"""Button entities for Hyperice BLE session start, pause, and stop."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HypericeConfigEntry, HypericeCoordinator
from .entity import HypericeEntity, async_remove_stale_entities


@dataclass(frozen=True, kw_only=True)
class HypericeButtonDescription(ButtonEntityDescription):
    """Describes one action button of a Hyperice Venom 2 wrap."""

    press_fn: Callable[[HypericeCoordinator], Awaitable[None]]


BUTTONS: tuple[HypericeButtonDescription, ...] = (
    HypericeButtonDescription(
        key="start_session",
        press_fn=lambda c: c.async_start_session(),
    ),
    HypericeButtonDescription(
        key="pause_session",
        press_fn=lambda c: c.async_pause_session(),
    ),
    HypericeButtonDescription(
        key="stop_session",
        press_fn=lambda c: c.async_stop_session(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HypericeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Hyperice BLE buttons in control mode."""
    coordinator = entry.runtime_data
    wanted = BUTTONS if coordinator.control_enabled else ()
    async_remove_stale_entities(
        hass, coordinator, "button", (desc.key for desc in wanted)
    )
    if wanted:
        async_add_entities(HypericeButton(coordinator, desc) for desc in wanted)


class HypericeButton(HypericeEntity, ButtonEntity):
    """Button entity invoking a session action on a Hyperice Venom 2 wrap."""

    entity_description: HypericeButtonDescription
    _needs_session = True

    def __init__(
        self,
        coordinator: HypericeCoordinator,
        description: HypericeButtonDescription,
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Execute the button action."""
        await self.entity_description.press_fn(self.coordinator)
