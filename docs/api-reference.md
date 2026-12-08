# API reference (compact)

Every call the samples make, in one page, for any language. `{base}` is your gateway, for example
`https://dch.example.com`. Every call except the login sends `Authorization: Bearer <access_token>`.
Verified against a live DCH 4 stack; the Python versions are in [`c64ai/`](../c64ai/).

| Prefix | Service |
|---|---|
| `{base}/auth/realms/{realm}/protocol/openid-connect/token` | Keycloak (login, refresh) |
| `{base}/linked-data-api/api/v2/…` | DCH function catalogue |
| `{base}/linked-data-api/api/graph/…` | DCH function execution |
| `{base}/m4ai/api/v2/…` | Agents v2 and Analysis Engine |

## Authentication

```
POST /auth/realms/{realm}/protocol/openid-connect/token        (form-encoded)
  grant_type=password&client_id=…&username=…&password=…[&client_secret=…]
  grant_type=refresh_token&client_id=…&refresh_token=…[&client_secret=…]
→ {access_token, refresh_token, expires_in, …}
```

Realm role `dch-execute` (or `dch-modify` / `dch-admin`) is needed for everything below. Keycloak may
rotate the refresh token, so always keep the newest one.

## Functions

| Call | Notes |
|---|---|
| `GET /linked-data-api/api/v2/functions?page=1&pageSize=50` | The catalogue (`{page, pageSize, totalItems, items}`): `id`, `slug`, `title`, `description`, `version: [{version, state}]` (state in lower case: `published`, `draft`). No query, no parameters. |
| `GET /linked-data-api/api/v2/functions/{id}` | One function. Its version entry has `query` (Cypher), `parameters` (list of names), `timeoutSeconds`. |
| `POST /linked-data-api/api/graph/functions/{slug}?version=0` | Execute by slug. Body `{"parameters": {"name": "value"}}`. Returns the records (a JSON array). |
| `POST /linked-data-api/api/v2/functions/{id}/execute?version=0` | Execute by id, same body and result. |

`version=0` means the latest **published** version. Parameter and property values are strings.

## Agents v2

| Call | Notes |
|---|---|
| `GET /m4ai/api/v2/agents?page=1&page_size=20` | `items: [{agent_id, slug, title, description, versions: [{version, state, revision}]}]` |
| `POST /m4ai/api/v2/agents/{slug}/executions` | Start a published version. Header `Idempotency-Key`. Body below. → `202 {execution_id, session_id, …}` |
| `POST /m4ai/api/v2/agents/{slug}/versions/{v}/draft-executions` | Start a draft. The same body with `draft_revision` instead of `agent_version`. |
| `GET /m4ai/api/v2/executions/{id}/events?after_sequence=N&limit=100` | `{events, next_after_sequence, has_more, status}`. `410` = the cursor expired. |
| `GET /m4ai/api/v2/executions/{id}/stream?after_sequence=N` | SSE, the same events. `observation.*` frames are stream control messages. |
| `GET /m4ai/api/v2/executions/{id}` | Snapshot: `status`, `session_id`, `transcript`, `messages`, `tools`, `artifacts`, `context_manifests`, `started_at`, `finished_at`, `safe_error_category`, `target` |
| `GET /m4ai/api/v2/executions/{id}/tool-calls?limit=500` | Every tool call with its status |
| `GET /m4ai/api/v2/executions/{id}/artifacts/{artifact_id}` | A stored tool result (JSON: `result.columns`, `rows`, `row_count`) |
| `POST /m4ai/api/v2/executions/{id}/input` | Answer a question (`WAITING_FOR_INPUT`). Header `Idempotency-Key`. Body `{"content": "…", "content_type": "text/plain"}` |
| `POST /m4ai/api/v2/executions/{id}/cancel` | Cancel |

Start body:

