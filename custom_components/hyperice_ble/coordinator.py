"""Bluetooth session and state coordinator for one Hyperice Venom 2 wrap."""

import asyncio
from collections.abc import Callable
from contextlib import suppress
import logging
import time
from typing import Any

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothCallbackMatcher,
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    COMMAND_TIMEOUT,
    CONF_DISPLAY_SUFFIX,
    CONF_MODE,
    CONF_SESSION_GREETING,
    DEFAULT_MODE,
    DOMAIN,
    GREETING_REJECTED_RETRY,
    GREETING_SHORT_SESSION_THRESHOLD,
    IN_RANGE_TIMEOUT,
    READ_ONLY_POLL_INTERVAL,
    RECONNECT_MAX,
    RECONNECT_MIN,
    RSSI_REPORT_INTERVAL,
    STABLE_SESSION,
    Mode,
    device_title,
)
from .models import VenomState
from .protocol import (
    DEFAULT_DURATION_MINUTES,
    HEAT_TARGET_CELSIUS,
    VENOM2_NOTIFY_UUIDS,
    VENOM2_READ_UUIDS,
    CommandNotAllowedError,
    FaultKind,
    GattWrite,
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
    classify_advertisement,
    decode_characteristic,
    parse_greeting_hex,
)

_LOGGER = logging.getLogger(__name__)

type HypericeConfigEntry = ConfigEntry[HypericeCoordinator]

_SESSION_ERRORS = (BleakError, TimeoutError, OSError, EOFError, CommandNotAllowedError)
ISSUE_GREETING_REJECTED = "greeting_rejected"


def _service_table(client: BleakClient) -> list[dict[str, Any]]:
    """Return discovered GATT service and characteristic UUIDs for diagnostics."""
    return [
        {
            "uuid": str(service.uuid),
            "characteristics": [
                {
                    "uuid": str(characteristic.uuid),
                    "properties": sorted(characteristic.properties),
                }
                for characteristic in service.characteristics
            ],
        }
        for service in client.services
    ]


