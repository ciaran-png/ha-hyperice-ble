"""Advertisement classification, GATT command builders, and characteristic decoders."""

from dataclasses import dataclass
import hashlib
import os
import re
import struct

from .const import (
    ADVERTISED_NAME_VENOM_2,
    ALLOWED_VENOM2_WRITE_UUIDS,
    DFU_NAME_SUFFIX,
    FIRMWARE_UPDATE_MODE_BYTES,
    GREETING_DIGEST_INDICES,
    GREETING_PREFIX_LENGTH,
    HEAT_TO_WIRE,
    HYPERICE_MANUFACTURER_ID,
    MAX_DURATION_SECONDS,
    MIN_DURATION_SECONDS,
    MODEL_KEY_LENGTH,
    MODEL_VENOM_2,
    NON_USER_WRITE_UUIDS,
    SESSION_GREETING_LENGTH,
    UUID_BATTERY_LEVEL,
    UUID_FIRMWARE_REVISION,
    UUID_NORDIC_DFU_SERVICE,
    UUID_SESSION_GREETING,
    UUID_VENOM2_FAULT,
    UUID_VENOM2_HEAT,
    UUID_VENOM2_MEASURED_TEMP,
    UUID_VENOM2_REMAINING_TIME,
    UUID_VENOM2_STATE,
    UUID_VENOM2_VIBRATION,
    VIBRATION_TO_WIRE,
    WIRE_TO_FAULT,
    WIRE_TO_HEAT,
    WIRE_TO_SESSION_STATE,
    WIRE_TO_VIBRATION,
    FaultKind,
    HeatChoice,
    SessionState,
    VibrationChoice,
    WireState,
)


class CommandNotAllowedError(ValueError):
    """Raised when a GATT write targets a non-user register or out-of-range value."""


@dataclass(frozen=True, slots=True)
class DiscoveredWrap:
    """Identification details parsed from a Venom 2 BLE advertisement."""

    model_number: int
    embedded_address: str | None
    display_suffix: str | None


@dataclass(frozen=True, slots=True)
class GattWrite:
    """Validated GATT characteristic write instruction."""

    uuid: str
    payload: bytes
    response: bool = True


@dataclass(frozen=True, slots=True)
class DecodedCharacteristic:
    """Parsed value from a Venom 2 GATT read or notification."""

    field: str
    value: int | float | str | HeatChoice | VibrationChoice | SessionState | FaultKind


def parse_raw_advertisement(
    raw: bytes,
) -> tuple[str | None, list[str], dict[int, bytes]]:
    """Decode local name, service UUIDs, and manufacturer data from raw AD bytes."""
    local_name: str | None = None
    service_uuids: list[str] = []
    manufacturer_data: dict[int, bytes] = {}

    pos = 0
    total = len(raw)
    while pos < total:
        length = raw[pos]
        if length == 0:
            pos += 1
            continue
        end = pos + 1 + length
        if end > total:
            break
        ad_type = raw[pos + 1]
        body = raw[pos + 2 : end]
        if ad_type in (0x08, 0x09):
            text = body.decode("utf-8", errors="replace").rstrip("\x00")
            if ad_type == 0x09 or local_name is None:
                local_name = text
        elif ad_type in (0x02, 0x03) and len(body) % 2 == 0:
            for idx in range(0, len(body), 2):
                u16 = struct.unpack_from("<H", body, idx)[0]
                service_uuids.append(f"0000{u16:04x}-0000-1000-8000-00805f9b34fb")
        elif ad_type in (0x06, 0x07) and len(body) % 16 == 0:
            for idx in range(0, len(body), 16):
                hx = body[idx : idx + 16][::-1].hex()
                service_uuids.append(
                    f"{hx[0:8]}-{hx[8:12]}-{hx[12:16]}-{hx[16:20]}-{hx[20:32]}"
                )
        elif ad_type == 0xFF and len(body) >= 2:
            cid = struct.unpack_from("<H", body, 0)[0]
            manufacturer_data[cid] = body[2:]
        pos = end

    return local_name, service_uuids, manufacturer_data


def classify_advertisement(
    name: str | None,
    service_uuids: list[str] | tuple[str, ...],
    manufacturer_data: dict[int, bytes],
) -> DiscoveredWrap | None:
    """Return Venom 2 discovery metadata if an advertisement matches, else None."""
    clean_name = (name or "").strip()
    lowered_uuids = {u.lower() for u in service_uuids}
    if clean_name.endswith(DFU_NAME_SUFFIX) or UUID_NORDIC_DFU_SERVICE in lowered_uuids:
        return None

    payload = manufacturer_data.get(HYPERICE_MANUFACTURER_ID)
    if payload is not None and len(payload) >= 1:
        if payload[0] != MODEL_VENOM_2:
            return None
        embedded_address: str | None = None
        display_suffix: str | None = None
        if len(payload) >= 7:
            mac_be = payload[1:7][::-1]
            embedded_address = ":".join(f"{b:02X}" for b in mac_be)
            display_suffix = payload[4:7].hex().upper()
        return DiscoveredWrap(
            model_number=MODEL_VENOM_2,
            embedded_address=embedded_address,
            display_suffix=display_suffix,
        )

    if clean_name == ADVERTISED_NAME_VENOM_2 or clean_name.startswith(
        f"{ADVERTISED_NAME_VENOM_2} "
    ):
        return DiscoveredWrap(
            model_number=MODEL_VENOM_2,
            embedded_address=None,
            display_suffix=None,
        )
    return None


