"""Live Bluetooth physical button-press verification during setup."""

import asyncio
from contextlib import suppress
from enum import StrEnum
import time

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant

from .protocol import build_greeting_write
from .protocol.const import (
    UUID_VENOM2_HEAT,
    UUID_VENOM2_STATE,
    UUID_VENOM2_VIBRATION,
    WireState,
)

VERIFY_TIMEOUT_SECONDS = 30.0
READ_ONLY_WINDOW_SECONDS = 2.0
READ_ONLY_GAP_SECONDS = 0.8
SHORT_GREETING_DROP_SECONDS = 3.9


class VerifyOutcome(StrEnum):
    """Result of waiting for the user to press a physical button on the wrap."""

    OPERATED = "operated"
    GREETING_REJECTED = "greeting_rejected"
    TIMEOUT = "timeout"


async def async_verify_wrap_button_press(
    hass: HomeAssistant,
    address: str,
    name: str,
    *,
    greeting: bytes | None = None,
    timeout: float = VERIFY_TIMEOUT_SECONDS,
) -> VerifyOutcome:
    """Wait for a physical Heat or Vibration button press on the Venom 2 pod.

    When ``greeting`` is provided, writes the 16-byte greeting on connect so the
    check simultaneously confirms the greeting holds the link open and listens
    for a live button notification, restoring the previous idle LED level
    afterward. Without ``greeting``, performs short reads inside the 3.37 s open
    window until a button change is observed.
    """
    if greeting is not None:
        return await _async_verify_with_greeting(hass, address, name, greeting, timeout)
    return await _async_verify_read_only(hass, address, name, timeout)