```json
{
  "schema_version": "2.0",
  "agent_version": 2,
  "session_id": null,
  "input": {"content": "Your question", "content_type": "text/plain"},
  "refresh_token": "<the caller's refresh token>"
}
```

Statuses: `ACCEPTED`, `QUEUED`, `RUNNING`, `WAITING_FOR_INPUT`, then one of `SUCCEEDED`, `FAILED`,
`TIMED_OUT` or `CANCELLED`. The answer is the last assistant message in `transcript`. The events are
described in [sample 07](../samples/07_feedback_events/README.md).

## Analysis Engine

| Call | Notes |
|---|---|
| `GET /m4ai/api/v2/analysis-engines` | Engines with `engine_revision` and `runtime_image_bound` (false = runs fail) |
| `GET /m4ai/api/v2/analysis-engine-profiles/page?lifecycle_state=active&page=1&page_size=100` | Profiles: `profile_id`, `title`, `version` / `latest_version`, model and limits |
| `POST /m4ai/api/v2/analysis-engine-files` | multipart, one part named `file` → `{file_id}`. One call per file. |
| `POST /m4ai/api/v2/analysis-engine-inputs` | `{profile_id, profile_version, instructions, file_ids, dataset_descriptions}` → `{input_set_id}`. `dataset_descriptions` maps file name → description. |
| `POST /m4ai/api/v2/analysis-engine-runs` | `{profile_id, profile_version, input_set_id, analysis_engine_session_id}` with header `Idempotency-Key` → `202 {run_id, analysis_engine_session_id, status}`. Session `null` = new session. |
| `GET /m4ai/api/v2/analysis-engine-runs/{run_id}/events?after_sequence=N&limit=500` | `{items, has_more, latest_sequence, status}` |
| `GET /m4ai/api/v2/analysis-engine-runs/{run_id}` | Snapshot: `status`, `answer`, `artifacts`, `usage`, `error_code`, `turn_index`, `previous_run_id`, `engine_revision`, `started_at`, `finished_at` |
| `GET /m4ai/api/v2/analysis-engine-runs/{run_id}/artifacts/{artifact_id}/content` | The bytes of an output file |
| `POST /m4ai/api/v2/analysis-engine-runs/{run_id}/cancel` | Cancel |
| `GET` / `DELETE /m4ai/api/v2/analysis-engines/sessions/{session_id}` | Read or delete a session (workspace + conversation) |

A follow-up in the same session seals a **new** input set that lists **all** of the session's files
again, then starts with the session id. Inputs appear in the sandbox under `/inputs/run-<run_id>/`.
Ask for the deliverables in `/workspace/outputs/`.

## Errors

Errors come as JSON with a `code` (sometimes nested under `error`). The ones to handle:

| Code / status | Meaning | Do |
|---|---|---|
| `401` | Token missing, expired or rejected | Refresh, else log in again; retry once |
| `403` | Logged in, role missing | Give the user `dch-execute` |
| `404` | Wrong slug or id, or not on this stack | List first, never guess |
| `410` (events) | Event cursor expired | Read the snapshot |
| `REFRESH_TOKEN_INVALID_V2` | The refresh token was already used | Log in again, retry with a new idempotency key |
| `IDEMPOTENCY_CONFLICT_V2` | Same key, different body | Use a new key for every new request |
| `SESSION_BUSY_V2` | A run of the session is still active | Wait, or cancel it |
| `SESSION_NOT_RESUMABLE_V2`, `SESSION_NOT_FOUND_V2`, `SESSION_PIN_MISMATCH_V2`, `SESSION_DELETING_V2` | The session can't continue | Start a new session with the same files |
| `PROFILE_NOT_FOUND_V2` | Profile deleted, or on another stack | List the profiles again |
| `ENGINE_REVISION_UNAVAILABLE_V2` | The profile version points to a retired engine | Use the profile's latest version, or save the profile again in the UI |
| `IMAGE_UNBOUND_V2` | No runtime image for the engine | Ask the DCH admin |
