"""Diagnostics support for Hyperice BLE."""

from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_DISPLAY_SUFFIX, CONF_SESSION_GREETING
from .coordinator import HypericeConfigEntry

TO_REDACT = {
    "address",
    "source",
    "discovery_keys",
    "unique_id",
    "title",
    "name",
    CONF_DISPLAY_SUFFIX,
    CONF_SESSION_GREETING,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HypericeConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a Hyperice BLE config entry."""
    coordinator = entry.runtime_data
    service_info = bluetooth.async_last_service_info(
        hass, coordinator.address, connectable=True
    )
    advertisement: dict[str, Any] | None = None
    if service_info is not None:
        mfg = service_info.manufacturer_data
        advertisement = {
            "rssi": service_info.rssi,
            "source": service_info.source,
            "connectable": service_info.connectable,
            "service_uuids": list(service_info.service_uuids),
            "manufacturer_ids": sorted(mfg),
            "manufacturer_payload_lengths": {
                str(cid): len(payload) for cid, payload in sorted(mfg.items())
            },
            "has_name": bool(service_info.name),
        }
    return async_redact_data(
        {
            "entry": entry.as_dict(),
            "device": coordinator.diagnostics(),
            "advertisement": advertisement,
        },
        TO_REDACT,
    )