async def _async_verify_with_greeting(
    hass: HomeAssistant,
    address: str,
    name: str,
    greeting: bytes,
    timeout: float,
) -> VerifyOutcome:
    ble_device = bluetooth.async_ble_device_from_address(
        hass, address, connectable=True
    )
    if ble_device is None:
        return VerifyOutcome.TIMEOUT

    operated = asyncio.Event()
    disconnected = asyncio.Event()

    def _on_disconnect(_cli: BleakClient) -> None:
        disconnected.set()

    t0 = time.monotonic()
    try:
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            name,
            disconnected_callback=_on_disconnect,
            max_attempts=2,
        )
    except BleakError, TimeoutError, OSError:
        return VerifyOutcome.TIMEOUT

    t_connected = time.monotonic()
    baseline: list[bytes | None] = [None, None]
    changed_uuid: list[str] = []

    def _make_cb(idx: int, uuid: str):
        def _cb(_char: object, data: bytearray) -> None:
            val = bytes(data)
            if baseline[idx] is not None and val != baseline[idx]:
                changed_uuid.append(uuid)
                operated.set()

        return _cb

    try:
        greeting_cmd = build_greeting_write(greeting)
        await client.write_gatt_char(
            greeting_cmd.uuid,
            greeting_cmd.payload,
            response=greeting_cmd.response,
        )
        state_raw = bytes(await client.read_gatt_char(UUID_VENOM2_STATE))
        heat_0 = bytes(await client.read_gatt_char(UUID_VENOM2_HEAT))
        vib_0 = bytes(await client.read_gatt_char(UUID_VENOM2_VIBRATION))
        baseline[0] = heat_0
        baseline[1] = vib_0

        await client.start_notify(UUID_VENOM2_HEAT, _make_cb(0, UUID_VENOM2_HEAT))
        await client.start_notify(
            UUID_VENOM2_VIBRATION, _make_cb(1, UUID_VENOM2_VIBRATION)
        )

        remaining = max(0.5, timeout - (time.monotonic() - t0))
        op_task = asyncio.create_task(operated.wait())
        disc_task = asyncio.create_task(disconnected.wait())
        try:
            _done, pending = await asyncio.wait(
                {op_task, disc_task},
                timeout=remaining,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
        finally:
            with suppress(asyncio.CancelledError):
                await asyncio.gather(op_task, disc_task, return_exceptions=True)

        if operated.is_set():
            # Restore prior idle setting so the confirmation tap leaves no LED on.
            if (
                client.is_connected
                and len(state_raw) == 1
                and state_raw[0] == WireState.IDLE.value
            ):
                with suppress(BleakError, TimeoutError, OSError):
                    if UUID_VENOM2_HEAT in changed_uuid:
                        await client.write_gatt_char(
                            UUID_VENOM2_HEAT, heat_0, response=True
                        )
                    if UUID_VENOM2_VIBRATION in changed_uuid:
                        await client.write_gatt_char(
                            UUID_VENOM2_VIBRATION, vib_0, response=True
                        )
            outcome = VerifyOutcome.OPERATED
        elif (
            disconnected.is_set()
            and (time.monotonic() - t_connected) < SHORT_GREETING_DROP_SECONDS
        ):
            outcome = VerifyOutcome.GREETING_REJECTED
        else:
            outcome = VerifyOutcome.TIMEOUT
    except BleakError, TimeoutError, OSError:
        if (time.monotonic() - t_connected) < SHORT_GREETING_DROP_SECONDS:
            return VerifyOutcome.GREETING_REJECTED
        return VerifyOutcome.TIMEOUT
    else:
        return outcome
    finally:
        with suppress(BleakError, TimeoutError, OSError):
            if client.is_connected:
                await client.disconnect()


async def _async_verify_read_only(
    hass: HomeAssistant,
    address: str,
    name: str,
    timeout: float,
) -> VerifyOutcome:
    deadline = time.monotonic() + timeout
    baseline: tuple[bytes, bytes] | None = None

    while time.monotonic() < deadline:
        ble_device = bluetooth.async_ble_device_from_address(
            hass, address, connectable=True
        )
        if ble_device is None:
            await asyncio.sleep(READ_ONLY_GAP_SECONDS)
            continue

        operated = asyncio.Event()
        current: list[bytes | None] = [None, None]

        def _make_ro_cb(
            idx: int,
            cur_vals: list[bytes | None],
            op_evt: asyncio.Event,
            base: tuple[bytes, bytes] | None,
        ):
            def _cb(_char: object, data: bytearray) -> None:
                val = bytes(data)
                cur_vals[idx] = val
                if base is not None and val != base[idx]:
                    op_evt.set()

            return _cb

        client: BleakClient | None = None
        try:
            client = await establish_connection(
                BleakClientWithServiceCache,
                ble_device,
                name,
                max_attempts=1,
            )
            heat = bytes(await client.read_gatt_char(UUID_VENOM2_HEAT))
            vib = bytes(await client.read_gatt_char(UUID_VENOM2_VIBRATION))
            if baseline is None:
                baseline = (heat, vib)
            elif (heat, vib) != baseline:
                return VerifyOutcome.OPERATED

            await client.start_notify(
                UUID_VENOM2_HEAT, _make_ro_cb(0, current, operated, baseline)
            )
            await client.start_notify(
                UUID_VENOM2_VIBRATION, _make_ro_cb(1, current, operated, baseline)
            )
            window = min(
                READ_ONLY_WINDOW_SECONDS, max(0.1, deadline - time.monotonic())
            )
            with suppress(TimeoutError):
                await asyncio.wait_for(operated.wait(), timeout=window)
            if operated.is_set():
                return VerifyOutcome.OPERATED
        except BleakError, TimeoutError, OSError:
            pass
        finally:
            if client is not None and client.is_connected:
                with suppress(BleakError, TimeoutError, OSError):
                    await client.disconnect()

        if time.monotonic() + READ_ONLY_GAP_SECONDS < deadline:
            await asyncio.sleep(READ_ONLY_GAP_SECONDS)
        else:
            break

    return VerifyOutcome.TIMEOUT
