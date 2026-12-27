"""Diagnostics tests verifying redaction of addresses, suffixes, and greetings."""

import json

from custom_components.hyperice_ble.const import Mode
from homeassistant.core import HomeAssistant

from . import SAMPLE_GREETING, WRAP_ADDRESS, WRAP_SUFFIX
from .common import (
    inject_service_info,
    make_service_info,
    setup_entry,
    wait_for,
    wrap_entry,
)
from .helpers import ClientSessionGenerator, get_diagnostics_for_config_entry
from .sim import SimNetwork


async def test_diagnostics_redacts_identifiers_and_session_greeting(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    network: SimNetwork,
) -> None:
    network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    inject_service_info(hass, make_service_info(source="AA:BB:CC:00:99:88"))
    entry = wrap_entry(mode=Mode.CONTROL, greeting=SAMPLE_GREETING)
    await setup_entry(hass, entry)
    await wait_for(lambda: entry.runtime_data.in_session)

    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    serialized = json.dumps(diag)

    for sensitive in (
        WRAP_ADDRESS,
        WRAP_ADDRESS.lower(),
        WRAP_SUFFIX,
        WRAP_SUFFIX.lower(),
        SAMPLE_GREETING,
        "AA:BB:CC:00:99:88",
        "aa:bb:cc:00:99:88",
    ):
        assert sensitive not in serialized

    assert diag["device"]["firmware_version"] == "1.9.6"
    assert diag["device"]["mode"] == "control"
    assert diag["device"]["services"]
    assert diag["advertisement"]["manufacturer_ids"] == [2234]
