# 01 · Authenticate

Log in to the stack, see what your token says, make one authenticated call and renew the token.

```bash
python samples/01_authenticate/main.py
```

## What happens

| Step | Call | Notes |
|---|---|---|
| Log in | `POST {base}/auth/realms/{realm}/protocol/openid-connect/token` with `grant_type=password` | Form-encoded. Add `client_secret` for a confidential client. |
| Read the token | none (the access token is a JWT, decoded locally) | Shows the user, issuer, client, realm roles and scope. |
| Call an API | `GET {base}/m4ai/api/v2/agents` with `Authorization: Bearer <access_token>` | The same header works for every service behind the gateway. |
| Renew | the same token URL with `grant_type=refresh_token` | Keycloak may rotate the refresh token. Always keep the newest one. |

## Roles

The user needs a **realm role**:

| Role | Can |
|---|---|
| `dch-execute` | Execute functions, agents and the Analysis Engine (everything in these samples) |
| `dch-modify` | Also create and change them |
| `dch-admin` | Everything |

A `403` means the login worked but the role is missing.

## In your own code

```python
from c64ai import C64AIClient

client = C64AIClient()                                    # reads .env, logs in on the first call
agents = client.get("m4ai", "v2/agents", params={"page": 1, "page_size": 20})
```

The client renews the token before it expires: first with the refresh grant, then with a new login if
needed. After a `401` it retries once. See `c64ai/client.py` (about 150 lines, no magic).

## Tips

- Agents v2 need the **refresh token** at start (`refresh_token` in the body) so they can call DCH
  on your behalf. `c64ai.agents.start_execution` sends it for you.
- A service account works the same way: use a dedicated Keycloak user with `dch-execute`.
- Behind a company proxy with its own CA: `C64AI_VERIFY_SSL=/path/to/ca-bundle.pem`.
