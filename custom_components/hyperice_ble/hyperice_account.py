"""One-time Hyperice account lookup to mint a wrap's 16-byte BLE greeting.

Rules kept by this module:
- Only the 16-byte 0xFEE2 greeting for the target Bluetooth address is returned.
- Email, password, OAuth tokens, and the 16-byte model key are never logged,
  never persisted, and never included in exception messages.
- Requests go only over HTTPS to auth.hyperice.com and app.hyperice.com with
  redirects disabled so credentials and tokens never leave those two hosts.
"""

import base64
from contextlib import suppress
from dataclasses import dataclass
import hashlib
import secrets
from typing import Any, Final
from urllib.parse import parse_qs, urlencode, urlsplit

import aiohttp

from .protocol import MODEL_VENOM_2, compute_session_greeting, parse_model_key_string

OKTA_HOST: Final = "auth.hyperice.com"
API_HOST: Final = "app.hyperice.com"
ALLOWED_HOSTS: Final = frozenset({OKTA_HOST, API_HOST})

OKTA_ISSUER: Final = f"https://{OKTA_HOST}/oauth2/aus619tha4MX4uCpD5d7"
OKTA_AUTHN_URL: Final = f"https://{OKTA_HOST}/api/v1/authn"
OKTA_AUTHORIZE_URL: Final = f"{OKTA_ISSUER}/v1/authorize"
OKTA_TOKEN_URL: Final = f"{OKTA_ISSUER}/v1/token"
OKTA_CLIENT_ID: Final = "0oakwie198K20aClP5d7"
OKTA_REDIRECT_URI: Final = "com.okta.hyperice:/login"
OKTA_SCOPE: Final = "openid profile offline_access"

HYPERICE_TOKEN_EXCHANGE_URL: Final = f"https://{API_HOST}/v1/auth/okta-token-exchange"
HYPERICE_SALTS_URL: Final = f"https://{API_HOST}/v1/device/salts"
HYPERICE_LOGOUT_URL: Final = f"https://{API_HOST}/v1/auth/logout"

REQUEST_TIMEOUT_SECONDS: Final = 15.0
USER_AGENT: Final = "okhttp/4.12.0"


class HypericeAccountError(Exception):
    """Raised with a short translation error code and zero sensitive values."""

    def __init__(self, code: str) -> None:
        """Initialize with a short error key."""
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class PkceLoginSession:
    """Ephemeral OAuth2 PKCE parameters for browser-based sign-in."""

    authorize_url: str
    code_verifier: str
    state: str

    def __repr__(self) -> str:
        """Hide PKCE verifier in debug representations."""
        return "PkceLoginSession(<redacted>)"


def _check_allowed_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise HypericeAccountError("cannot_reach_hyperice")


