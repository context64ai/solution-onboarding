"""Sample 01 · Authenticate: log in to DCH (Keycloak), look inside the token, call an API, refresh.

Every DCH service sits behind one gateway and accepts the same Keycloak access token:

    1. password grant   POST {base}/auth/realms/{realm}/protocol/openid-connect/token
                        grant_type=password, client_id, username, password  ->  access + refresh token
    2. call any API     Authorization: Bearer <access token>
    3. refresh grant    grant_type=refresh_token, client_id, refresh_token  ->  new tokens (no password)

The user needs the realm role `dch-execute` (or dch-modify / dch-admin) to execute functions, agents and the
Analysis Engine. Run:  python samples/01_authenticate/main.py
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root, so `import c64ai` works

from rich.syntax import Syntax  # noqa: E402

from c64ai import C64AIClient, tui  # noqa: E402

EXECUTE_ROLES = {"dch-execute", "dch-modify", "dch-admin"}  # dch-execute < dch-modify < dch-admin


def main() -> None:
    client = C64AIClient()
    s = client.settings
    tui.banner("01 · Authenticate", "Keycloak login, what the token says, an authenticated call, a token refresh", s)

    # 1. Password grant ----------------------------------------------------------------------------
    tui.section("1. Log in (OpenID Connect password grant)")
    tui.key_values("Request", {
        "POST": s.token_url,
        "grant_type": "password",
        "client_id": s.client_id,
        "client_secret": "(sent: confidential client)" if s.client_secret else None,
        "username": s.username,
        "password": "********",
    })
    tokens = client.login()
    expires = datetime.fromtimestamp(tokens.claims.get("exp", 0)) if tokens.claims.get("exp") else None
    tui.console.print(f"[green]✔ Logged in.[/] Access token: {len(tokens.access_token)} characters, "
                      f"refresh token: {'yes' if tokens.refresh_token else 'no'}"
                      + (f", valid until {expires:%H:%M:%S}" if expires else ""))

    # 2. Token contents ----------------------------------------------------------------------------
    tui.section("2. What the access token says (a JWT: header.payload.signature)")
    claims = tokens.claims
    roles = set((claims.get("realm_access") or {}).get("roles") or [])
    tui.key_values("Claims", {
        "user (preferred_username)": claims.get("preferred_username"),
        "issued by (iss)": claims.get("iss"),
        "client (azp)": claims.get("azp"),
        "realm roles": ", ".join(sorted(roles)),
        "scope": claims.get("scope"),
    })
    if roles & EXECUTE_ROLES:
        tui.console.print(f"[green]✔ Role {', '.join(sorted(roles & EXECUTE_ROLES))}:[/] this user may execute "
                          "functions, agents and the Analysis Engine.")
    else:
        tui.console.print("[yellow]⚠ No dch-execute role:[/] reading may work, executing will answer 403. "
                          "Ask your DCH admin to grant the realm role dch-execute.")

    # 3. An authenticated call ---------------------------------------------------------------------
    tui.section("3. Call a protected API with the token")
    url = client.url("m4ai", "v2/agents")
    tui.console.print(Syntax(f'curl -H "Authorization: Bearer {tokens.access_token[:24]}…" \\\n'
                             f'     "{url}?page=1&page_size=5"', "bash", theme="ansi_dark", word_wrap=True))
    page = client.get("m4ai", "v2/agents", params={"page": 1, "page_size": 5})
    items = (page or {}).get("items") or []
    tui.console.print(f"[green]✔ HTTP 200.[/] The token works: {len(items)} agent(s) on the first page"
                      + (f" (e.g. {items[0].get('slug')})" if items else "") + ".")

    # 4. Refresh -----------------------------------------------------------------------------------
    tui.section("4. Renew the access token (refresh grant, no password needed)")
    old = tokens.access_token
    tokens = client.refresh()
    tui.console.print(f"[green]✔ New access token[/] ({'different' if tokens.access_token != old else 'same'} "
                      "from the old one). Keycloak may rotate the refresh token too: always keep the latest one.")

    # How to use it in your code -------------------------------------------------------------------
    tui.section("In your own code")
    tui.console.print(Syntax(
        "from c64ai import C64AIClient\n\n"
        "client = C64AIClient()          # settings from .env; logs in on the first call\n"
        "agents = client.get(\"m4ai\", \"v2/agents\", params={\"page\": 1, \"page_size\": 20})\n"
        "# renews the token by itself (refresh grant, else a new login) and retries once on HTTP 401",
        "python", theme="ansi_dark"))


if __name__ == "__main__":
    tui.run(main)
