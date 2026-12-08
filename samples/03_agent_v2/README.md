# 03 · Agent v2

Pick an agent from the stack, ask a question, follow it live, answer its questions if it asks any, and
continue the conversation in the same session.

```bash
python samples/03_agent_v2/main.py
```

An **agent** (M4AI v2) is configured in the DCH UI. It plans, calls tools (graph queries, functions,
sub-agents, the Analysis Engine) and writes an answer. Use agents for open questions in natural language.

## What happens

| Step | Call |
|---|---|
| Pick an agent | `GET {base}/m4ai/api/v2/agents?page=1&page_size=50` |
| Start | `POST {base}/m4ai/api/v2/agents/{slug}/executions` with an `Idempotency-Key` header. Answers `202` with `execution_id` and `session_id`. |
| Follow | `GET .../v2/executions/{id}/events?after_sequence=N` until the status ends the turn |
| Result | `GET .../v2/executions/{id}`: the snapshot with transcript, tools, artifacts and timing |
| Answer a question | `POST .../v2/executions/{id}/input`, then keep following the same execution |
| Follow-up | start again with the same `session_id` |

The start body:

```json
{
  "schema_version": "2.0",
  "agent_version": 2,
  "session_id": null,
  "input": {"content": "Which requirements have no test case?", "content_type": "text/plain"},
  "refresh_token": "<your refresh token>"
}
```

- `agent_version`: the sample runs the newest **published** version. An agent that only has a draft
  runs through `POST .../agents/{slug}/versions/{v}/draft-executions` with `draft_revision`. The sample
  picks the right call for you.
- `refresh_token`: the agent calls DCH on your behalf, so it needs it. The error code
  `REFRESH_TOKEN_INVALID_V2` means the token was already used: log in again and retry (the client does
  this).

## Statuses

| Status | Meaning |
|---|---|
| `ACCEPTED`, `QUEUED`, `RUNNING` | still working |
| `WAITING_FOR_INPUT` | the agent asks you something: send `/input`, then keep following |
| `SUCCEEDED` | done |
| `FAILED`, `CANCELLED`, `TIMED_OUT` | done, see `safe_error_category` in the snapshot |

## In your own code

```python
from c64ai import C64AIClient, agents

client = C64AIClient()
agent = next(a for a in agents.list_agents(client) if a.slug == "my-agent")
result = agents.run_agent(client, agent, "Which requirements have no test case?")
print(result.answer)
followup = agents.run_agent(client, agent, "Only the MUST ones?", session_id=result.session_id)
```

## Tips

- Follow the **event log**, not the status alone: events are numbered (`sequence`) without gaps.
  Remember the last one you saw (`after_sequence`) and you can resume after any interruption. A `410`
  means the cursor has expired: read the snapshot instead.
- Use a **new** `Idempotency-Key` per start. Reuse it only to retry the *same* request after a network
  error.
- [07](../07_feedback_events/) shows every event, model call and tool result in detail.
