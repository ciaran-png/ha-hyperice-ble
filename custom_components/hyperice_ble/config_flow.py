"""Config and options flows for Hyperice BLE."""

from typing import Any, override

import probatio

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_DISPLAY_SUFFIX,
    CONF_MODE,
    CONF_SESSION_GREETING,
    DEFAULT_MODE,
    DOMAIN,
    Mode,
    device_title,
)
from .protocol import (
    CommandNotAllowedError,
    DiscoveredWrap,
    classify_advertisement,
    parse_greeting_hex,
)

MODE_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[mode.value for mode in Mode],
        translation_key="mode",
        mode=SelectSelectorMode.LIST,
    )
)

GREETING_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def classify_service_info(
    service_info: BluetoothServiceInfoBleak,
) -> DiscoveredWrap | None:
    """Return Venom 2 discovery metadata if an advertisement matches."""
    return classify_advertisement(
        service_info.name,
        service_info.service_uuids,
        service_info.manufacturer_data,
    )


def _mode_schema(default: Mode) -> probatio.Schema:
    return probatio.Schema(
        {probatio.Required(CONF_MODE, default=default.value): MODE_SELECTOR}
    )


def _control_schema(default_greeting: str = "") -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                CONF_SESSION_GREETING, default=default_greeting
            ): GREETING_SELECTOR
        }
    )


class HypericeBleConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle Bluetooth and manual setup flows for Hyperice BLE."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._address: str | None = None
        self._discovered_wrap: DiscoveredWrap | None = None
        self._discovered: dict[str, tuple[DiscoveredWrap, int]] = {}
        self._options: dict[str, Any] = {}

    @staticmethod
    @callback
    @override
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> HypericeBleOptionsFlow:
        """Return the options flow."""
        del config_entry
        return HypericeBleOptionsFlow()

    @property
    def _title(self) -> str:
        assert self._discovered_wrap is not None
        return device_title(self._discovered_wrap.display_suffix)

    def _placeholders(self) -> dict[str, str]:
        """Return placeholders describing how the discovered wrap is heard."""
        assert self._address is not None
        rssi, scanner = "?", "?"
        if info := bluetooth.async_last_service_info(
            self.hass, self._address, connectable=True
        ):
            rssi = str(info.rssi)
            scanner_dev = bluetooth.async_scanner_by_source(self.hass, info.source)
            scanner = scanner_dev.name if scanner_dev is not None else info.source
        return {
            "name": self._title,
            "address": self._address,
            "rssi": rssi,
            "scanner": scanner,
        }

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle automatic discovery of an advertising Venom 2 wrap."""
        wrap = classify_service_info(discovery_info)
        if wrap is None:
            return self.async_abort(reason="not_supported")

        address = discovery_info.address.upper()
        await self.async_set_unique_id(address)
        self._abort_if_unique_id_configured()

        self._address = address
        self._discovered_wrap = wrap
        self.context["title_placeholders"] = {"name": self._title}
        return await self.async_step_wrap()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose from advertising wraps within Bluetooth range."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._address = address
            self._discovered_wrap = self._discovered[address][0]
            self.context["title_placeholders"] = {"name": self._title}
            return await self.async_step_wrap()

        configured = self._async_current_ids(include_ignore=False)
        found: dict[str, tuple[DiscoveredWrap, int]] = {}
        for info in bluetooth.async_discovered_service_info(
            self.hass, connectable=True
        ):
            address = info.address.upper()
            if address in configured:
                continue
            wrap = classify_service_info(info)
            if wrap is None:
                continue
            prev = found.get(address)
            if prev is None or info.rssi > prev[1]:
                found[address] = (wrap, info.rssi)

        if not found:
            return self.async_abort(reason="no_devices_found")

        self._discovered = dict(
            sorted(found.items(), key=lambda item: item[1][1], reverse=True)
        )
        choices = {
            addr: f"{device_title(wrap.display_suffix)} ({rssi} dBm, {addr})"
            for addr, (wrap, rssi) in self._discovered.items()
        }
        schema = probatio.Schema(
            {probatio.Required(CONF_ADDRESS): probatio.In(choices)}
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_wrap(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose between read-only mode and local control mode."""
        if user_input is not None:
            mode = Mode(user_input[CONF_MODE])
            self._options = {CONF_MODE: mode.value}
            if mode is Mode.CONTROL:
                return await self.async_step_control()
            return self._create_wrap_entry()

        return self.async_show_form(
            step_id="wrap",
            data_schema=_mode_schema(DEFAULT_MODE),
            description_placeholders=self._placeholders(),
        )

    async def async_step_control(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect and validate the 16-byte 0xFEE2 session greeting."""
        errors: dict[str, str] = {}
        entered = ""
        if user_input is not None:
            entered = user_input[CONF_SESSION_GREETING]
            try:
                greeting = parse_greeting_hex(entered)
            except ValueError, CommandNotAllowedError:
                errors[CONF_SESSION_GREETING] = "invalid_greeting"
            else:
                self._options[CONF_SESSION_GREETING] = greeting.hex()
                return self._create_wrap_entry()

        return self.async_show_form(
            step_id="control",
            data_schema=_control_schema(entered),
            errors=errors,
            description_placeholders=self._placeholders(),
        )

    def _create_wrap_entry(self) -> ConfigFlowResult:
        assert self._discovered_wrap is not None
        return self.async_create_entry(
            title=self._title,
            data={CONF_DISPLAY_SUFFIX: self._discovered_wrap.display_suffix},
            options=self._options,
        )


class HypericeBleOptionsFlow(OptionsFlowWithReload):
    """Allow switching between read-only mode and local control mode."""

    def __init__(self) -> None:
        """Initialize the options flow."""
        self._options: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select the operating mode."""
        if user_input is not None:
            mode = Mode(user_input[CONF_MODE])
            self._options = {CONF_MODE: mode.value}
            if mode is Mode.CONTROL:
                return await self.async_step_control()
            return self.async_create_entry(data=self._options)

        current = Mode(self.config_entry.options.get(CONF_MODE, DEFAULT_MODE.value))
        return self.async_show_form(step_id="init", data_schema=_mode_schema(current))

    async def async_step_control(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update the 16-byte 0xFEE2 session greeting."""
        errors: dict[str, str] = {}
        existing = self.config_entry.options.get(CONF_SESSION_GREETING, "")
        if user_input is not None:
            existing = user_input[CONF_SESSION_GREETING]
            try:
                greeting = parse_greeting_hex(existing)
            except ValueError, CommandNotAllowedError:
                errors[CONF_SESSION_GREETING] = "invalid_greeting"
            else:
                self._options[CONF_SESSION_GREETING] = greeting.hex()
                return self.async_create_entry(data=self._options)

        return self.async_show_form(
            step_id="control",
            data_schema=_control_schema(existing),
            errors=errors,
        )
