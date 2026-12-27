"""Shared test builders for advertisements, config entries, and async waits."""

import asyncio
from collections.abc import Callable
import time
from typing import Any

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from custom_components.hyperice_ble.const import (
    CONF_DISPLAY_SUFFIX,
    CONF_MODE,
    CONF_SESSION_GREETING,
    DOMAIN,
    Mode,
)
from custom_components.hyperice_ble.protocol import (
    HYPERICE_MANUFACTURER_ID,
    MODEL_VENOM_2,
    parse_raw_advertisement,
)
from custom_components.hyperice_ble.protocol.const import UUID_DEVICE_INFO_SERVICE
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import SOURCE_LOCAL, BluetoothServiceInfoBleak
from homeassistant.core import HomeAssistant

from . import SAMPLE_GREETING, WRAP_ADDRESS, WRAP_NAME, WRAP_SUFFIX, WRAP_TITLE
from .helpers import MockConfigEntry


def venom2_mfg_payload(address: str = WRAP_ADDRESS) -> bytes:
    """Return the 7-byte 0x08BA manufacturer payload for a Venom 2 address."""
    mac_le = bytes.fromhex(address.replace(":", ""))[::-1]
    return bytes([MODEL_VENOM_2]) + mac_le


def make_service_info(
    *,
    address: str = WRAP_ADDRESS,
    name: str | None = WRAP_NAME,
    service_uuids: list[str] | None = None,
    manufacturer_data: dict[int, bytes] | None = None,
    rssi: int = -58,
    connectable: bool = True,
    source: str = SOURCE_LOCAL,
    raw: bytes | None = None,
) -> BluetoothServiceInfoBleak:
    """Build a BluetoothServiceInfoBleak for one advertisement."""
    uuids = [UUID_DEVICE_INFO_SERVICE] if service_uuids is None else service_uuids
    mfg = (
        {HYPERICE_MANUFACTURER_ID: venom2_mfg_payload(address)}
        if manufacturer_data is None
        else manufacturer_data
    )
    advertisement = AdvertisementData(
        local_name=name,
        manufacturer_data=mfg,
        service_data={},
        service_uuids=uuids,
        tx_power=-127,
        rssi=rssi,
        platform_data=(),
    )
    return BluetoothServiceInfoBleak(
        name=name or address,
        address=address,
        rssi=rssi,
        manufacturer_data=mfg,
        service_data={},
        service_uuids=uuids,
        source=source,
        device=BLEDevice(address, name, {}),
        advertisement=advertisement,
        connectable=connectable,
        time=time.monotonic(),
        tx_power=None,
        raw=raw,
    )


def service_info_from_raw(
    raw: bytes, address: str = WRAP_ADDRESS, rssi: int = -58
) -> BluetoothServiceInfoBleak:
    """Build BluetoothServiceInfoBleak directly from raw 29-byte AD structures."""
    local_name, uuids, mfg = parse_raw_advertisement(raw)
    return make_service_info(
        address=address,
        name=local_name,
        service_uuids=uuids,
        manufacturer_data=mfg,
        rssi=rssi,
        raw=raw,
    )


def inject_service_info(hass: HomeAssistant, info: BluetoothServiceInfoBleak) -> None:
    """Deliver one advertisement to Home Assistant's Bluetooth manager."""
    bluetooth.async_get_advertisement_callback(hass)(info)


def wrap_entry(
    *,
    mode: Mode = Mode.READ_ONLY,
    greeting: str = SAMPLE_GREETING,
    address: str = WRAP_ADDRESS,
    suffix: str | None = WRAP_SUFFIX,
    title: str = WRAP_TITLE,
) -> MockConfigEntry:
    """Build a MockConfigEntry for a Hyperice Venom 2 wrap."""
    options: dict[str, Any] = {CONF_MODE: mode.value}
    if mode is Mode.CONTROL:
        options[CONF_SESSION_GREETING] = greeting
    return MockConfigEntry(
        domain=DOMAIN,
        title=title,
        unique_id=address,
        data={CONF_DISPLAY_SUFFIX: suffix},
        options=options,
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Register and set up a MockConfigEntry."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def wait_for(condition: Callable[[], Any], *, timeout: float = 5.0) -> None:
    """Wait until condition() evaluates truthy."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition was not met before timeout")
        await asyncio.sleep(0.005)
