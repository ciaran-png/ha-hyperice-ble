"""Unit tests for the Hyperice BLE protocol module."""

import struct

import pytest

from custom_components.hyperice_ble.protocol import (
    HYPERICE_MANUFACTURER_ID,
    MODEL_VENOM_2,
    CommandNotAllowedError,
    FaultKind,
    HeatChoice,
    SessionState,
    VibrationChoice,
    build_duration_write,
    build_greeting_write,
    build_heat_write,
    build_pause_write,
    build_start_write,
    build_stop_writes,
    build_vibration_write,
    check_allowed_write,
    classify_advertisement,
    compute_session_greeting,
    decode_characteristic,
    parse_greeting_hex,
    parse_model_key_string,
    parse_raw_advertisement,
)
from custom_components.hyperice_ble.protocol.const import (
    FIRMWARE_UPDATE_MODE_BYTES,
    MODEL_VENOM_GO,
    UUID_BATTERY_LEVEL,
    UUID_DFU_TRIGGER,
    UUID_FIRMWARE_REVISION,
    UUID_NORDIC_DFU_SERVICE,
    UUID_SESSION_GREETING,
    UUID_VENOM2_FAULT,
    UUID_VENOM2_HEAT,
    UUID_VENOM2_MEASURED_TEMP,
    UUID_VENOM2_REMAINING_TIME,
    UUID_VENOM2_STATE,
    UUID_VENOM2_STATUS_0003,
    UUID_VENOM2_STATUS_0006,
    UUID_VENOM2_VIBRATION,
)

from . import SAMPLE_GREETING, WRAP_ADDRESS


def test_parse_raw_advertisement_and_classify() -> None:
    raw = bytes.fromhex("02010603030a180affba080d010013ccbbaa080956656e6f6d2032")
    name, uuids, mfg = parse_raw_advertisement(raw)
    assert name == "Venom 2"
    assert uuids == ["0000180a-0000-1000-8000-00805f9b34fb"]
    assert mfg == {HYPERICE_MANUFACTURER_ID: bytes.fromhex("0d010013ccbbaa")}

    wrap = classify_advertisement(name, uuids, mfg)
    assert wrap is not None
    assert wrap.model_number == MODEL_VENOM_2
    assert wrap.embedded_address == WRAP_ADDRESS
    assert wrap.display_suffix == "CCBBAA"


def test_parse_raw_advertisement_128bit_and_padding() -> None:
    svc_le = bytes.fromhex("b8690000e39244468ee4ebdacad66d4d")[::-1]
    raw = b"\x00" + bytes([17, 0x07]) + svc_le + b"\x04\x08Ven\xff\xff"
    name, uuids, _mfg = parse_raw_advertisement(raw)
    assert name == "Ven"
    assert uuids == ["b8690000-e392-4446-8ee4-ebdacad66d4d"]


def test_classify_rejects_dfu_and_other_models_and_accepts_name_fallback() -> None:
    # DFU target by name or service UUID is ignored
    assert classify_advertisement("Venom2DfuTarg", [], {}) is None
    assert (
        classify_advertisement(
            "Venom 2", [UUID_NORDIC_DFU_SERVICE], {HYPERICE_MANUFACTURER_ID: b"\x0d"}
        )
        is None
    )
    # Venom Go (14) and other models are not classified as Venom 2
    assert (
        classify_advertisement(
            "Venom Go", [], {HYPERICE_MANUFACTURER_ID: bytes([MODEL_VENOM_GO])}
        )
        is None
    )
    assert classify_advertisement("Other", [], {}) is None

    # Name-only fallback when manufacturer data is absent
    by_name = classify_advertisement("Venom 2", [], {})
    assert by_name is not None
    assert by_name.embedded_address is None
    assert by_name.display_suffix is None


def test_parse_greeting_hex_validation() -> None:
    parsed = parse_greeting_hex(f"0x{SAMPLE_GREETING[:4]}:{SAMPLE_GREETING[4:]}")
    assert len(parsed) == 16
    assert parsed.hex() == SAMPLE_GREETING

    for invalid in ("", "abcd", "zz" * 16, "00" * 17):
        with pytest.raises(ValueError):
            parse_greeting_hex(invalid)

    with pytest.raises(ValueError):
        parse_greeting_hex((FIRMWARE_UPDATE_MODE_BYTES * 4).hex())

    csv_key = ", ".join(f"0x{i:02x}" for i in range(16))
    key_bytes = parse_model_key_string(csv_key)
    assert key_bytes == bytes(range(16))
    assert parse_model_key_string(f"key:{bytes(range(16)).hex()}") == key_bytes
    g1 = compute_session_greeting(WRAP_ADDRESS, key_bytes, prefix=b"\x01" * 8)
    assert len(g1) == 16 and g1[:8] == b"\x01" * 8


