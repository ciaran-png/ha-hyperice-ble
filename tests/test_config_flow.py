"""Config flow and options flow tests for Hyperice BLE."""

from unittest.mock import AsyncMock, patch

from custom_components.hyperice_ble.const import (
    CONF_DISPLAY_SUFFIX,
    CONF_MODE,
    CONF_OFFLINE_INPUT,
    CONF_REDIRECT_URL,
    CONF_SESSION_GREETING,
    DOMAIN,
    Mode,
)
from custom_components.hyperice_ble.hyperice_account import HypericeAccountError
from custom_components.hyperice_ble.protocol import HYPERICE_MANUFACTURER_ID
from custom_components.hyperice_ble.verify import VerifyOutcome
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, UnknownFlow

from . import SAMPLE_GREETING, WRAP_ADDRESS, WRAP_ADDRESS_2, WRAP_SUFFIX, WRAP_TITLE
from .common import inject_service_info, make_service_info, setup_entry, wrap_entry
from .sim import SimNetwork


async def _advance_after_progress(
    hass: HomeAssistant, flow_id: str, manager: object
) -> dict | None:
    """Resume a progress step on HA 2026.12+, or return None if already finished."""
    await hass.async_block_till_done()
    active_ids = {f["flow_id"] for f in manager.async_progress()}  # type: ignore[attr-defined]
    if flow_id in active_ids:
        try:
            res = await manager.async_configure(flow_id)  # type: ignore[attr-defined]
        except UnknownFlow:
            return None
        await hass.async_block_till_done()
        return res
    return None


async def test_bluetooth_discovery_read_only_menu_and_skip(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    network.add(WRAP_ADDRESS)
    info = make_service_info()

    res = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert res["type"] is FlowResultType.MENU
    assert res["step_id"] == "wrap"

    res2 = await hass.config_entries.flow.async_configure(
        res["flow_id"], {"next_step_id": "read_only_menu"}
    )
    assert res2["type"] is FlowResultType.MENU
    assert res2["step_id"] == "read_only_menu"

    res3 = await hass.config_entries.flow.async_configure(
        res["flow_id"], {"next_step_id": "finish"}
    )
    assert res3["type"] is FlowResultType.CREATE_ENTRY
    assert res3["title"] == WRAP_TITLE
    assert res3["data"] == {CONF_DISPLAY_SUFFIX: WRAP_SUFFIX}
    assert res3["options"] == {CONF_MODE: Mode.READ_ONLY.value}


async def test_one_time_hyperice_login_plus_physical_button_verify(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    info = make_service_info()

    res = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    res2 = await hass.config_entries.flow.async_configure(
        res["flow_id"], {"next_step_id": "hyperice_login"}
    )
    assert res2["type"] is FlowResultType.FORM
    assert res2["step_id"] == "hyperice_login"

    # Bad password shows inline error first
    with patch(
        "custom_components.hyperice_ble.config_flow.async_mint_greeting_with_password",
        side_effect=HypericeAccountError("invalid_auth"),
    ):
        bad = await hass.config_entries.flow.async_configure(
            res["flow_id"],
            {CONF_USERNAME: "user@example.com", CONF_PASSWORD: "wrong"},
        )
        assert bad["type"] is FlowResultType.FORM
        assert bad["errors"] == {"base": "invalid_auth"}

    # Valid login transitions into live physical button progress check -> CREATE_ENTRY
    with (
        patch(
            "custom_components.hyperice_ble.config_flow.async_mint_greeting_with_password",
            AsyncMock(return_value=bytes.fromhex(SAMPLE_GREETING)),
        ),
        patch(
            "custom_components.hyperice_ble.config_flow.async_verify_wrap_button_press",
            AsyncMock(return_value=VerifyOutcome.OPERATED),
        ),
    ):
        prog = await hass.config_entries.flow.async_configure(
            res["flow_id"],
            {CONF_USERNAME: "user@example.com", CONF_PASSWORD: "ok"},
        )
        assert prog["type"] is FlowResultType.SHOW_PROGRESS
        assert prog["step_id"] == "verify"
        done = await _advance_after_progress(
            hass, res["flow_id"], hass.config_entries.flow
        )
        if done is not None:
            assert done["type"] is FlowResultType.CREATE_ENTRY
        entries = hass.config_entries.async_entries(DOMAIN)
        assert len(entries) == 1
        assert entries[0].options == {
            CONF_MODE: Mode.CONTROL.value,
            CONF_SESSION_GREETING: SAMPLE_GREETING,
        }


async def test_login_sso_fallback_to_browser_and_offline_model_key(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))

    # 1. MFA / SSO account automatically transitions from password step to browser link
    res = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=make_service_info()
    )
    await hass.config_entries.flow.async_configure(
        res["flow_id"], {"next_step_id": "hyperice_login"}
    )
    with patch(
        "custom_components.hyperice_ble.config_flow.async_mint_greeting_with_password",
        side_effect=HypericeAccountError("use_browser_sign_in"),
    ):
        browser_step = await hass.config_entries.flow.async_configure(
            res["flow_id"],
            {CONF_USERNAME: "sso@example.com", CONF_PASSWORD: "x"},
        )
    assert browser_step["type"] is FlowResultType.FORM
    assert browser_step["step_id"] == "hyperice_browser"

    with patch(
        "custom_components.hyperice_ble.config_flow.async_mint_greeting_with_redirect",
        side_effect=HypericeAccountError("invalid_redirect"),
    ):
        bad_redir = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_REDIRECT_URL: "bad"}
        )
    assert bad_redir["errors"] == {"base": "invalid_redirect"}

    with (
        patch(
            "custom_components.hyperice_ble.config_flow.async_mint_greeting_with_redirect",
            AsyncMock(return_value=bytes.fromhex(SAMPLE_GREETING)),
        ),
        patch(
            "custom_components.hyperice_ble.config_flow.async_verify_wrap_button_press",
            AsyncMock(return_value=VerifyOutcome.TIMEOUT),
        ),
    ):
        prog = await hass.config_entries.flow.async_configure(
            res["flow_id"],
            {CONF_REDIRECT_URL: "com.okta.hyperice:/login?code=ok123456"},
        )
        assert prog["type"] is FlowResultType.SHOW_PROGRESS
        failed_ctl = await _advance_after_progress(
            hass, res["flow_id"], hass.config_entries.flow
        )
        if failed_ctl is None:
            (cur,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
            assert cur["step_id"] == "verify_failed_control"
        else:
            assert failed_ctl["type"] is FlowResultType.MENU
            assert failed_ctl["step_id"] == "verify_failed_control"
    fallback = await hass.config_entries.flow.async_configure(
        res["flow_id"], {"next_step_id": "finish_read_only"}
    )
    assert fallback["type"] is FlowResultType.CREATE_ENTRY
    assert fallback["options"] == {CONF_MODE: Mode.READ_ONLY.value}


async def test_offline_key_and_greeting_rejected_menu(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    network.add(WRAP_ADDRESS_2)
    res = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_BLUETOOTH},
        data=make_service_info(address=WRAP_ADDRESS_2),
    )
    step = await hass.config_entries.flow.async_configure(
        res["flow_id"], {"next_step_id": "offline_key"}
    )
    assert step["step_id"] == "offline_key"

    bad = await hass.config_entries.flow.async_configure(
        res["flow_id"], {CONF_OFFLINE_INPUT: "not_valid"}
    )
    assert bad["errors"] == {CONF_OFFLINE_INPUT: "invalid_offline_key"}

    with patch(
        "custom_components.hyperice_ble.config_flow.async_verify_wrap_button_press",
        AsyncMock(return_value=VerifyOutcome.GREETING_REJECTED),
    ):
        prog = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_OFFLINE_INPUT: SAMPLE_GREETING}
        )
        assert prog["type"] is FlowResultType.SHOW_PROGRESS
        rej = await _advance_after_progress(
            hass, res["flow_id"], hass.config_entries.flow
        )
        if rej is not None:
            assert rej["step_id"] == "greeting_failed"
    back_to_wrap = await hass.config_entries.flow.async_configure(
        res["flow_id"], {"next_step_id": "wrap"}
    )
    assert back_to_wrap["step_id"] == "wrap"


