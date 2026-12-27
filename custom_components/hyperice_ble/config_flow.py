"""Config and options flows for Hyperice BLE.

Setup supports three paths with zero packet sniffing:
  1. Sign in to Hyperice once (direct email/password or browser SSO link):
     fetches the wrap's 16-byte greeting, immediately discards credentials,
     tokens, and keys, and runs over local Bluetooth afterward.
  2. Paste a 32-character greeting you already have.
  3. Read-only mode with no account and no greeting.

Before local control is saved, Home Assistant connects to the wrap and waits
for the user to physically press the vibration (wavy) or heat button on the pod
in their hand, confirming both physical possession and a working greeting.
"""

import asyncio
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
from homeassistant.const import CONF_ADDRESS, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_DISPLAY_SUFFIX,
    CONF_MODE,
    CONF_OFFLINE_INPUT,
    CONF_REDIRECT_URL,
    CONF_SESSION_GREETING,
    DOMAIN,
    Mode,
    device_title,
)
from .hyperice_account import (
    HypericeAccountError,
    PkceLoginSession,
    async_mint_greeting_with_password,
    async_mint_greeting_with_redirect,
    build_pkce_login_session,
)
from .protocol import (
    CommandNotAllowedError,
    DiscoveredWrap,
    classify_advertisement,
    parse_greeting_hex,
)
from .verify import (
    VERIFY_TIMEOUT_SECONDS,
    VerifyOutcome,
    async_verify_wrap_button_press,
)

EMAIL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))
PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
TEXT_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))


def classify_service_info(
    service_info: BluetoothServiceInfoBleak,
) -> DiscoveredWrap | None:
    """Return Venom 2 discovery metadata if an advertisement matches."""
    return classify_advertisement(
        service_info.name,
        service_info.service_uuids,
        service_info.manufacturer_data,
    )


def _login_schema(default_username: str = "") -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_USERNAME, default=default_username): EMAIL_SELECTOR,
            probatio.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
        }
    )


def _browser_schema() -> probatio.Schema:
    return probatio.Schema({probatio.Required(CONF_REDIRECT_URL): TEXT_SELECTOR})


def _offline_schema() -> probatio.Schema:
    return probatio.Schema({probatio.Required(CONF_OFFLINE_INPUT): PASSWORD_SELECTOR})