def test_command_builders_and_safety_guards() -> None:
    assert (
        build_greeting_write(bytes.fromhex(SAMPLE_GREETING)).uuid
        == UUID_SESSION_GREETING
    )
    with pytest.raises(CommandNotAllowedError):
        build_greeting_write(b"\x00" * 8)

    assert build_heat_write(HeatChoice.OFF).payload == b"\x00"
    assert build_heat_write(HeatChoice.HIGH).payload == b"\x03"
    with pytest.raises(CommandNotAllowedError):
        build_heat_write("turbo")  # type: ignore[arg-type]

    assert build_vibration_write(VibrationChoice.INTERMITTENT).payload == b"\x02"
    with pytest.raises(CommandNotAllowedError):
        build_vibration_write("pulse")  # type: ignore[arg-type]

    assert build_duration_write(900).payload == b"\x84\x03"
    for bad_sec in (0, 299, 1801, -300, True):
        with pytest.raises(CommandNotAllowedError):
            build_duration_write(bad_sec)  # type: ignore[arg-type]

    assert build_start_write().payload == b"\x02"
    assert build_pause_write().payload == b"\x01"
    stop_seq = build_stop_writes()
    assert [w.payload for w in stop_seq] == [b"\x00", b"\x00", b"\x01"]

    for blocked in (
        UUID_DFU_TRIGGER,
        UUID_NORDIC_DFU_SERVICE,
        UUID_VENOM2_MEASURED_TEMP,
        UUID_VENOM2_STATUS_0003,
        UUID_VENOM2_STATUS_0006,
        UUID_BATTERY_LEVEL,
        UUID_FIRMWARE_REVISION,
    ):
        with pytest.raises(CommandNotAllowedError):
            check_allowed_write(blocked, b"\x00")

    with pytest.raises(CommandNotAllowedError):
        check_allowed_write("b8690009-e392-4446-8ee4-ebdacad66d4d", b"\x00")
    with pytest.raises(CommandNotAllowedError):
        check_allowed_write(UUID_SESSION_GREETING, FIRMWARE_UPDATE_MODE_BYTES * 4)


def test_decode_characteristic_known_and_unknown_values() -> None:
    assert decode_characteristic(UUID_FIRMWARE_REVISION, b"1.9.6\x00") is not None
    assert decode_characteristic(UUID_FIRMWARE_REVISION, b"\x00") is None

    assert decode_characteristic(UUID_BATTERY_LEVEL, b"\x5d") is not None
    assert decode_characteristic(UUID_BATTERY_LEVEL, b"\x99") is None

    st = decode_characteristic(UUID_VENOM2_STATE, b"\x03")
    assert st is not None and st.value is SessionState.CHARGING
    assert decode_characteristic(UUID_VENOM2_STATE, b"\x09") is None

    ht = decode_characteristic(UUID_VENOM2_HEAT, b"\x02")
    assert ht is not None and ht.value is HeatChoice.MEDIUM
    assert decode_characteristic(UUID_VENOM2_HEAT, b"\x09") is None

    vb = decode_characteristic(UUID_VENOM2_VIBRATION, b"\x03")
    assert vb is not None and vb.value is VibrationChoice.PATTERN
    assert decode_characteristic(UUID_VENOM2_VIBRATION, b"\x09") is None

    tm = decode_characteristic(UUID_VENOM2_REMAINING_TIME, struct.pack("<H", 900))
    assert tm is not None and tm.value == 900
    assert (
        decode_characteristic(UUID_VENOM2_REMAINING_TIME, struct.pack("<H", 2400))
        is None
    )

    fl = decode_characteristic(UUID_VENOM2_FAULT, b"\x02")
    assert fl is not None and fl.value is FaultKind.SENSOR_OUT_OF_BOUNDS
    assert decode_characteristic(UUID_VENOM2_FAULT, b"\x09") is None

    tp = decode_characteristic(UUID_VENOM2_MEASURED_TEMP, struct.pack("<H", 1130))
    assert tp is not None and tp.value == 113.0
    assert (
        decode_characteristic(UUID_VENOM2_MEASURED_TEMP, struct.pack("<H", 50)) is None
    )
    assert decode_characteristic(UUID_VENOM2_STATUS_0003, b"\x19\x00") is None