def build_pkce_login_session() -> PkceLoginSession:
    """Create a fresh OAuth2 PKCE browser sign-in URL and verifier."""
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    state = secrets.token_urlsafe(24)
    query = urlencode(
        {
            "client_id": OKTA_CLIENT_ID,
            "response_type": "code",
            "scope": OKTA_SCOPE,
            "redirect_uri": OKTA_REDIRECT_URI,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return PkceLoginSession(
        authorize_url=f"{OKTA_AUTHORIZE_URL}?{query}",
        code_verifier=verifier,
        state=state,
    )


def extract_auth_code(redirect_or_code: str, expected_state: str | None = None) -> str:
    """Extract the OAuth2 authorization code from a redirect URL or raw code."""
    text = redirect_or_code.strip()
    if not text:
        raise HypericeAccountError("invalid_redirect")
    if "code=" in text or "://" in text or text.startswith("com.okta.hyperice:"):
        parsed = urlsplit(text)
        params = parse_qs(parsed.query)
        if "error" in params:
            raise HypericeAccountError("invalid_auth")
        if (
            expected_state
            and "state" in params
            and params["state"][0] != expected_state
        ):
            raise HypericeAccountError("invalid_redirect")
        codes = params.get("code")
        if not codes or not codes[0].strip():
            raise HypericeAccountError("invalid_redirect")
        return codes[0].strip()
    if " " in text or len(text) < 8:
        raise HypericeAccountError("invalid_redirect")
    return text


def _unwrap_data(payload: Any) -> Any:
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def _extract_model_key(salts_payload: Any, model_number: int = MODEL_VENOM_2) -> bytes:
    entries = _unwrap_data(salts_payload)
    if isinstance(entries, dict) and "salts" in entries:
        entries = entries["salts"]
    if not isinstance(entries, list):
        raise HypericeAccountError("hyperice_changed")

    chosen: bytes | None = None
    for item in entries:
        if not isinstance(item, dict):
            continue
        mdl = item.get("model_number", item.get("modelNumber"))
        salt_str = item.get("salt")
        if mdl == model_number and isinstance(salt_str, str) and salt_str.strip():
            try:
                chosen = parse_model_key_string(salt_str)
            except ValueError:
                continue
    if chosen is None:
        raise HypericeAccountError("no_model_key")
    return chosen


async def _async_exchange_code_for_greeting(
    session: aiohttp.ClientSession,
    *,
    address: str,
    auth_code: str,
    code_verifier: str,
) -> bytes:
    """Exchange an Okta authorization code for the wrap's 16-byte greeting."""
    _check_allowed_url(OKTA_TOKEN_URL)
    _check_allowed_url(HYPERICE_TOKEN_EXCHANGE_URL)
    _check_allowed_url(HYPERICE_SALTS_URL)
    _check_allowed_url(HYPERICE_LOGOUT_URL)

    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
    try:
        async with session.post(
            OKTA_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": OKTA_CLIENT_ID,
                "redirect_uri": OKTA_REDIRECT_URI,
                "code": auth_code,
                "code_verifier": code_verifier,
            },
            headers={
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
            allow_redirects=False,
            timeout=timeout,
        ) as resp:
            if resp.status in (400, 401):
                raise HypericeAccountError("invalid_auth")
            if resp.status == 429:
                raise HypericeAccountError("rate_limited")
            if resp.status != 200:
                raise HypericeAccountError("hyperice_changed")
            token_json = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise HypericeAccountError("cannot_reach_hyperice") from err

    okta_access = (
        token_json.get("access_token") if isinstance(token_json, dict) else None
    )
    if not isinstance(okta_access, str) or not okta_access:
        raise HypericeAccountError("hyperice_changed")

    hyperice_access: str | None = None
    hyperice_refresh: str | None = None
    try:
        async with session.post(
            HYPERICE_TOKEN_EXCHANGE_URL,
            json={"access_token": okta_access},
            headers={
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
            allow_redirects=False,
            timeout=timeout,
        ) as ex_resp:
            if ex_resp.status in (401, 403):
                raise HypericeAccountError("invalid_auth")
            if ex_resp.status == 429:
                raise HypericeAccountError("rate_limited")
            if ex_resp.status not in (200, 201):
                raise HypericeAccountError("hyperice_changed")
            ex_body = _unwrap_data(await ex_resp.json(content_type=None))
            if isinstance(ex_body, dict):
                hyperice_access = ex_body.get("access_token")
                hyperice_refresh = ex_body.get("refresh_token")

        if not isinstance(hyperice_access, str) or not hyperice_access:
            raise HypericeAccountError("hyperice_changed")

        async with session.get(
            HYPERICE_SALTS_URL,
            headers={
                "Authorization": f"Bearer {hyperice_access}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
            allow_redirects=False,
            timeout=timeout,
        ) as salts_resp:
            if salts_resp.status in (401, 403):
                raise HypericeAccountError("invalid_auth")
            if salts_resp.status != 200:
                raise HypericeAccountError("hyperice_changed")
            salts_json = await salts_resp.json(content_type=None)

        model_key = _extract_model_key(salts_json, MODEL_VENOM_2)
        return compute_session_greeting(address, model_key)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise HypericeAccountError("cannot_reach_hyperice") from err
    finally:
        if isinstance(hyperice_refresh, str) and hyperice_refresh:
            with suppress(aiohttp.ClientError, TimeoutError):
                async with session.post(
                    HYPERICE_LOGOUT_URL,
                    json={"refresh_token": hyperice_refresh},
                    headers={"User-Agent": USER_AGENT},
                    allow_redirects=False,
                    timeout=timeout,
                ):
                    pass


async def async_mint_greeting_with_password(
    session: aiohttp.ClientSession,
    *,
    address: str,
    username: str,
    password: str,
) -> bytes:
    """Sign in once with email and password, return 16B greeting, and log out."""
    _check_allowed_url(OKTA_AUTHN_URL)
    pkce = build_pkce_login_session()
    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)

    try:
        async with session.post(
            OKTA_AUTHN_URL,
            json={"username": username.strip(), "password": password},
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
            allow_redirects=False,
            timeout=timeout,
        ) as authn_resp:
            if authn_resp.status == 401:
                raise HypericeAccountError("invalid_auth")
            if authn_resp.status == 429:
                raise HypericeAccountError("rate_limited")
            if authn_resp.status in (403, 404, 405):
                raise HypericeAccountError("use_browser_sign_in")
            if authn_resp.status != 200:
                raise HypericeAccountError("hyperice_changed")
            authn_json = await authn_resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise HypericeAccountError("cannot_reach_hyperice") from err

    status = authn_json.get("status") if isinstance(authn_json, dict) else None
    session_token = (
        authn_json.get("sessionToken") if isinstance(authn_json, dict) else None
    )
    if status != "SUCCESS" or not isinstance(session_token, str) or not session_token:
        raise HypericeAccountError("use_browser_sign_in")

    auth_url = f"{pkce.authorize_url}&{urlencode({'sessionToken': session_token})}"
    _check_allowed_url(auth_url)
    try:
        async with session.get(
            auth_url,
            headers={"User-Agent": USER_AGENT},
            allow_redirects=False,
            timeout=timeout,
        ) as redir_resp:
            location = redir_resp.headers.get("Location", "")
    except (aiohttp.ClientError, TimeoutError) as err:
        raise HypericeAccountError("cannot_reach_hyperice") from err

    if not location:
        raise HypericeAccountError("use_browser_sign_in")
    code = extract_auth_code(location, expected_state=pkce.state)
    return await _async_exchange_code_for_greeting(
        session,
        address=address,
        auth_code=code,
        code_verifier=pkce.code_verifier,
    )


async def async_mint_greeting_with_redirect(
    session: aiohttp.ClientSession,
    *,
    address: str,
    pkce: PkceLoginSession,
    redirect_or_code: str,
) -> bytes:
    """Complete a browser PKCE sign-in using the pasted redirect URL or code."""
    code = extract_auth_code(redirect_or_code, expected_state=pkce.state)
    return await _async_exchange_code_for_greeting(
        session,
        address=address,
        auth_code=code,
        code_verifier=pkce.code_verifier,
    )