class _VerificationMixin:
    """Shared account, offline-key, and physical-button verification steps."""

    hass: HomeAssistant
    _address: str | None
    _options: dict[str, Any]
    _pkce: PkceLoginSession | None
    _verify_task: asyncio.Task[VerifyOutcome] | None
    _verify_placeholders: dict[str, str] | None

    def _wrap_name(self) -> str:
        raise NotImplementedError

    def _base_placeholders(self) -> dict[str, str]:
        assert self._address is not None
        rssi, scanner = "?", "?"
        if info := bluetooth.async_last_service_info(
            self.hass, self._address, connectable=True
        ):
            rssi = str(info.rssi)
            scanner_dev = bluetooth.async_scanner_by_source(self.hass, info.source)
            scanner = scanner_dev.name if scanner_dev is not None else info.source
        return {
            "name": self._wrap_name(),
            "address": self._address,
            "rssi": rssi,
            "scanner": scanner,
            "seconds": str(int(VERIFY_TIMEOUT_SECONDS)),
        }

    def _cancel_verify_task(self) -> None:
        if self._verify_task is not None and not self._verify_task.done():
            self._verify_task.cancel()
        self._verify_task = None

    def _finish_flow(self) -> ConfigFlowResult:
        raise NotImplementedError

    async def async_step_hyperice_login(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in once with Hyperice email and password to mint the greeting."""
        assert self._address is not None
        errors: dict[str, str] = {}
        username = ""
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            password = user_input[CONF_PASSWORD]
            session = async_get_clientsession(self.hass)
            try:
                greeting = await async_mint_greeting_with_password(
                    session,
                    address=self._address,
                    username=username,
                    password=password,
                )
            except HypericeAccountError as err:
                if err.code == "use_browser_sign_in":
                    return await self.async_step_hyperice_browser()
                errors["base"] = err.code
            else:
                self._options = {
                    CONF_MODE: Mode.CONTROL.value,
                    CONF_SESSION_GREETING: greeting.hex(),
                }
                return await self.async_step_verify()

        return self.async_show_form(  # type: ignore[attr-defined]
            step_id="hyperice_login",
            data_schema=_login_schema(username),
            errors=errors,
            description_placeholders={"name": self._wrap_name()},
        )

    async def async_step_hyperice_browser(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in via browser PKCE link (supports Google, Apple, and 2FA)."""
        assert self._address is not None
        if self._pkce is None:
            self._pkce = build_pkce_login_session()

        errors: dict[str, str] = {}
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            try:
                greeting = await async_mint_greeting_with_redirect(
                    session,
                    address=self._address,
                    pkce=self._pkce,
                    redirect_or_code=user_input[CONF_REDIRECT_URL],
                )
            except HypericeAccountError as err:
                errors["base"] = err.code
                self._pkce = build_pkce_login_session()
            else:
                self._pkce = None
                self._options = {
                    CONF_MODE: Mode.CONTROL.value,
                    CONF_SESSION_GREETING: greeting.hex(),
                }
                return await self.async_step_verify()

        return self.async_show_form(  # type: ignore[attr-defined]
            step_id="hyperice_browser",
            data_schema=_browser_schema(),
            errors=errors,
            description_placeholders={
                "name": self._wrap_name(),
                "auth_url": self._pkce.authorize_url,
            },
        )

    async def async_step_offline_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Paste an existing 32-hex session greeting."""
        assert self._address is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                greeting = parse_greeting_hex(user_input[CONF_OFFLINE_INPUT])
            except ValueError, CommandNotAllowedError:
                errors[CONF_OFFLINE_INPUT] = "invalid_offline_key"
            else:
                self._options = {
                    CONF_MODE: Mode.CONTROL.value,
                    CONF_SESSION_GREETING: greeting.hex(),
                }
                return await self.async_step_verify()

        return self.async_show_form(  # type: ignore[attr-defined]
            step_id="offline_key",
            data_schema=_offline_schema(),
            errors=errors,
            description_placeholders={"name": self._wrap_name()},
        )

    async def async_step_verify(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Wait for the user to press a physical button on the Venom 2 pod."""
        del user_input
        assert self._address is not None
        if self._verify_task is None:
            greeting_hex = self._options.get(CONF_SESSION_GREETING)
            greeting = bytes.fromhex(greeting_hex) if greeting_hex else None
            self._verify_placeholders = self._base_placeholders()
            self._verify_task = self.hass.async_create_background_task(
                async_verify_wrap_button_press(
                    self.hass,
                    self._address,
                    self._wrap_name(),
                    greeting=greeting,
                    timeout=VERIFY_TIMEOUT_SECONDS,
                ),
                "hyperice_ble button check",
                eager_start=False,
            )

        if not self._verify_task.done():
            assert self._verify_placeholders is not None
            return self.async_show_progress(  # type: ignore[attr-defined]
                step_id="verify",
                progress_action="press_wrap_button",
                progress_task=self._verify_task,
                description_placeholders=self._verify_placeholders,
            )

        task, self._verify_task = self._verify_task, None
        outcome = (
            task.result()
            if not task.cancelled() and task.exception() is None
            else VerifyOutcome.TIMEOUT
        )
        if outcome is VerifyOutcome.OPERATED:
            next_step = "verified"
        elif outcome is VerifyOutcome.GREETING_REJECTED:
            next_step = "greeting_failed"
        elif self._options.get(CONF_MODE) == Mode.CONTROL.value:
            next_step = "verify_failed_control"
        else:
            next_step = "verify_failed_read_only"
        return self.async_show_progress_done(  # type: ignore[attr-defined]
            next_step_id=next_step
        )

    async def async_step_verified(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Finish setup once physical button press is confirmed."""
        del user_input
        return self._finish_flow()

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Finish read-only setup without button check."""
        del user_input
        self._options = {CONF_MODE: Mode.READ_ONLY.value}
        return self._finish_flow()

    async def async_step_finish_read_only(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fall back cleanly to read-only mode."""
        del user_input
        self._options = {CONF_MODE: Mode.READ_ONLY.value}
        return self._finish_flow()

    async def async_step_verify_failed_control(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Require retry for local control or fall back to read-only mode."""
        del user_input
        return self.async_show_menu(  # type: ignore[attr-defined]
            step_id="verify_failed_control",
            menu_options=["verify", "finish_read_only"],
            description_placeholders=self._base_placeholders(),
        )

    async def async_step_verify_failed_read_only(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer retry or proceeding in read-only mode."""
        del user_input
        return self.async_show_menu(  # type: ignore[attr-defined]
            step_id="verify_failed_read_only",
            menu_options=["verify", "finish"],
            description_placeholders=self._base_placeholders(),
        )


class HypericeBleConfigFlow(_VerificationMixin, ConfigFlow, domain=DOMAIN):
    """Handle Bluetooth and manual setup flows for Hyperice BLE."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._address: str | None = None
        self._discovered_wrap: DiscoveredWrap | None = None
        self._discovered: dict[str, tuple[DiscoveredWrap, int]] = {}
        self._options: dict[str, Any] = {}
        self._pkce: PkceLoginSession | None = None
        self._verify_task: asyncio.Task[VerifyOutcome] | None = None
        self._verify_placeholders: dict[str, str] | None = None

    @staticmethod
    @callback
    @override
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> HypericeBleOptionsFlow:
        """Return the options flow."""
        del config_entry
        return HypericeBleOptionsFlow()

    @callback
    @override
    def async_remove(self) -> None:
        """Cancel any active verification task when the flow closes."""
        self._cancel_verify_task()

    def _wrap_name(self) -> str:
        assert self._discovered_wrap is not None
        return device_title(self._discovered_wrap.display_suffix)

    def _finish_flow(self) -> ConfigFlowResult:
        assert self._discovered_wrap is not None
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=self._wrap_name(),
            data={CONF_DISPLAY_SUFFIX: self._discovered_wrap.display_suffix},
            options=self._options,
        )

    @override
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
        self.context["title_placeholders"] = {"name": self._wrap_name()}
        return await self.async_step_wrap()

    @override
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
            self.context["title_placeholders"] = {"name": self._wrap_name()}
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
        """Present setup options for the discovered wrap."""
        del user_input
        return self.async_show_menu(
            step_id="wrap",
            menu_options=[
                "hyperice_login",
                "hyperice_browser",
                "offline_key",
                "read_only_menu",
            ],
            description_placeholders=self._base_placeholders(),
        )

    async def async_step_read_only_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer physical button confirmation or immediate read-only setup."""
        del user_input
        self._options = {CONF_MODE: Mode.READ_ONLY.value}
        return self.async_show_menu(
            step_id="read_only_menu",
            menu_options=["verify", "finish"],
            description_placeholders=self._base_placeholders(),
        )

    async def async_step_greeting_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain that the wrap closed the link after receiving the greeting."""
        del user_input
        return self.async_show_menu(
            step_id="greeting_failed",
            menu_options=["wrap", "finish_read_only"],
            description_placeholders=self._base_placeholders(),
        )


class HypericeBleOptionsFlow(_VerificationMixin, OptionsFlowWithReload):
    """Allow switching modes or updating the greeting with button verification."""

    def __init__(self) -> None:
        """Initialize the options flow."""
        self._address: str | None = None
        self._options: dict[str, Any] = {}
        self._pkce: PkceLoginSession | None = None
        self._verify_task: asyncio.Task[VerifyOutcome] | None = None
        self._verify_placeholders: dict[str, str] | None = None

    @callback
    @override
    def async_remove(self) -> None:
        """Cancel any active verification task when the options flow closes."""
        self._cancel_verify_task()

    def _wrap_name(self) -> str:
        return self.config_entry.title

    def _finish_flow(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._options)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Present mode and sign-in choices."""
        del user_input
        assert self.config_entry.unique_id is not None
        self._address = self.config_entry.unique_id.upper()
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "hyperice_login",
                "hyperice_browser",
                "offline_key",
                "finish_read_only",
            ],
            description_placeholders=self._base_placeholders(),
        )

    async def async_step_greeting_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick another method or switch to read-only mode."""
        del user_input
        return self.async_show_menu(
            step_id="greeting_failed",
            menu_options=["init", "finish_read_only"],
            description_placeholders=self._base_placeholders(),
        )