async def test_user_picker_and_options_flow_mode_switching(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    empty = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert empty["type"] is FlowResultType.ABORT
    assert empty["reason"] == "no_devices_found"

    unsupported = make_service_info(
        name="Other", manufacturer_data={HYPERICE_MANUFACTURER_ID: b"\x0e"}
    )
    unsup = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=unsupported
    )
    assert unsup["reason"] == "not_supported"

    network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    inject_service_info(hass, make_service_info(address=WRAP_ADDRESS, rssi=-55))

    u1 = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    u2 = await hass.config_entries.flow.async_configure(
        u1["flow_id"], {CONF_ADDRESS: WRAP_ADDRESS}
    )
    assert u2["step_id"] == "wrap"
    hass.config_entries.flow.async_abort(u1["flow_id"])

    entry = wrap_entry(mode=Mode.READ_ONLY)
    await setup_entry(hass, entry)
    assert hass.states.get("sensor.venom_2_ccbbaa_heat_setting") is not None

    # Upgrade to Local Control via OptionsFlow + button press check
    opt1 = await hass.config_entries.options.async_init(entry.entry_id)
    assert opt1["step_id"] == "init"
    await hass.config_entries.options.async_configure(
        opt1["flow_id"], {"next_step_id": "offline_key"}
    )
    with patch(
        "custom_components.hyperice_ble.config_flow.async_verify_wrap_button_press",
        AsyncMock(return_value=VerifyOutcome.OPERATED),
    ):
        prog = await hass.config_entries.options.async_configure(
            opt1["flow_id"], {CONF_OFFLINE_INPUT: SAMPLE_GREETING}
        )
        assert prog["type"] is FlowResultType.SHOW_PROGRESS
        done = await _advance_after_progress(
            hass, opt1["flow_id"], hass.config_entries.options
        )
        if done is not None:
            assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert hass.states.get("select.venom_2_ccbbaa_heat_level") is not None
    assert hass.states.get("sensor.venom_2_ccbbaa_heat_setting") is None

    # Switch back to read-only via OptionsFlow
    back1 = await hass.config_entries.options.async_init(entry.entry_id)
    back2 = await hass.config_entries.options.async_configure(
        back1["flow_id"], {"next_step_id": "finish_read_only"}
    )
    assert back2["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get("select.venom_2_ccbbaa_heat_level") is None
    assert hass.states.get("sensor.venom_2_ccbbaa_heat_setting") is not None
