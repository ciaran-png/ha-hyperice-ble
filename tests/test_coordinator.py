"""Coordinator, entity, service action, battery sag, and repair-issue tests."""

import datetime as dt
import struct

import pytest

from custom_components.hyperice_ble.const import (
    ATTR_DURATION_MINUTES,
    ATTR_HEAT,
    ATTR_VIBRATION,
    DOMAIN,
    IN_RANGE_TIMEOUT,
    RSSI_REPORT_INTERVAL,
    SERVICE_START_ROUTINE,
    Mode,
)
from custom_components.hyperice_ble.coordinator import ISSUE_GREETING_REJECTED
from custom_components.hyperice_ble.protocol.const import (
    UUID_BATTERY_LEVEL,
    UUID_VENOM2_FAULT,
    UUID_VENOM2_HEAT,
    UUID_VENOM2_MEASURED_TEMP,
    UUID_VENOM2_STATE,
    UUID_VENOM2_VIBRATION,
)
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.util import dt as dt_util

from . import SAMPLE_GREETING, WRAP_ADDRESS
from .common import (
    inject_service_info,
    make_service_info,
    setup_entry,
    wait_for,
    wrap_entry,
)
from .helpers import async_fire_time_changed
from .sim import SimNetwork


async def test_read_only_poll_updates_sensors_and_never_writes(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    sim = network.add(WRAP_ADDRESS)
    inject_service_info(hass, make_service_info())
    entry = wrap_entry(mode=Mode.READ_ONLY)
    await setup_entry(hass, entry)

    await wait_for(lambda: entry.runtime_data.state.last_sync is not None)
    assert sim.writes == []
    assert hass.states.get("sensor.venom_2_ccbbaa_battery").state == "93"
    assert hass.states.get("sensor.venom_2_ccbbaa_session_state").state == "idle"
    assert hass.states.get("sensor.venom_2_ccbbaa_heat_setting").state == "off"
    assert hass.states.get("sensor.venom_2_ccbbaa_vibration_setting").state == "off"

    # Calling start_routine in read-only mode raises a translated error
    dev = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, WRAP_ADDRESS), entry.entry_id
    )
    assert dev is not None
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_START_ROUTINE,
            {ATTR_DEVICE_ID: dev.id},
            blocking=True,
        )

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_control_mode_entities_battery_sag_and_service_action(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    sim = network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    inject_service_info(hass, make_service_info())
    entry = wrap_entry(mode=Mode.CONTROL)
    await setup_entry(hass, entry)

    await wait_for(lambda: entry.runtime_data.in_session)
    assert hass.states.get("binary_sensor.venom_2_ccbbaa_connectivity").state == "on"
    assert hass.states.get("sensor.venom_2_ccbbaa_battery").state == "93"

    # Starting with both heat and vibration off is rejected
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            BUTTON_DOMAIN,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: "button.venom_2_ccbbaa_start_session"},
            blocking=True,
        )

    # Set heat, vibration, duration, and press Start
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: "select.venom_2_ccbbaa_heat_level", ATTR_OPTION: "low"},
        blocking=True,
    )
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {
            ATTR_ENTITY_ID: "select.venom_2_ccbbaa_vibration_pattern",
            ATTR_OPTION: "steady",
        },
        blocking=True,
    )
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: "number.venom_2_ccbbaa_session_duration", ATTR_VALUE: 20},
        blocking=True,
    )
    await hass.services.async_call(
        BUTTON_DOMAIN,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: "button.venom_2_ccbbaa_start_session"},
        blocking=True,
    )

    assert hass.states.get("sensor.venom_2_ccbbaa_session_state").state == "running"
    assert hass.states.get("binary_sensor.venom_2_ccbbaa_heating").state == "on"
    assert hass.states.get("sensor.venom_2_ccbbaa_target_temperature").state == "45"
    assert hass.states.get("sensor.venom_2_ccbbaa_remaining_time").state == "1200"

    # Simulate battery voltage sag under load (42%): resting 93% is held while RUNNING!
    sim.push_notify(UUID_BATTERY_LEVEL, bytes([42]))
    sim.push_notify(UUID_VENOM2_MEASURED_TEMP, struct.pack("<H", 1130))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.venom_2_ccbbaa_battery").state == "93"

    # If a genuine low_battery fault fires during RUNNING, raw battery is exposed
    sim.push_notify(UUID_VENOM2_FAULT, bytes([1]))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.venom_2_ccbbaa_fault").state == "low_battery"
    assert hass.states.get("sensor.venom_2_ccbbaa_battery").state == "42"
    sim.push_notify(UUID_VENOM2_FAULT, bytes([0]))

    # Pause session -> battery updates on rebound (91%)
    await hass.services.async_call(
        BUTTON_DOMAIN,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: "button.venom_2_ccbbaa_pause_session"},
        blocking=True,
    )
    sim.push_notify(UUID_BATTERY_LEVEL, bytes([91]))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.venom_2_ccbbaa_battery").state == "91"

    # Stop session -> clears heat and vibration to off
    await hass.services.async_call(
        BUTTON_DOMAIN,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: "button.venom_2_ccbbaa_stop_session"},
        blocking=True,
    )
    assert hass.states.get("select.venom_2_ccbbaa_heat_level").state == "off"
    assert hass.states.get("select.venom_2_ccbbaa_vibration_pattern").state == "off"

    # Service action hyperice_ble.start_routine
    dev = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, WRAP_ADDRESS), entry.entry_id
    )
    assert dev is not None
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_START_ROUTINE,
            {
                ATTR_DEVICE_ID: dev.id,
                ATTR_HEAT: "off",
                ATTR_VIBRATION: "off",
                ATTR_DURATION_MINUTES: 10,
            },
            blocking=True,
        )

    await hass.services.async_call(
        DOMAIN,
        SERVICE_START_ROUTINE,
        {
            ATTR_DEVICE_ID: dev.id,
            ATTR_HEAT: "medium",
            ATTR_VIBRATION: "pattern",
            ATTR_DURATION_MINUTES: 10,
        },
        blocking=True,
    )
    assert hass.states.get("select.venom_2_ccbbaa_heat_level").state == "medium"
    assert hass.states.get("select.venom_2_ccbbaa_vibration_pattern").state == "pattern"
    assert hass.states.get("sensor.venom_2_ccbbaa_remaining_time").state == "600"
    assert hass.states.get("sensor.venom_2_ccbbaa_session_state").state == "running"

    # Unknown device_id raises ServiceValidationError
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_START_ROUTINE,
            {ATTR_DEVICE_ID: "nonexistent"},
            blocking=True,
        )

    # Write failure raises translated command_failed
    sim.fail_writes = True
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            BUTTON_DOMAIN,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: "button.venom_2_ccbbaa_stop_session"},
            blocking=True,
        )

    # Disconnected control error
    sim.disconnect_all()
    await wait_for(lambda: not entry.runtime_data.in_session)
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.async_pause_session()


