"""Simulated Hyperice Venom 2 GATT peripheral and BLE network for tests."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import json
from pathlib import Path
import struct
from typing import Any

from bleak.exc import BleakError

from custom_components.hyperice_ble.protocol.const import (
    UUID_BATTERY_LEVEL,
    UUID_BATTERY_SERVICE,
    UUID_DEVICE_INFO_SERVICE,
    UUID_DFU_TRIGGER,
    UUID_FIRMWARE_REVISION,
    UUID_SESSION_GREETING,
    UUID_SESSION_SERVICE,
    UUID_VENOM2_FAULT,
    UUID_VENOM2_HEAT,
    UUID_VENOM2_MEASURED_TEMP,
    UUID_VENOM2_REMAINING_TIME,
    UUID_VENOM2_SERVICE,
    UUID_VENOM2_STATE,
    UUID_VENOM2_STATUS_0003,
    UUID_VENOM2_STATUS_0006,
    UUID_VENOM2_VIBRATION,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict[str, Any]:
    """Load and parse one JSON fixture from tests/fixtures/."""
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


@dataclass
class _SimChar:
    uuid: str
    properties: list[str]


@dataclass
class _SimService:
    uuid: str
    characteristics: list[_SimChar]


VENOM2_SIM_SERVICES: list[_SimService] = [
    _SimService(
        UUID_VENOM2_SERVICE,
        [
            _SimChar(UUID_VENOM2_VIBRATION, ["notify", "read", "write"]),
            _SimChar(UUID_VENOM2_FAULT, ["notify", "read", "write"]),
            _SimChar(UUID_VENOM2_REMAINING_TIME, ["notify", "read", "write"]),
            _SimChar(UUID_VENOM2_HEAT, ["notify", "read", "write"]),
            _SimChar(UUID_VENOM2_STATUS_0003, ["notify", "read"]),
            _SimChar(UUID_VENOM2_MEASURED_TEMP, ["notify", "read"]),
            _SimChar(UUID_VENOM2_STATUS_0006, ["notify", "read"]),
            _SimChar(UUID_VENOM2_STATE, ["notify", "read", "write"]),
        ],
    ),
    _SimService(
        UUID_DEVICE_INFO_SERVICE,
        [_SimChar(UUID_FIRMWARE_REVISION, ["read"])],
    ),
    _SimService(
        UUID_SESSION_SERVICE,
        [
            _SimChar(UUID_SESSION_GREETING, ["notify", "write"]),
            _SimChar(UUID_DFU_TRIGGER, ["notify", "read", "write"]),
        ],
    ),
    _SimService(
        UUID_BATTERY_SERVICE,
        [_SimChar(UUID_BATTERY_LEVEL, ["notify", "read"])],
    ),
]


@dataclass
class SimVenom2:
    """Simulated Venom 2 peripheral with registers, notifications, and greeting check."""

    address: str
    expected_greeting: bytes | None = None
    reject_greeting: bool = False
    fail_writes: bool = False
    registers: dict[str, bytes] = field(default_factory=dict)
    writes: list[tuple[str, bytes, bool]] = field(default_factory=list)
    active_clients: list[SimClient] = field(default_factory=list)

    def __post_init__(self) -> None:
        defaults = {
            UUID_FIRMWARE_REVISION: b"1.9.6",
            UUID_BATTERY_LEVEL: bytes([93]),
            UUID_VENOM2_STATE: bytes([1]),
            UUID_VENOM2_HEAT: bytes([0]),
            UUID_VENOM2_VIBRATION: bytes([0]),
            UUID_VENOM2_REMAINING_TIME: struct.pack("<H", 900),
            UUID_VENOM2_FAULT: bytes([0]),
            UUID_VENOM2_MEASURED_TEMP: struct.pack("<H", 706),
            UUID_VENOM2_STATUS_0003: b"\x00\x00",
            UUID_VENOM2_STATUS_0006: b"\x00",
            UUID_DFU_TRIGGER: bytes.fromhex("0000000000000001"),
        }
        for key, val in defaults.items():
            self.registers.setdefault(key, val)

    def push_notify(self, uuid: str, payload: bytes) -> None:
        """Update register and push a notification to all subscribed clients."""
        norm = uuid.lower()
        self.registers[norm] = payload
        for client in list(self.active_clients):
            client.deliver_notify(norm, payload)

    def disconnect_all(self) -> None:
        """Simulate the peripheral closing the BLE link (e.g. charger or power-off)."""
        for client in list(self.active_clients):
            client.force_disconnect()


class SimClient:
    """Fake BleakClient bound to a SimVenom2 peripheral."""

    def __init__(
        self,
        device: SimVenom2,
        disconnected_callback: Callable[[Any], None] | None = None,
    ) -> None:
        self._device = device
        self._disconnected_cb = disconnected_callback
        self._callbacks: dict[str, Callable[[object, bytearray], None]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self.is_connected = True
        self.services = VENOM2_SIM_SERVICES
        device.active_clients.append(self)

    def deliver_notify(self, uuid: str, payload: bytes) -> None:
        if self.is_connected and (cb := self._callbacks.get(uuid)):
            cb(uuid, bytearray(payload))

    def force_disconnect(self) -> None:
        if not self.is_connected:
            return
        self.is_connected = False
        if self in self._device.active_clients:
            self._device.active_clients.remove(self)
        if self._disconnected_cb is not None:
            self._disconnected_cb(self)

    async def disconnect(self) -> None:
        self.is_connected = False
        if self in self._device.active_clients:
            self._device.active_clients.remove(self)

    async def start_notify(
        self, uuid: str, callback: Callable[[object, bytearray], None]
    ) -> None:
        if not self.is_connected:
            raise BleakError("Disconnected")
        self._callbacks[uuid.lower()] = callback

    async def read_gatt_char(self, uuid: str) -> bytearray:
        if not self.is_connected:
            raise BleakError("Disconnected")
        norm = uuid.lower()
        if norm not in self._device.registers:
            raise BleakError(f"Characteristic {norm} not readable")
        return bytearray(self._device.registers[norm])

    async def write_gatt_char(
        self, uuid: str, data: bytes, response: bool = False
    ) -> None:
        if not self.is_connected or self._device.fail_writes:
            raise BleakError("Write failed")
        norm = uuid.lower()
        payload = bytes(data)
        self._device.writes.append((norm, payload, response))

        if norm == UUID_SESSION_GREETING:
            bad = self._device.reject_greeting or (
                self._device.expected_greeting is not None
                and payload != self._device.expected_greeting
            )
            if bad:

                async def _drop_soon() -> None:
                    for _ in range(25):
                        await asyncio.sleep(0)
                    self.force_disconnect()

                task = asyncio.create_task(_drop_soon())
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            return

        self._device.registers[norm] = payload
        # Venom 2 echoes every user control write via ATT_NOTIFY within ~40 ms.
        self.deliver_notify(norm, payload)


class SimNetwork:
    """Simulated Bluetooth connection factory."""

    def __init__(self) -> None:
        self.devices: dict[str, SimVenom2] = {}
        self.fail_connect: bool = False

    def add(self, address: str, **kwargs: Any) -> SimVenom2:
        dev = SimVenom2(address=address.upper(), **kwargs)
        self.devices[dev.address] = dev
        return dev

    async def establish_connection(
        self,
        _client_class: Any,
        ble_device: Any,
        _name: str,
        disconnected_callback: Callable[[Any], None] | None = None,
        **_kwargs: Any,
    ) -> SimClient:
        if self.fail_connect:
            raise BleakError("Connection failed")
        addr = ble_device.address.upper()
        dev = self.devices.get(addr)
        if dev is None:
            raise BleakError(f"No simulated device at {addr}")
        return SimClient(dev, disconnected_callback=disconnected_callback)