def address_to_reversed_bytes(address: str) -> bytes:
    """Convert 'AA:BB:CC:DD:EE:FF' to 6 little-endian address bytes."""
    parts = address.strip().replace("-", ":").split(":")
    if len(parts) != 6 or any(len(part) != 2 for part in parts):
        raise ValueError(f"Invalid 6-byte Bluetooth address: {address!r}")
    return bytes(int(part, 16) for part in parts)[::-1]


def parse_model_key_string(raw_key: str) -> bytes:
    """Parse a 16-byte model key from comma-separated 0xXX tokens or 32 hex chars."""
    text = raw_key.strip()
    if text.lower().startswith(("key:", "salt:")):
        text = text.split(":", 1)[1].strip()
    if "," in text:
        parts = [item.strip() for item in text.split(",") if item.strip()]
        if len(parts) != MODEL_KEY_LENGTH:
            raise ValueError("Comma-separated model key must have 16 byte entries")
        out = bytearray()
        for item in parts:
            if not re.fullmatch(r"0[xX][0-9a-fA-F]{1,2}", item):
                raise ValueError("Malformed 0xXX byte in model key")
            out.append(int(item, 16))
        return bytes(out)
    cleaned = text.replace(" ", "").replace(":", "").replace("-", "")
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    if len(cleaned) != MODEL_KEY_LENGTH * 2:
        raise ValueError("Model key must be 16 bytes")
    return bytes.fromhex(cleaned)


def compute_session_greeting(
    address: str,
    model_key: bytes,
    *,
    prefix: bytes | None = None,
) -> bytes:
    """Build the 16-byte 0xFEE2 session greeting for a Venom 2 Bluetooth address."""
    if len(model_key) != MODEL_KEY_LENGTH:
        raise ValueError(f"Model key must be {MODEL_KEY_LENGTH} bytes")
    mac_le = address_to_reversed_bytes(address)
    chosen = os.urandom(GREETING_PREFIX_LENGTH) if prefix is None else bytes(prefix)
    if len(chosen) != GREETING_PREFIX_LENGTH:
        raise ValueError(f"Greeting prefix must be {GREETING_PREFIX_LENGTH} bytes")
    # Retry random prefix in the 1-in-2^32 event firmware-update bytes appear
    while True:
        digest = hashlib.sha256(mac_le + chosen + model_key).digest()
        candidate = chosen + bytes(digest[idx] for idx in GREETING_DIGEST_INDICES)
        if FIRMWARE_UPDATE_MODE_BYTES not in candidate or prefix is not None:
            if FIRMWARE_UPDATE_MODE_BYTES in candidate:
                raise CommandNotAllowedError(
                    "Greeting cannot contain firmware-update bytes"
                )
            return candidate
        chosen = os.urandom(GREETING_PREFIX_LENGTH)


def parse_greeting_hex(text: str) -> bytes:
    """Validate and decode a 16-byte (32-hex-character) 0xFEE2 session greeting."""
    cleaned = text.strip().replace(" ", "").replace(":", "").replace("-", "")
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    if len(cleaned) != SESSION_GREETING_LENGTH * 2:
        raise ValueError("Greeting must be 32 hexadecimal characters (16 bytes)")
    raw = bytes.fromhex(cleaned)
    if FIRMWARE_UPDATE_MODE_BYTES in raw:
        raise ValueError("Greeting cannot contain firmware-update bytes")
    return raw


def check_allowed_write(uuid: str, payload: bytes) -> None:
    """Ensure a GATT write targets an allowed Venom 2 user register and safe bytes."""
    norm = uuid.lower()
    if norm in NON_USER_WRITE_UUIDS:
        raise CommandNotAllowedError(f"Write to non-user characteristic {norm} refused")
    if FIRMWARE_UPDATE_MODE_BYTES in payload:
        raise CommandNotAllowedError("Firmware-update mode bytes are refused")
    if norm not in ALLOWED_VENOM2_WRITE_UUIDS:
        raise CommandNotAllowedError(f"Characteristic {norm} is not writable")


def build_greeting_write(greeting: bytes) -> GattWrite:
    """Build the 16-byte 0xFEE2 session greeting write."""
    if len(greeting) != SESSION_GREETING_LENGTH:
        raise CommandNotAllowedError("Session greeting must be exactly 16 bytes")
    check_allowed_write(UUID_SESSION_GREETING, greeting)
    return GattWrite(uuid=UUID_SESSION_GREETING, payload=bytes(greeting), response=True)