async def test_greeting_rejected_creates_and_clears_repair_issue(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    sim = network.add(WRAP_ADDRESS, reject_greeting=True)
    inject_service_info(hass, make_service_info())
    entry = wrap_entry(mode=Mode.CONTROL)
    await setup_entry(hass, entry)

    issue_id = f"{ISSUE_GREETING_REJECTED}_{entry.entry_id}"
    await wait_for(
        lambda: ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    )

    # Once the greeting succeeds, the repair issue is automatically cleared!
    sim.reject_greeting = False
    entry.runtime_data._wake.set()
    await wait_for(lambda: entry.runtime_data.in_session)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_charger_notification_and_range_timeout(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    sim = network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    inject_service_info(hass, make_service_info())
    entry = wrap_entry(mode=Mode.CONTROL)
    await setup_entry(hass, entry)
    await wait_for(lambda: entry.runtime_data.in_session)

    # Plugging in 18V charger notifies state=03 CHARGING then drops BLE (+66 ms) without
    # raising a false greeting_rejected issue!
    sim.push_notify(UUID_VENOM2_STATE, bytes([3]))
    sim.disconnect_all()
    await wait_for(lambda: not entry.runtime_data.in_session)
    assert hass.states.get("binary_sensor.venom_2_ccbbaa_charging").state == "on"
    assert hass.states.get("sensor.venom_2_ccbbaa_session_state").state == "charging"
    issue_id = f"{ISSUE_GREETING_REJECTED}_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None

    # Next fresh wake advertisement clears charging back to idle and marks in_range
    network.fail_connect = True
    inject_service_info(hass, make_service_info(name="Venom 2 A", rssi=-62))
    assert entry.runtime_data.in_range is True
    assert hass.states.get("sensor.venom_2_ccbbaa_session_state").state == "idle"

    # Simulate range timeout when wrap powers off
    entry.runtime_data._last_seen_monotonic -= IN_RANGE_TIMEOUT + 5.0
    async_fire_time_changed(
        hass, dt_util.utcnow() + dt.timedelta(seconds=RSSI_REPORT_INTERVAL + 1)
    )
    await hass.async_block_till_done()
    assert entry.runtime_data.in_range is False

    # Also check turning both heat and vibration off one-by-one appends IDLE write
    network.fail_connect = False
    inject_service_info(hass, make_service_info(name="Venom 2 B", rssi=-55))
    await wait_for(lambda: entry.runtime_data.in_session)
    await entry.runtime_data.async_set_heat(
        entry.runtime_data.state.heat.__class__("low")
        if entry.runtime_data.state.heat
        else __import__(
            "custom_components.hyperice_ble.protocol", fromlist=["HeatChoice"]
        ).HeatChoice.LOW
    )
    await entry.runtime_data.async_set_heat(
        __import__(
            "custom_components.hyperice_ble.protocol", fromlist=["HeatChoice"]
        ).HeatChoice.OFF
    )
    assert sim.registers[UUID_VENOM2_VIBRATION] == b"\x00"
    assert sim.registers[UUID_VENOM2_HEAT] == b"\x00"