class HypericeCoordinator(DataUpdateCoordinator[None]):
    """Manages Bluetooth discovery, sessions, and commands for one Venom 2 wrap."""

    config_entry: HypericeConfigEntry

    def __init__(self, hass: HomeAssistant, entry: HypericeConfigEntry) -> None:
        """Initialize the coordinator."""
        address = entry.unique_id
        assert address is not None
        self.address = address.upper()
        suffix = entry.data.get(CONF_DISPLAY_SUFFIX)
        name = entry.title or device_title(suffix)
        super().__init__(hass, _LOGGER, config_entry=entry, name=name)
        self.state = VenomState(name=name)
        self.mode = Mode(entry.options.get(CONF_MODE, DEFAULT_MODE.value))
        greeting_hex = entry.options.get(CONF_SESSION_GREETING, "")
        self._greeting: bytes | None = (
            parse_greeting_hex(greeting_hex)
            if self.mode is Mode.CONTROL and greeting_hex
            else None
        )
        self._client: BleakClient | None = None
        self._write_lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._stopping = False
        self._task: asyncio.Task[None] | None = None
        self._unsub_adv: CALLBACK_TYPE | None = None
        self._unsub_tick: CALLBACK_TYPE | None = None
        self._last_seen_monotonic: float | None = None
        self._last_rssi_report = 0.0
        self._last_poll_monotonic = 0.0
        self._services_snapshot: list[dict[str, Any]] = []
        self._connect_attempts = 0
        self._sessions_opened = 0

    @property
    def control_enabled(self) -> bool:
        """Return whether the entry is configured in local control mode."""
        return self.mode is Mode.CONTROL and self._greeting is not None

    @property
    def in_range(self) -> bool:
        """Return whether the wrap has advertised recently."""
        return self.state.in_range

    @property
    def in_session(self) -> bool:
        """Return whether an active GATT session is currently open."""
        return self.state.in_session

    @property
    def target_temperature_c(self) -> int | None:
        """Return the target temperature in degrees Celsius for the selected heat."""
        if self.state.heat is None:
            return None
        return HEAT_TARGET_CELSIUS[self.state.heat]

    @callback
    def async_start(self) -> None:
        """Start listening for advertisements and running background sessions."""
        self._stopping = False
        self._unsub_adv = bluetooth.async_register_callback(
            self.hass,
            self._async_on_advertisement,
            BluetoothCallbackMatcher(address=self.address, connectable=True),
            BluetoothScanningMode.ACTIVE,
        )
        if info := bluetooth.async_last_service_info(
            self.hass, self.address, connectable=True
        ):
            self._async_on_advertisement(info, BluetoothChange.ADVERTISEMENT)
        self._unsub_tick = async_track_time_interval(
            self.hass,
            self._async_check_range,
            dt_util.dt.timedelta(seconds=RSSI_REPORT_INTERVAL),
        )
        self._task = self.config_entry.async_create_background_task(
            self.hass,
            self._async_run_loop(),
            f"{DOMAIN}_{self.address}",
        )

    async def async_stop(self) -> None:
        """Stop background tasks and close any open BLE connection."""
        self._stopping = True
        if self._unsub_adv is not None:
            self._unsub_adv()
            self._unsub_adv = None
        if self._unsub_tick is not None:
            self._unsub_tick()
            self._unsub_tick = None
        self._wake.set()
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self._async_close_client()

    @callback
    def _async_on_advertisement(
        self,
        service_info: BluetoothServiceInfoBleak,
        change: BluetoothChange,
    ) -> None:
        """Handle a connectable advertisement from this wrap."""
        del change
        if (
            classify_advertisement(
                service_info.name,
                service_info.service_uuids,
                service_info.manufacturer_data,
            )
            is None
        ):
            return
        now = time.monotonic()
        was_in_range = self.state.in_range
        self._last_seen_monotonic = now
        self.state.in_range = True
        # An advertising wrap is not plugged into its 18V charger (charging stops BLE).
        if self.state.session_state is SessionState.CHARGING and not self.in_session:
            self.state.session_state = SessionState.IDLE
        rssi_due = (now - self._last_rssi_report) >= RSSI_REPORT_INTERVAL
        if not was_in_range or rssi_due:
            self.state.rssi = service_info.rssi
            self._last_rssi_report = now
            self.async_update_listeners()
        self._wake.set()

    @callback
    def _async_check_range(self, _now: Any) -> None:
        """Mark the wrap out of range once advertisements have stopped."""
        if self.state.in_session:
            if info := bluetooth.async_last_service_info(
                self.hass, self.address, connectable=True
            ):
                self.state.rssi = info.rssi
                self.async_update_listeners()
            return
        if (
            self.state.in_range
            and self._last_seen_monotonic is not None
            and (time.monotonic() - self._last_seen_monotonic) >= IN_RANGE_TIMEOUT
        ):
            self.state.in_range = False
            self.async_update_listeners()

    async def _async_run_loop(self) -> None:
        """Maintain sessions in control mode or periodic reads in read-only mode."""
        delay = RECONNECT_MIN
        while not self._stopping:
            if not self.state.in_range:
                await self._wake.wait()
            self._wake.clear()
            if self._stopping:
                break

            now = time.monotonic()
            if not self.control_enabled:
                elapsed = now - self._last_poll_monotonic
                if self._last_poll_monotonic > 0 and elapsed < READ_ONLY_POLL_INTERVAL:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(
                            self._wake.wait(),
                            timeout=READ_ONLY_POLL_INTERVAL - elapsed,
                        )
                    continue

            ble_device = bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
            if ble_device is None:
                continue

            self._connect_attempts += 1
            started_at = time.monotonic()
            rejected_greeting = False
            try:
                if self.control_enabled:
                    rejected_greeting = await self._async_run_control_session(
                        ble_device
                    )
                else:
                    await self._async_run_read_only_poll(ble_device)
                    self._last_poll_monotonic = time.monotonic()
                    delay = RECONNECT_MIN
                    continue
            except _SESSION_ERRORS as err:
                _LOGGER.debug("Bluetooth session with %s ended: %s", self.name, err)

            if self._stopping:
                break

            if rejected_greeting:
                delay = GREETING_REJECTED_RETRY
            elif (time.monotonic() - started_at) >= STABLE_SESSION:
                delay = RECONNECT_MIN
            else:
                delay = min(delay * 2.0, RECONNECT_MAX)

            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=delay)

    async def _async_run_read_only_poll(self, ble_device: Any) -> None:
        """Connect briefly, read current wrap state, and disconnect before 3.37s."""
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            self.name,
            max_attempts=2,
        )
        try:
            self._services_snapshot = _service_table(client)
            await self._async_read_initial_values(client)
            self._sessions_opened += 1
            self.state.last_sync = dt_util.utcnow()
            self._async_sync_device_registry()
            self.async_update_listeners()
        finally:
            with suppress(BleakError, TimeoutError, OSError):
                await client.disconnect()

    async def _async_run_control_session(self, ble_device: Any) -> bool:
        """Open a persistent control session using the 16-byte 0xFEE2 greeting.

        Returns True if the peripheral rejected the greeting by closing the link
        immediately without entering CHARGING state.
        """
        assert self._greeting is not None
        disconnected = asyncio.Event()

        def _on_disconnect(_cli: BleakClient) -> None:
            disconnected.set()

        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            self.name,
            disconnected_callback=_on_disconnect,
            max_attempts=3,
        )
        t_connected = time.monotonic()
        self._client = client
        greeting_sent = False
        try:
            self._services_snapshot = _service_table(client)
            greeting_cmd = build_greeting_write(self._greeting)
            await client.write_gatt_char(
                greeting_cmd.uuid,
                greeting_cmd.payload,
                response=greeting_cmd.response,
            )
            greeting_sent = True

            present = {
                ch.uuid.lower() for svc in client.services for ch in svc.characteristics
            }
            for uuid in VENOM2_NOTIFY_UUIDS:
                if uuid in present:
                    await client.start_notify(uuid, self._make_notify_handler(uuid))

            await self._async_read_initial_values(client)
            self._sessions_opened += 1
            self.state.in_session = True
            self.state.in_range = True
            self.state.last_sync = dt_util.utcnow()
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id())
            self._async_sync_device_registry()
            self.async_update_listeners()

            await disconnected.wait()
        except _SESSION_ERRORS:
            if not greeting_sent:
                raise
        finally:
            self._client = None
            was_in_session = self.state.in_session
            self.state.in_session = False
            if self.state.session_state is SessionState.CHARGING:
                # Plugging in the 18V charger closes BLE after 66 ms and halts radio.
                self.state.in_range = False
            with suppress(BleakError, TimeoutError, OSError):
                if client.is_connected:
                    await client.disconnect()
            if was_in_session:
                self.async_update_listeners()

        duration = time.monotonic() - t_connected
        if (
            not self._stopping
            and self.state.session_state is not SessionState.CHARGING
            and duration < GREETING_SHORT_SESSION_THRESHOLD
        ):
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._issue_id(),
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=ISSUE_GREETING_REJECTED,
                translation_placeholders={"name": self.state.name},
            )
            return True
        return False

    async def _async_read_initial_values(self, client: BleakClient) -> None:
        """Read all available telemetry characteristics once."""
        present = {
            ch.uuid.lower()
            for svc in client.services
            for ch in svc.characteristics
            if "read" in ch.properties
        }
        for uuid in VENOM2_READ_UUIDS:
            if uuid in present and client.is_connected:
                raw = bytes(await client.read_gatt_char(uuid))
                self._apply_characteristic(uuid, raw)

    def _make_notify_handler(self, uuid: str) -> Callable[[object, bytearray], None]:
        """Build a Bleak notification callback for one characteristic UUID."""

        def _handle(_characteristic: object, data: bytearray) -> None:
            if self._apply_characteristic(uuid, bytes(data)):
                self.state.last_sync = dt_util.utcnow()
                self.async_update_listeners()

        return _handle

    def _apply_characteristic(self, uuid: str, raw: bytes) -> bool:
        """Decode one GATT value into self.state and return True if changed."""
        decoded = decode_characteristic(uuid, raw)
        if decoded is None:
            return False

        field_name = decoded.field
        value = decoded.value
        if field_name == "firmware_version" and isinstance(value, str):
            if self.state.firmware_version == value:
                return False
            self.state.firmware_version = value
            return True

        if field_name == "session_state" and isinstance(value, SessionState):
            changed = self.state.session_state != value
            self.state.session_state = value
            if value is not SessionState.RUNNING and self.state.raw_battery is not None:
                self.state.resting_battery = self.state.raw_battery
                if self.state.battery != self.state.raw_battery:
                    self.state.battery = self.state.raw_battery
                    changed = True
            return changed

        if field_name == "battery" and isinstance(value, int):
            self.state.raw_battery = value
            # Venom 2 battery % dips transiently under heater+motor load during
            # RUNNING and rebounds on IDLE; hold resting battery while RUNNING
            # unless no resting reading exists yet or a low-battery fault fires.
            if (
                self.state.session_state is SessionState.RUNNING
                and self.state.resting_battery is not None
                and self.state.fault is not FaultKind.LOW_BATTERY
            ):
                return False
            self.state.resting_battery = value
            if self.state.battery == value:
                return False
            self.state.battery = value
            return True

        if field_name == "heat" and isinstance(value, HeatChoice):
            if self.state.heat == value:
                return False
            self.state.heat = value
            return True

        if field_name == "vibration" and isinstance(value, VibrationChoice):
            if self.state.vibration == value:
                return False
            self.state.vibration = value
            return True

        if field_name == "remaining_seconds" and isinstance(value, int):
            if value > 0 and (
                self.state.duration_minutes is None
                or self.state.session_state is not SessionState.RUNNING
            ):
                snapped = round(value / 300) * 5
                self.state.duration_minutes = max(5, min(30, snapped))
            if self.state.remaining_seconds == value:
                return False
            self.state.remaining_seconds = value
            return True

        if field_name == "fault" and isinstance(value, FaultKind):
            changed = self.state.fault != value
            self.state.fault = value
            if (
                value is FaultKind.LOW_BATTERY
                and self.state.raw_battery is not None
                and self.state.battery != self.state.raw_battery
            ):
                self.state.battery = self.state.raw_battery
                changed = True
            return changed

        if field_name == "wrap_temperature_f" and isinstance(value, float):
            if self.state.wrap_temperature_f == value:
                return False
            self.state.wrap_temperature_f = value
            return True

        return False

    @callback
    def _async_sync_device_registry(self) -> None:
        """Record firmware revision in the Home Assistant device registry."""
        if not self.state.firmware_version:
            return
        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get_device_by_identifier(
            (DOMAIN, self.address), self.config_entry.entry_id
        )
        if device is not None and device.sw_version != self.state.firmware_version:
            dev_reg.async_update_device(
                device.id, sw_version=self.state.firmware_version
            )

    async def _async_close_client(self) -> None:
        """Disconnect the active BleakClient if one is open."""
        client = self._client
        self._client = None
        self.state.in_session = False
        if client is not None and client.is_connected:
            with suppress(BleakError, TimeoutError, OSError):
                await client.disconnect()

    def _issue_id(self) -> str:
        return f"{ISSUE_GREETING_REJECTED}_{self.config_entry.entry_id}"

    def _require_control_client(self) -> BleakClient:
        """Return the connected BleakClient or raise a translated error."""
        if not self.control_enabled:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_mode_required",
            )
        if self._client is None or not self._client.is_connected or not self.in_session:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="not_connected",
            )
        return self._client

    async def _async_write(self, *writes: GattWrite) -> None:
        """Execute one or more validated GATT writes sequentially under lock."""
        client = self._require_control_client()
        async with self._write_lock:
            try:
                for item in writes:
                    await asyncio.wait_for(
                        client.write_gatt_char(
                            item.uuid, item.payload, response=item.response
                        ),
                        timeout=COMMAND_TIMEOUT,
                    )
            except _SESSION_ERRORS as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="command_failed",
                    translation_placeholders={"error": str(err)},
                ) from err

    async def async_set_heat(self, choice: HeatChoice) -> None:
        """Set the wrap heat level (off, low, medium, high)."""
        writes: list[GattWrite] = [build_heat_write(choice)]
        if choice is HeatChoice.OFF and self.state.vibration in (
            None,
            VibrationChoice.OFF,
        ):
            writes.append(build_pause_write())
        await self._async_write(*writes)
        self.state.heat = choice
        self.async_update_listeners()

    async def async_set_vibration(self, choice: VibrationChoice) -> None:
        """Set the wrap vibration pattern (off, steady, intermittent, pattern)."""
        writes: list[GattWrite] = [build_vibration_write(choice)]
        if choice is VibrationChoice.OFF and self.state.heat in (
            None,
            HeatChoice.OFF,
        ):
            writes.append(build_pause_write())
        await self._async_write(*writes)
        self.state.vibration = choice
        self.async_update_listeners()

    async def async_set_duration_minutes(self, minutes: int) -> None:
        """Set the session duration in whole minutes (5..30)."""
        seconds = minutes * 60
        await self._async_write(build_duration_write(seconds))
        self.state.duration_minutes = minutes
        self.state.remaining_seconds = seconds
        self.async_update_listeners()

    async def async_start_session(self) -> None:
        """Start or resume the wrap session."""
        if self.state.heat in (None, HeatChoice.OFF) and self.state.vibration in (
            None,
            VibrationChoice.OFF,
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="heat_or_vibration_required",
            )
        await self._async_write(build_start_write())
        self.state.session_state = SessionState.RUNNING
        self.async_update_listeners()

    async def async_pause_session(self) -> None:
        """Pause an active session while keeping staged heat and vibration."""
        await self._async_write(build_pause_write())
        self.state.session_state = SessionState.IDLE
        self.async_update_listeners()

    async def async_stop_session(self) -> None:
        """Stop the wrap session and clear heat and vibration to off."""
        await self._async_write(*build_stop_writes())
        self.state.heat = HeatChoice.OFF
        self.state.vibration = VibrationChoice.OFF
        self.state.session_state = SessionState.IDLE
        self.async_update_listeners()

    async def async_start_routine(
        self,
        *,
        heat: HeatChoice,
        vibration: VibrationChoice,
        duration_minutes: int = DEFAULT_DURATION_MINUTES,
    ) -> None:
        """Configure heat, vibration, and duration, then start the session."""
        if heat is HeatChoice.OFF and vibration is VibrationChoice.OFF:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="heat_or_vibration_required",
            )
        seconds = duration_minutes * 60
        await self._async_write(
            build_duration_write(seconds),
            build_heat_write(heat),
            build_vibration_write(vibration),
            build_start_write(),
        )
        self.state.duration_minutes = duration_minutes
        self.state.remaining_seconds = seconds
        self.state.heat = heat
        self.state.vibration = vibration
        self.state.session_state = SessionState.RUNNING
        self.async_update_listeners()

    def diagnostics(self) -> dict[str, Any]:
        """Return identifier-free state and counters for diagnostics."""
        return {
            "mode": self.mode.value,
            "in_range": self.state.in_range,
            "in_session": self.state.in_session,
            "firmware_version": self.state.firmware_version,
            "battery": self.state.battery,
            "raw_battery": self.state.raw_battery,
            "wrap_temperature_f": self.state.wrap_temperature_f,
            "heat": self.state.heat.value if self.state.heat else None,
            "vibration": self.state.vibration.value if self.state.vibration else None,
            "remaining_seconds": self.state.remaining_seconds,
            "session_state": (
                self.state.session_state.value if self.state.session_state else None
            ),
            "fault": self.state.fault.value if self.state.fault else None,
            "last_sync": (
                self.state.last_sync.isoformat() if self.state.last_sync else None
            ),
            "connect_attempts": self._connect_attempts,
            "sessions_opened": self._sessions_opened,
            "services": self._services_snapshot,
        }
