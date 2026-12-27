"""Config flow and options flow tests for Hyperice BLE."""

from custom_components.hyperice_ble.const import (
    CONF_DISPLAY_SUFFIX,
    CONF_MODE,
    CONF_SESSION_GREETING,
    DOMAIN,
    Mode,
)
from custom_components.hyperice_ble.protocol import HYPERICE_MANUFACTURER_ID
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from . import SAMPLE_GREETING, WRAP_ADDRESS, WRAP_ADDRESS_2, WRAP_SUFFIX, WRAP_TITLE
from .common import inject_service_info, make_service_info, setup_entry, wrap_entry
from .sim import SimNetwork


async def test_bluetooth_discovery_read_only_flow(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    network.add(WRAP_ADDRESS)
    info = make_service_info()

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "wrap"

    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MODE: Mode.READ_ONLY.value}
    )
    assert result2["type"] is FlowResultType.CREATE_ENTRY
    assert result2["title"] == WRAP_TITLE
    assert result2["data"] == {CONF_DISPLAY_SUFFIX: WRAP_SUFFIX}
    assert result2["options"] == {CONF_MODE: Mode.READ_ONLY.value}


async def test_bluetooth_discovery_control_flow_and_validation(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    info = make_service_info()

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MODE: Mode.CONTROL.value}
    )
    assert result2["type"] is FlowResultType.FORM
    assert result2["step_id"] == "control"

    # Invalid short hex displays an inline error
    bad = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SESSION_GREETING: "1234"}
    )
    assert bad["type"] is FlowResultType.FORM
    assert bad["errors"] == {CONF_SESSION_GREETING: "invalid_greeting"}

    good = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SESSION_GREETING: SAMPLE_GREETING}
    )
    assert good["type"] is FlowResultType.CREATE_ENTRY
    assert good["options"] == {
        CONF_MODE: Mode.CONTROL.value,
        CONF_SESSION_GREETING: SAMPLE_GREETING,
    }


async def test_bluetooth_discovery_not_supported_and_duplicate(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    unsupported = make_service_info(
        name="Other", manufacturer_data={HYPERICE_MANUFACTURER_ID: b"\x0e"}
    )
    res = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=unsupported
    )
    assert res["type"] is FlowResultType.ABORT
    assert res["reason"] == "not_supported"

    network.add(WRAP_ADDRESS)
    entry = wrap_entry()
    await setup_entry(hass, entry)

    dup = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=make_service_info()
    )
    assert dup["type"] is FlowResultType.ABORT
    assert dup["reason"] == "already_configured"


async def test_user_flow_orders_strongest_first_and_aborts_when_none(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    empty = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert empty["type"] is FlowResultType.ABORT
    assert empty["reason"] == "no_devices_found"

    network.add(WRAP_ADDRESS)
    network.add(WRAP_ADDRESS_2)
    inject_service_info(hass, make_service_info(address=WRAP_ADDRESS, rssi=-75))
    inject_service_info(hass, make_service_info(address=WRAP_ADDRESS_2, rssi=-48))
    inject_service_info(
        hass,
        make_service_info(
            address="AA:BB:CC:99:00:01",
            name="Other",
            manufacturer_data={HYPERICE_MANUFACTURER_ID: b"\x05"},
        ),
    )

    step1 = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert step1["type"] is FlowResultType.FORM
    assert step1["step_id"] == "user"

    step2 = await hass.config_entries.flow.async_configure(
        step1["flow_id"], {CONF_ADDRESS: WRAP_ADDRESS_2}
    )
    assert step2["step_id"] == "wrap"
    created = await hass.config_entries.flow.async_configure(
        step1["flow_id"], {CONF_MODE: Mode.READ_ONLY.value}
    )
    assert created["type"] is FlowResultType.CREATE_ENTRY


async def test_options_flow_switches_modes_and_cleans_stale_entities(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    inject_service_info(hass, make_service_info())
    entry = wrap_entry(mode=Mode.READ_ONLY)
    await setup_entry(hass, entry)

    # Read-only has sensor.heat_setting, not select.heat
    assert hass.states.get("sensor.venom_2_ccbbaa_heat_setting") is not None
    assert hass.states.get("select.venom_2_ccbbaa_heat_level") is None

    opt1 = await hass.config_entries.options.async_init(entry.entry_id)
    assert opt1["step_id"] == "init"
    opt2 = await hass.config_entries.options.async_configure(
        opt1["flow_id"], {CONF_MODE: Mode.CONTROL.value}
    )
    assert opt2["step_id"] == "control"

    bad_opt = await hass.config_entries.options.async_configure(
        opt1["flow_id"], {CONF_SESSION_GREETING: "bad"}
    )
    assert bad_opt["errors"] == {CONF_SESSION_GREETING: "invalid_greeting"}

    done = await hass.config_entries.options.async_configure(
        opt1["flow_id"], {CONF_SESSION_GREETING: SAMPLE_GREETING}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    # Now select.heat exists and stale sensor.heat_setting was removed!
    assert hass.states.get("select.venom_2_ccbbaa_heat_level") is not None
    assert hass.states.get("sensor.venom_2_ccbbaa_heat_setting") is None

    # Switch back to read_only via OptionsFlow
    back1 = await hass.config_entries.options.async_init(entry.entry_id)
    back2 = await hass.config_entries.options.async_configure(
        back1["flow_id"], {CONF_MODE: Mode.READ_ONLY.value}
    )
    assert back2["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get("select.venom_2_ccbbaa_heat_level") is None
    assert hass.states.get("sensor.venom_2_ccbbaa_heat_setting") is not None
