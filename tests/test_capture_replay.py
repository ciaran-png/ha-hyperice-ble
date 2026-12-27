"""End-to-end replay tests feeding all five recorded Venom 2 hardware fixtures."""

from custom_components.hyperice_ble.const import DOMAIN, Mode
from custom_components.hyperice_ble.protocol import classify_advertisement
from homeassistant.components.bluetooth.match import ble_device_matches
from homeassistant.core import HomeAssistant

from . import SAMPLE_GREETING, WRAP_ADDRESS
from .common import (
    inject_service_info,
    service_info_from_raw,
    setup_entry,
    wait_for,
    wrap_entry,
)
from .sim import SimNetwork, load_fixture
from .test_repo import MANIFEST


async def test_replay_virgin_advertisements_triggers_discovery(
    hass: HomeAssistant,
) -> None:
    fx = load_fixture("venom2_advertisements.json")
    esp_records = [r for r in fx["records"] if r["kind"] == "ESP32_BLE"]
    ch37_records = [r for r in fx["records"] if r["kind"] == "CH37_PDU"]
    assert esp_records and ch37_records

    info = service_info_from_raw(
        bytes.fromhex(esp_records[0]["raw_hex"]), fx["address"]
    )
    assert any(ble_device_matches(m, info) for m in MANIFEST["bluetooth"])
    wrap = classify_advertisement(info.name, info.service_uuids, info.manufacturer_data)
    assert wrap is not None and wrap.embedded_address == WRAP_ADDRESS

    inject_service_info(hass, info)
    await wait_for(
        lambda: len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 1
    )
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["step_id"] == "wrap"
    assert flows[0]["context"]["title_placeholders"] == {"name": "Venom 2 (CCBBAA)"}


async def test_replay_gatt_and_timeout_fixture_in_read_only_mode(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    fx = load_fixture("venom2_gatt_and_timeout.json")
    sim = network.add(WRAP_ADDRESS)
    for rec in fx["records"]:
        if rec["kind"] == "GATT_READ_NO_AUTH":
            sim.registers[rec["char_uuid"]] = bytes.fromhex(rec["hex"])

    inject_service_info(
        hass,
        service_info_from_raw(
            bytes.fromhex("02010603030a180affba080d010013ccbbaa080956656e6f6d2032")
        ),
    )
    entry = wrap_entry(mode=Mode.READ_ONLY)
    await setup_entry(hass, entry)
    await wait_for(lambda: entry.runtime_data.state.last_sync is not None)

    assert entry.runtime_data.state.firmware_version == "1.9.6"
    assert entry.runtime_data.state.wrap_temperature_f == 70.6
    assert hass.states.get("sensor.venom_2_ccbbaa_battery").state == "100"
    assert hass.states.get("sensor.venom_2_ccbbaa_session_state").state == "idle"
    assert hass.states.get("sensor.venom_2_ccbbaa_remaining_time").state == "900"


async def test_replay_official_app_session_notifications(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    fx = load_fixture("venom2_app_session.json")
    sim = network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    inject_service_info(
        hass,
        service_info_from_raw(
            bytes.fromhex("02010603030a180affba080d010013ccbbaa080956656e6f6d2032")
        ),
    )
    entry = wrap_entry(mode=Mode.CONTROL)
    await setup_entry(hass, entry)
    await wait_for(lambda: entry.runtime_data.in_session)

    seen_heats: set[str] = set()
    seen_vibs: set[str] = set()
    seen_states: set[str] = set()

    for rec in fx["records"]:
        if rec["kind"] in ("ATT_READ_RSP", "ATT_NOTIFY") and rec.get("char_uuid"):
            sim.push_notify(rec["char_uuid"], bytes.fromhex(rec["hex"]))
            await hass.async_block_till_done()
            seen_heats.add(hass.states.get("select.venom_2_ccbbaa_heat_level").state)
            seen_vibs.add(
                hass.states.get("select.venom_2_ccbbaa_vibration_pattern").state
            )
            seen_states.add(
                hass.states.get("sensor.venom_2_ccbbaa_session_state").state
            )

    assert {"off", "low", "medium", "high"}.issubset(seen_heats)
    assert {"off", "steady", "intermittent", "pattern"}.issubset(seen_vibs)
    assert {"idle", "running"}.issubset(seen_states)
    # Final resting battery rebounded to 93%
    assert hass.states.get("sensor.venom_2_ccbbaa_battery").state == "93"


async def test_replay_session_greeting_and_post_drop_temperature(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    fx = load_fixture("venom2_session_greeting.json")
    sim = network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    for rec in fx["records"]:
        if rec["kind"] == "POST_DROP_READ":
            sim.registers[rec["char_uuid"]] = bytes.fromhex(rec["hex"])

    inject_service_info(
        hass,
        service_info_from_raw(
            bytes.fromhex("02010603030a180affba080d010013ccbbaa080956656e6f6d2032")
        ),
    )
    entry = wrap_entry(mode=Mode.CONTROL)
    await setup_entry(hass, entry)
    await wait_for(lambda: entry.runtime_data.in_session)

    # Post-drop fixture captured exact Level 1 steady state (113.0 F == 45.0 C)
    assert entry.runtime_data.state.wrap_temperature_f == 113.0
    assert hass.states.get("sensor.venom_2_ccbbaa_session_state").state == "running"
    assert hass.states.get("binary_sensor.venom_2_ccbbaa_heating").state == "on"
    assert hass.states.get("sensor.venom_2_ccbbaa_remaining_time").state == "751"


async def test_replay_physical_buttons_and_charger_fixture(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    fx = load_fixture("venom2_buttons_and_charger.json")
    sim = network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    for rec in fx["records"]:
        if rec["kind"] == "INIT_READ":
            sim.registers[rec["char_uuid"]] = bytes.fromhex(rec["hex"])

    inject_service_info(
        hass,
        service_info_from_raw(
            bytes.fromhex("02010603030a180affba080d010013ccbbaa080956656e6f6d2032")
        ),
    )
    entry = wrap_entry(mode=Mode.CONTROL)
    await setup_entry(hass, entry)
    await wait_for(lambda: entry.runtime_data.in_session)

    heats: list[str] = []
    vibs: list[str] = []
    for rec in fx["records"]:
        if rec["kind"] == "NOTIFY":
            sim.push_notify(rec["char_uuid"], bytes.fromhex(rec["hex"]))
            await hass.async_block_till_done()
            if rec.get("label") == "HEAT":
                heats.append(hass.states.get("select.venom_2_ccbbaa_heat_level").state)
            elif rec.get("label") == "VIBRATION":
                vibs.append(
                    hass.states.get("select.venom_2_ccbbaa_vibration_pattern").state
                )
        elif rec["kind"] == "BLE_DISCONNECTED":
            sim.disconnect_all()

    await wait_for(lambda: not entry.runtime_data.in_session)
    assert heats == ["low", "medium", "high"]
    assert vibs == ["steady", "intermittent", "pattern"]
    assert hass.states.get("binary_sensor.venom_2_ccbbaa_charging").state == "on"
    assert hass.states.get("sensor.venom_2_ccbbaa_session_state").state == "charging"
