"""Connection settings, read from the environment (and from a `.env` file in the repository root).

    C64AI_BASE_URL        https://your-dch.example.com   the DCH gateway (one host for every service)
    C64AI_REALM           your-realm                     Keycloak realm
    C64AI_CLIENT_ID       your-client                    Keycloak client used for the login
    C64AI_CLIENT_SECRET   (optional)                     only for confidential clients
    C64AI_USERNAME        ...                            a DCH user with the realm role `dch-execute`
    C64AI_PASSWORD        ...
    C64AI_KEYCLOAK_URL    (optional)                     default: {C64AI_BASE_URL}/auth
    C64AI_VERIFY_SSL      true | false | /path/ca.pem    TLS verification (default true)
    C64AI_FUNCTIONS_PATH  graph | v2                     which execute endpoint functions use (default graph)
    C64AI_MOCK            1                              offline demo mode: no DCH needed, canned answers
    C64AI_OUTPUT_DIR      output                         where the samples write files
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Union

REPO_ROOT = Path(__file__).resolve().parent.parent
MOCK_BASE_URL = "http://mock.c64ai.local"

try:  # python-dotenv is optional: plain environment variables work too
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
except ImportError:  # pragma: no cover
    pass


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _verify(value: str | None) -> Union[bool, str]:
    text = (value or "true").strip()
    if text.lower() in ("0", "false", "no", "off"):
        return False
    if text.lower() in ("1", "true", "yes", "on", ""):
        return True
    return text  # a CA bundle path


@dataclass(frozen=True)
class Settings:
    base_url: str
    realm: str
    client_id: str
    username: str
    password: str = field(repr=False)
    client_secret: str = field(default="", repr=False)
    keycloak_url: str = ""
    verify_ssl: Union[bool, str] = True
    functions_path: str = "graph"
    mock: bool = False
    output_dir: Path = REPO_ROOT / "output"

    # API roots on the gateway
    @property
    def root(self) -> str:
        return (MOCK_BASE_URL if self.mock else self.base_url).rstrip("/")

    @property
    def token_url(self) -> str:
        keycloak = (self.keycloak_url or f"{self.root}/auth").rstrip("/")
        if self.mock:
            keycloak = f"{MOCK_BASE_URL}/auth"
        return f"{keycloak}/realms/{self.realm}/protocol/openid-connect/token"

    @property
    def missing(self) -> list[str]:
        """Names of the settings that still need a value (empty in mock mode)."""
        if self.mock:
            return []
        needed = {
            "C64AI_BASE_URL": self.base_url,
            "C64AI_REALM": self.realm,
            "C64AI_CLIENT_ID": self.client_id,
            "C64AI_USERNAME": self.username,
            "C64AI_PASSWORD": self.password,
        }
        return [name for name, value in needed.items() if not value]


def load_settings() -> Settings:
    env = os.environ.get
    mock = _flag(env("C64AI_MOCK"))
    output = Path(env("C64AI_OUTPUT_DIR") or "output")
    return Settings(
        base_url=env("C64AI_BASE_URL", ""),
        realm=env("C64AI_REALM", "") or ("mock" if mock else ""),
        client_id=env("C64AI_CLIENT_ID", "") or ("mock" if mock else ""),
        username=env("C64AI_USERNAME", "") or ("demo-user" if mock else ""),
        password=env("C64AI_PASSWORD", "") or ("demo" if mock else ""),
        client_secret=env("C64AI_CLIENT_SECRET", ""),
        keycloak_url=env("C64AI_KEYCLOAK_URL", ""),
        verify_ssl=_verify(env("C64AI_VERIFY_SSL")),
        functions_path=(env("C64AI_FUNCTIONS_PATH") or "graph").strip().lower(),
        mock=mock,
        output_dir=output if output.is_absolute() else REPO_ROOT / output,
    )
