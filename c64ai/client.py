"""The authenticated HTTP client every sample uses.

    client = C64AIClient()                       # settings from .env / environment
    agents = client.get("m4ai", "v2/agents", params={"page": 1, "page_size": 20})

What it does for you:
- Logs in with the Keycloak password grant on the first call and keeps the access AND refresh token
  (M4AI v2 agents need the refresh token to stay authenticated on long runs).
- Renews the access token 30 s before it expires: refresh grant first, a new login if that fails.
- Retries a call once with a fresh login when the gateway answers 401.
- Raises `ApiError` with the HTTP status and the M4AI error code (e.g. `SESSION_BUSY_V2`).

Every DCH service lives on the same gateway host under its own path prefix (see SERVICES).
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any, Iterator, Optional

import requests

from c64ai.config import Settings, load_settings

# Path prefixes on the DCH gateway
SERVICES = {
    "gbs": "/gbs/api/v2",  # ontology, workflows
    "linked-data": "/linked-data-api/api/v2",  # views and functions: catalogue (+ v2 execute)
    "graph": "/linked-data-api/api/graph",  # function execution
    "m4ai": "/m4ai/api",  # agents v2 + Analysis Engine (paths start with v2/...)
}


class ApiError(Exception):
    """An API call failed. `status` is None for network errors; `code` is the M4AI error code if any."""

    def __init__(self, message: str, status: int | None = None, code: str | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code
        self.body = body

    @property
    def hint(self) -> str | None:
        """A plain-language fix for the most common errors."""
        return ERROR_HINTS.get(self.code or "") or ERROR_HINTS.get(str(self.status or ""))


ERROR_HINTS = {
    "401": "The login was refused. Check C64AI_USERNAME / C64AI_PASSWORD / C64AI_CLIENT_ID / C64AI_REALM.",
    "403": "The user is logged in but lacks a role. Executing needs the Keycloak realm role `dch-execute`.",
    "404": "Not found. Check the name/slug, and that it exists (and is published) on this DCH stack.",
    "REFRESH_TOKEN_INVALID_V2": "The refresh token was already used. The client logs in again and retries.",
    "IMAGE_UNBOUND_V2": "The Analysis Engine has no runtime image on this stack. Ask your DCH admin to bind it.",
    "ENGINE_REVISION_UNAVAILABLE_V2": "The profile points to an engine revision that is gone (after an upgrade). "
    "Open the profile in the DCH UI and save it again.",
    "PROFILE_NOT_FOUND_V2": "The Analysis Engine profile does not exist (deleted, or another stack).",
    "SESSION_BUSY_V2": "Another run of this session is still active. Wait for it or cancel it.",
    "SESSION_NOT_RESUMABLE_V2": "The session can not continue (expired). Start a new session.",
    "SESSION_NOT_FOUND_V2": "The session does not exist any more. Start a new session.",
    "SESSION_PIN_MISMATCH_V2": "The session belongs to another profile version. Start a new session.",
    "IDEMPOTENCY_CONFLICT_V2": "The same Idempotency-Key was sent with a different body. Use a new key per start.",
}


@dataclass
class TokenSet:
    access_token: str
    refresh_token: Optional[str]
    expires_at: float  # epoch seconds, already 30 s early
    claims: dict


def decode_jwt(token: str) -> dict:
    """The claims of a JWT, WITHOUT verifying the signature (fine for display; the server verifies)."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        return {}