def build_heat_write(choice: HeatChoice) -> GattWrite:
    """Build a 1-byte Venom 2 heat level write (0..3)."""
    if choice not in HEAT_TO_WIRE:
        raise CommandNotAllowedError(f"Unsupported heat choice: {choice}")
    payload = bytes([HEAT_TO_WIRE[choice]])
    check_allowed_write(UUID_VENOM2_HEAT, payload)
    return GattWrite(uuid=UUID_VENOM2_HEAT, payload=payload, response=True)


def build_vibration_write(choice: VibrationChoice) -> GattWrite:
    """Build a 1-byte Venom 2 vibration pattern write (0..3)."""
    if choice not in VIBRATION_TO_WIRE:
        raise CommandNotAllowedError(f"Unsupported vibration choice: {choice}")
    payload = bytes([VIBRATION_TO_WIRE[choice]])
    check_allowed_write(UUID_VENOM2_VIBRATION, payload=payload)
    return GattWrite(uuid=UUID_VENOM2_VIBRATION, payload=payload, response=True)


def build_duration_write(seconds: int) -> GattWrite:
    """Build a 2-byte little-endian Venom 2 duration write (300..1800 seconds)."""
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, int)
        or not (MIN_DURATION_SECONDS <= seconds <= MAX_DURATION_SECONDS)
    ):
        raise CommandNotAllowedError(
            f"Duration {seconds}s outside allowed range "
            f"{MIN_DURATION_SECONDS}..{MAX_DURATION_SECONDS}s"
        )
    payload = struct.pack("<H", seconds)
    check_allowed_write(UUID_VENOM2_REMAINING_TIME, payload)
    return GattWrite(uuid=UUID_VENOM2_REMAINING_TIME, payload=payload, response=True)


def build_start_write() -> GattWrite:
    """Build the Venom 2 Start / Resume write (0x02 RUNNING on b8690005)."""
    payload = bytes([WireState.RUNNING.value])
    check_allowed_write(UUID_VENOM2_STATE, payload)
    return GattWrite(uuid=UUID_VENOM2_STATE, payload=payload, response=True)


def build_pause_write() -> GattWrite:
    """Build the Venom 2 Pause / Idle write (0x01 IDLE on b8690005)."""
    payload = bytes([WireState.IDLE.value])
    check_allowed_write(UUID_VENOM2_STATE, payload)
    return GattWrite(uuid=UUID_VENOM2_STATE, payload=payload, response=True)


def build_stop_writes() -> tuple[GattWrite, GattWrite, GattWrite]:
    """Build the 3-step Venom 2 Stop sequence (heat=0, vibration=0, state=IDLE)."""
    return (
        build_heat_write(HeatChoice.OFF),
        build_vibration_write(VibrationChoice.OFF),
        build_pause_write(),
    )


def decode_characteristic(uuid: str, raw: bytes) -> DecodedCharacteristic | None:
    """Decode a known Venom 2 GATT characteristic payload, or return None."""
    norm = uuid.lower()
    if norm == UUID_FIRMWARE_REVISION:
        version = raw.decode("utf-8", errors="replace").rstrip("\x00").strip()
        return DecodedCharacteristic("firmware_version", version) if version else None

    if norm == UUID_BATTERY_LEVEL and len(raw) == 1 and 0 <= raw[0] <= 100:
        return DecodedCharacteristic("battery", raw[0])

    if norm == UUID_VENOM2_STATE and len(raw) == 1:
        if (state := WIRE_TO_SESSION_STATE.get(raw[0])) is not None:
            return DecodedCharacteristic("session_state", state)
        return None

    if norm == UUID_VENOM2_HEAT and len(raw) == 1:
        if (heat := WIRE_TO_HEAT.get(raw[0])) is not None:
            return DecodedCharacteristic("heat", heat)
        return None

    if norm == UUID_VENOM2_VIBRATION and len(raw) == 1:
        if (vib := WIRE_TO_VIBRATION.get(raw[0])) is not None:
            return DecodedCharacteristic("vibration", vib)
        return None

    if norm == UUID_VENOM2_REMAINING_TIME and len(raw) == 2:
        seconds = struct.unpack_from("<H", raw, 0)[0]
        if 0 <= seconds <= MAX_DURATION_SECONDS:
            return DecodedCharacteristic("remaining_seconds", seconds)
        return None

    if norm == UUID_VENOM2_FAULT and len(raw) == 1:
        if (fault := WIRE_TO_FAULT.get(raw[0])) is not None:
            return DecodedCharacteristic("fault", fault)
        return None

    if norm == UUID_VENOM2_MEASURED_TEMP and len(raw) == 2:
        tenths_f = struct.unpack_from("<H", raw, 0)[0]
        if 320 <= tenths_f <= 1850:
            return DecodedCharacteristic(
                "wrap_temperature_f", round(tenths_f / 10.0, 1)
            )
        return None

    return None
