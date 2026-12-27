"""Base entity and registry helpers for Hyperice BLE."""

from collections.abc import Iterable

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL_VENOM_2_NAME
from .coordinator import HypericeCoordinator


@callback
def async_remove_stale_entities(
    hass: HomeAssistant,
    coordinator: HypericeCoordinator,
    domain: str,
    keys: Iterable[str],
) -> None:
    """Remove entities belonging to a platform that the current mode omits."""
    registry = er.async_get(hass)
    wanted = {f"{coordinator.address}_{key}" for key in keys}
    for entity in er.async_entries_for_config_entry(
        registry, coordinator.config_entry.entry_id
    ):
        if entity.domain == domain and entity.unique_id not in wanted:
            registry.async_remove(entity.entity_id)


class HypericeEntity(CoordinatorEntity[HypericeCoordinator]):
    """Base entity representing one feature of a Hyperice Venom 2 wrap."""

    _attr_has_entity_name = True
    _needs_session = False
    _always_available = False

    def __init__(self, coordinator: HypericeCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        state = coordinator.state
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_translation_key = key
        details: dict[str, str] = {"model": MODEL_VENOM_2_NAME}
        if state.firmware_version:
            details["sw_version"] = state.firmware_version
        self._attr_device_info = DeviceInfo(
            connections={(dr.CONNECTION_BLUETOOTH, coordinator.address)},
            identifiers={(DOMAIN, coordinator.address)},
            name=state.name,
            manufacturer=MANUFACTURER,
            **details,
        )

    @property
    def available(self) -> bool:
        """Return whether the entity currently has a live or in-range reading."""
        if self._always_available:
            return True
        if self._needs_session:
            return self.coordinator.in_session
        return self.coordinator.in_range or self.coordinator.in_session
