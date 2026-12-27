"""Unit tests for one-time Hyperice sign-in and physical button verification."""

import asyncio
from typing import Any, Self

import aiohttp
import pytest

from custom_components.hyperice_ble.hyperice_account import (
    HYPERICE_LOGOUT_URL,
    HYPERICE_SALTS_URL,
    HYPERICE_TOKEN_EXCHANGE_URL,
    OKTA_AUTHN_URL,
    OKTA_TOKEN_URL,
    HypericeAccountError,
    _check_allowed_url,
    async_mint_greeting_with_password,
    async_mint_greeting_with_redirect,
    build_pkce_login_session,
    extract_auth_code,
)
from custom_components.hyperice_ble.protocol.const import (
    UUID_VENOM2_HEAT,
    UUID_VENOM2_VIBRATION,
)
from custom_components.hyperice_ble.verify import (
    VerifyOutcome,
    async_verify_wrap_button_press,
)
from homeassistant.core import HomeAssistant

from . import SAMPLE_GREETING, WRAP_ADDRESS
from .common import inject_service_info, make_service_info
from .sim import SimNetwork

SYNTHETIC_SALT_STR = ", ".join(f"0x{i:02x}" for i in range(16))


class _FakeResponse:
    def __init__(
        self,
        status: int,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def json(self, content_type: str | None = None) -> Any:
        del content_type
        return self._body


class _FakeSession:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[tuple[str, str, bool]] = []

    def post(
        self, url: str, *, allow_redirects: bool = True, **kwargs: Any
    ) -> _FakeResponse:
        self.calls.append(("POST", url, allow_redirects))
        return self._handler("POST", url, kwargs)

    def get(
        self, url: str, *, allow_redirects: bool = True, **kwargs: Any
    ) -> _FakeResponse:
        self.calls.append(("GET", url, allow_redirects))
        return self._handler("GET", url, kwargs)


def test_pkce_repr_and_allowed_urls_and_extract_code() -> None:
    pkce = build_pkce_login_session()
    assert pkce.code_verifier not in repr(pkce)
    assert "auth.hyperice.com" in pkce.authorize_url

    with pytest.raises(HypericeAccountError) as err:
        _check_allowed_url("https://evil.example.com/v1/token")
    assert err.value.code == "cannot_reach_hyperice"

    with pytest.raises(HypericeAccountError):
        _check_allowed_url("http://auth.hyperice.com/v1/token")

    code = extract_auth_code(
        f"com.okta.hyperice:/login?code=abc12345&state={pkce.state}",
        expected_state=pkce.state,
    )
    assert code == "abc12345"
    assert extract_auth_code("rawcode12345") == "rawcode12345"

    for bad in (
        "",
        "short",
        "com.okta.hyperice:/login?error=access_denied",
        "com.okta.hyperice:/login?state=wrong&code=abc12345",
        "com.okta.hyperice:/login?state=" + pkce.state,
    ):
        with pytest.raises(HypericeAccountError):
            extract_auth_code(bad, expected_state=pkce.state)


async def test_mint_greeting_with_password_and_logout() -> None:
    def _handler(method: str, url: str, _kw: dict[str, Any]) -> _FakeResponse:
        if url == OKTA_AUTHN_URL:
            return _FakeResponse(200, {"status": "SUCCESS", "sessionToken": "st_test"})
        if "/v1/authorize?" in url:
            state = url.split("state=", 1)[1].split("&", 1)[0]
            return _FakeResponse(
                302,
                headers={
                    "Location": f"com.okta.hyperice:/login?code=code_ok_123&state={state}"
                },
            )
        if url == OKTA_TOKEN_URL:
            return _FakeResponse(200, {"access_token": "okta_tok"})
        if url == HYPERICE_TOKEN_EXCHANGE_URL:
            return _FakeResponse(
                200,
                {
                    "data": {
                        "access_token": "hyp_access",
                        "refresh_token": "hyp_refresh",
                    }
                },
            )
        if url == HYPERICE_SALTS_URL:
            return _FakeResponse(
                200,
                {
                    "data": [
                        {
                            "device_id": 1,
                            "model_number": 99,
                            "salt": SYNTHETIC_SALT_STR,
                        },
                        {
                            "device_id": 2,
                            "model_number": 13,
                            "salt": SYNTHETIC_SALT_STR,
                        },
                    ]
                },
            )
        if url == HYPERICE_LOGOUT_URL:
            return _FakeResponse(200, {})
        raise AssertionError(f"Unexpected {method} {url}")

    fake = _FakeSession(_handler)
    greeting = await async_mint_greeting_with_password(
        fake,  # type: ignore[arg-type]
        address=WRAP_ADDRESS,
        username="user@example.com",
        password="pw",
    )
    assert len(greeting) == 16
    assert all(allow_redir is False for _, _, allow_redir in fake.calls)
    assert any(url == HYPERICE_LOGOUT_URL for _, url, _ in fake.calls)


async def test_mint_greeting_browser_redirect_and_error_paths() -> None:
    pkce = build_pkce_login_session()

    def _ok_handler(_m: str, url: str, _kw: dict[str, Any]) -> _FakeResponse:
        if url == OKTA_TOKEN_URL:
            return _FakeResponse(200, {"access_token": "okta_tok"})
        if url == HYPERICE_TOKEN_EXCHANGE_URL:
            return _FakeResponse(200, {"access_token": "hyp_access"})
        if url == HYPERICE_SALTS_URL:
            return _FakeResponse(
                200, [{"model_number": 13, "salt": SYNTHETIC_SALT_STR}]
            )
        return _FakeResponse(200, {})

    greeting = await async_mint_greeting_with_redirect(
        _FakeSession(_ok_handler),  # type: ignore[arg-type]
        address=WRAP_ADDRESS,
        pkce=pkce,
        redirect_or_code=f"com.okta.hyperice:/login?code=authcode99&state={pkce.state}",
    )
    assert len(greeting) == 16

    # Invalid password -> invalid_auth
    with pytest.raises(HypericeAccountError) as exc1:
        await async_mint_greeting_with_password(
            _FakeSession(lambda *_: _FakeResponse(401, {})),  # type: ignore[arg-type]
            address=WRAP_ADDRESS,
            username="u@example.com",
            password="bad",
        )
    assert exc1.value.code == "invalid_auth"

    # MFA challenge -> use_browser_sign_in
    with pytest.raises(HypericeAccountError) as exc2:
        await async_mint_greeting_with_password(
            _FakeSession(lambda *_: _FakeResponse(200, {"status": "MFA_REQUIRED"})),  # type: ignore[arg-type]
            address=WRAP_ADDRESS,
            username="u@example.com",
            password="pw",
        )
    assert exc2.value.code == "use_browser_sign_in"

    # Missing model 13 key -> no_model_key
    def _no_salt(_m: str, url: str, _kw: dict[str, Any]) -> _FakeResponse:
        if url == OKTA_TOKEN_URL:
            return _FakeResponse(200, {"access_token": "okta_tok"})
        if url == HYPERICE_TOKEN_EXCHANGE_URL:
            return _FakeResponse(200, {"access_token": "hyp_access"})
        return _FakeResponse(200, [{"model_number": 5, "salt": SYNTHETIC_SALT_STR}])

    with pytest.raises(HypericeAccountError) as exc3:
        await async_mint_greeting_with_redirect(
            _FakeSession(_no_salt),  # type: ignore[arg-type]
            address=WRAP_ADDRESS,
            pkce=pkce,
            redirect_or_code="authcode99",
        )
    assert exc3.value.code == "no_model_key"

    # Network failure -> cannot_reach_hyperice
    def _net_err(*_args: Any) -> _FakeResponse:
        raise aiohttp.ClientError("offline")

    with pytest.raises(HypericeAccountError) as exc4:
        await async_mint_greeting_with_password(
            _FakeSession(_net_err),  # type: ignore[arg-type]
            address=WRAP_ADDRESS,
            username="u@example.com",
            password="pw",
        )
    assert exc4.value.code == "cannot_reach_hyperice"


async def test_verify_wrap_button_press_control_and_read_only(
    hass: HomeAssistant, network: SimNetwork
) -> None:
    sim = network.add(WRAP_ADDRESS, expected_greeting=bytes.fromhex(SAMPLE_GREETING))
    inject_service_info(hass, make_service_info())

    # 1. Control verification: user taps vibration button -> OPERATED & restored to 0!
    async def _press_vib_soon() -> None:
        for _ in range(15):
            await asyncio.sleep(0)
        sim.push_notify(UUID_VENOM2_VIBRATION, b"\x01")

    task = asyncio.create_task(_press_vib_soon())
    outcome = await async_verify_wrap_button_press(
        hass,
        WRAP_ADDRESS,
        "Venom 2 (CCBBAA)",
        greeting=bytes.fromhex(SAMPLE_GREETING),
        timeout=2.0,
    )
    await task
    assert outcome is VerifyOutcome.OPERATED
    assert sim.registers[UUID_VENOM2_VIBRATION] == b"\x00"

    # 2. Rejected greeting -> GREETING_REJECTED
    sim.reject_greeting = True
    rejected = await async_verify_wrap_button_press(
        hass,
        WRAP_ADDRESS,
        "Venom 2 (CCBBAA)",
        greeting=bytes.fromhex(SAMPLE_GREETING),
        timeout=2.0,
    )
    assert rejected is VerifyOutcome.GREETING_REJECTED
    sim.reject_greeting = False

    # 3. Timeout when nobody presses a button -> TIMEOUT
    timed_out = await async_verify_wrap_button_press(
        hass,
        WRAP_ADDRESS,
        "Venom 2 (CCBBAA)",
        greeting=bytes.fromhex(SAMPLE_GREETING),
        timeout=0.05,
    )
    assert timed_out is VerifyOutcome.TIMEOUT

    # 4. Read-only verification without greeting: user taps heat button -> OPERATED
    async def _press_heat_soon() -> None:
        await asyncio.sleep(0.02)
        sim.push_notify(UUID_VENOM2_HEAT, b"\x02")

    task2 = asyncio.create_task(_press_heat_soon())
    ro_outcome = await async_verify_wrap_button_press(
        hass,
        WRAP_ADDRESS,
        "Venom 2 (CCBBAA)",
        greeting=None,
        timeout=1.5,
    )
    await task2
    assert ro_outcome is VerifyOutcome.OPERATED
