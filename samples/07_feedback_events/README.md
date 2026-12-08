# 07 · Feedback & events

Everything agents and the Analysis Engine tell you while and after they work: every event with its
sequence number, the model calls with token usage, the tool calls and their results, timing, files and
sessions. The sample prints it live, then builds a report and saves the raw material (`events.jsonl`,
`snapshot.json`, `report.json`, …) for your own UI, logs or tests.

```bash
python samples/07_feedback_events/main.py
```

Every other sample uses the same information condensed into one line per step
(`c64ai/feedback.py`: `AgentFeed`, `EngineFeed`).

## Agent v2

Events: `GET /m4ai/api/v2/executions/{id}/events?after_sequence=N` → `{events, next_after_sequence, has_more, status}`

| Event type | What it tells you |
|---|---|
| `execution.accepted / queued / started / waiting_for_input / input_provided / succeeded / failed / timed_out / cancelled` | The status. These events drive the state machine. |
| `agent.ready / started / succeeded` | The agent runtime (secondary) |
| `message.created` | The prompt or your answer was received |
| `context.assembled` | **One model call.** `payload.context_manifest` carries `model_call_index`, `input_tokens` of `input_allowance`, its `sources`, and after the call `model_activity`: `usage` (prompt/completion tokens), `finish_reason`, `tool_call_count`, `elapsed_ms` |
| `assistant.progress.updated` | A short status text ("Calling model") |
| `tool.call.started / completed / failed` | A tool (graph query, function, sub-agent, …). `completed` carries `payload.artifact_id` for its stored result. |
| `artifact.created` | A stored tool result (id in `entity_id`). Download: `GET .../executions/{id}/artifacts/{artifact_id}`, JSON with `result.columns / rows / row_count`. |
| `subagent.*`, `skill.*`, `plan.*`, `analysis.*` | Delegation, skills, planning, Analysis Engine calls made by the agent |
| `assistant.output.delta / completed` | The answer as it is written / complete |

Also: `GET .../executions/{id}` (snapshot: `transcript`, `tools`, `artifacts`, `context_manifests`,
`started_at`, `finished_at`, `safe_error_category`), `GET .../executions/{id}/tool-calls`.

**Poll or stream?** `GET .../executions/{id}/stream` is an SSE stream of the same events. A
proxy may buffer it, so the client also reads the log whenever the stream is quiet. `observation.*`
frames are stream control messages, not events. Polling every 2 s is simple and reliable. Use the
stream when you show live text.

## Analysis Engine

Events: `GET /m4ai/api/v2/analysis-engine-runs/{run_id}/events?after_sequence=N` → `{items, has_more, latest_sequence, status}`. The kind is in `payload.kind`:

| Kind | What it tells you |
|---|---|
| `accepted`, `queued`, `started`, `succeeded`, `failed`, `cancelled`, `timed_out` | The status |
| `session` | The session started or resumed (`session_state`) |
| `progress` | Phases: starting the sandbox, working, publishing |
| `tool` | A tool call: `tool_name` (bash, read, write, …) and `tool_state`. The same call repeats: `input_json` (the command or file) arrives in a later `started` event, and `output_json`/`error_json` with `completed`. Group by `item_id`. |
| `message` | The answer as it is written: `operation` `append` adds text, `replace` sets the final text |
| `usage` | `input_tokens`, `output_tokens`, `reasoning_tokens`, `model_requests` (repeats, keep the last) |
| `artifact` | An output file: `path`, `media_type`, `byte_length`, `artifact_id` |

Also: `GET .../analysis-engine-runs/{run_id}` (snapshot: `answer`, `artifacts`, `usage`, `error_code`,
`turn_index`, `previous_run_id`, `engine_revision`, `started_at`, `finished_at`) and
`GET/DELETE .../analysis-engines/sessions/{id}`.

## What to build with it

- **Progress UI**: one line per meaningful event (see `AgentFeed.describe` / `EngineFeed.describe`).
- **Audit and traceability**: store `events.jsonl` + the downloaded tool results. They show which data an
  answer was based on.
- **Cost and latency**: tokens per model call, queue vs run time, per agent version.
- **Regression tests**: run fixed questions and compare tools used, row counts and answer facts across
  agent versions.