def error_details(text: str) -> tuple[str | None, str | None]:
    """(code, message) of an error body. DCH services use {error:{code,message}}, {detail:{...}}, {title}."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None, (text or "")[:300] or None
    if not isinstance(data, dict):
        return None, None
    for key in ("error", "detail"):
        inner = data.get(key)
        if isinstance(inner, dict):
            return inner.get("code"), inner.get("message")
        if isinstance(inner, str):
            return data.get("code"), inner
    return data.get("code"), data.get("message") or data.get("title")


class C64AIClient:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or load_settings()
        self.http = requests.Session()
        self.http.verify = self.settings.verify_ssl
        if self.settings.mock:
            from c64ai.mock import MockAdapter  # offline demo stack

            self.http.mount(self.settings.root, MockAdapter())
        self.tokens: TokenSet | None = None

    # ------------------------------------------------------------------------------------------
    # Authentication (Keycloak, OpenID Connect token endpoint)
    # ------------------------------------------------------------------------------------------

    def _token_request(self, form: dict) -> TokenSet:
        if self.settings.client_secret:  # confidential clients authenticate themselves too
            form["client_secret"] = self.settings.client_secret
        try:
            response = self.http.post(self.settings.token_url, data=form, timeout=30)
        except requests.RequestException as exc:
            raise ApiError(f"Keycloak not reachable at {self.settings.token_url}: {exc}") from exc
        if not response.ok:
            code, message = error_details(response.text)
            raise ApiError(
                f"Keycloak {form['grant_type']} grant failed ({response.status_code}): {message or code}",
                response.status_code,
                code,
                response.text,
            )
        data = response.json()
        return TokenSet(
            access_token=data["access_token"],
            refresh_token=data.get("refresh_token"),
            expires_at=time.time() + float(data.get("expires_in", 300)) - 30,
            claims=decode_jwt(data["access_token"]),
        )

    def login(self) -> TokenSet:
        """Password grant: user name + password -> access token + refresh token."""
        s = self.settings
        self.tokens = self._token_request(
            {
                "grant_type": "password",
                "client_id": s.client_id,
                "username": s.username,
                "password": s.password,
                "scope": "openid",
            }
        )
        return self.tokens

    def refresh(self) -> TokenSet:
        """Refresh grant: a new access token without sending the password again."""
        if not self.tokens or not self.tokens.refresh_token:
            return self.login()
        self.tokens = self._token_request(
            {
                "grant_type": "refresh_token",
                "client_id": self.settings.client_id,
                "refresh_token": self.tokens.refresh_token,
            }
        )
        return self.tokens

    def access_token(self) -> str:
        """A valid access token: cached, refreshed or freshly logged in."""
        if self.tokens and self.tokens.expires_at > time.time():
            return self.tokens.access_token
        if self.tokens and self.tokens.refresh_token:
            try:
                return self.refresh().access_token
            except ApiError:
                pass  # refresh token expired or already used: log in again
        return self.login().access_token

    @property
    def refresh_token(self) -> str | None:
        self.access_token()
        return self.tokens.refresh_token if self.tokens else None

    # ------------------------------------------------------------------------------------------
    # Requests
    # ------------------------------------------------------------------------------------------

    def url(self, service: str, path: str) -> str:
        return f"{self.settings.root}{SERVICES[service]}/{path.lstrip('/')}"

    def request(
        self,
        method: str,
        service: str,
        path: str,
        *,
        params: dict | None = None,
        json_body: Any = None,
        files: dict | None = None,
        headers: dict | None = None,
        timeout: float = 120,
        stream: bool = False,
    ) -> requests.Response:
        """One authenticated call. Returns the response; raises ApiError on a non-2xx answer."""
        url = self.url(service, path)
        response = None
        for attempt in (1, 2):
            all_headers = {"Authorization": f"Bearer {self.access_token()}", "Accept": "application/json"}
            all_headers.update(headers or {})
            try:
                response = self.http.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    files=files,
                    headers=all_headers,
                    timeout=timeout,
                    stream=stream,
                )
            except requests.RequestException as exc:
                raise ApiError(f"{method} {url} failed: {exc}") from exc
            if response.status_code == 401 and attempt == 1:
                self.tokens = None  # token revoked or expired early: log in again, send once more
                continue
            break
        assert response is not None
        if not response.ok:
            code, message = error_details(response.text)
            raise ApiError(
                f"{method} {path} -> HTTP {response.status_code}"
                + (f" {code}" if code else "")
                + (f": {message}" if message else ""),
                response.status_code,
                code,
                response.text[:2000],
            )
        return response

    def get(self, service: str, path: str, **kwargs: Any) -> Any:
        response = self.request("GET", service, path, **kwargs)
        return response.json() if response.content else None

    def post(self, service: str, path: str, **kwargs: Any) -> Any:
        response = self.request("POST", service, path, **kwargs)
        return response.json() if response.content else None

    def pages(
        self, service: str, path: str, *, page_key: str = "page", size_key: str = "page_size",
        size: int = 50, params: dict | None = None, max_pages: int = 50,
    ) -> Iterator[dict]:
        """Yields the items of a paged listing ({items: [...]}, {data: [...]} or a bare list)."""
        for page in range(1, max_pages + 1):
            data = self.get(service, path, params={**(params or {}), page_key: page, size_key: size})
            if isinstance(data, list):
                yield from data
                return
            items = (data or {}).get("items") or (data or {}).get("data") or []
            yield from items
            if len(items) < size:
                return
