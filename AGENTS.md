# AGENTS.md: building on the C64AI stack

Instructions for coding agents (Claude Code, Codex, Cursor, Copilot, …) that build solutions on the
C64AI stack with this repository, or change the repository itself. People start with
[README.md](README.md).

## The stack

One gateway host and one Keycloak token for everything:

| Building block | Use it for | Path prefix | Python |
|---|---|---|---|
| **Function** | Exact data: a published, versioned, parameterised Cypher query on the knowledge graph | `/linked-data-api/api/…` | `c64ai/functions.py` |
| **Agent v2** | Open questions in natural language; the agent plans and calls tools (graph, functions, sub-agents) | `/m4ai/api/v2/agents`, `/executions` | `c64ai/agents.py` |
| **Analysis Engine** | Calculations, charts and reports on files; a sandboxed Python analyst with no network and no DCH access | `/m4ai/api/v2/analysis-engine-*` | `c64ai/engine.py` |

Read in this order: this file → [docs/api-reference.md](docs/api-reference.md) (every call) → the
sample closest to the task (`samples/NN_*/main.py` + README) → the `c64ai` module it uses.

## Before you write code

1. **Find out what the stack offers.** Run `python tools/discover.py` (live; needs `.env`) or
   `C64AI_MOCK=1 python tools/discover.py` (mock). Use only the agent slugs, function slugs,
   parameter names, graph labels and profiles it lists. **Never invent them.** Labels are often
   prefixed (`myproject_Requirement`).
2. **Credentials** come from `.env` (template: `.env.example`) or the environment. If `.env` is missing,
   ask the human to create it. Never ask for credentials in the chat, never write them anywhere else,
   never print or log tokens.
3. **Reuse `c64ai`** in Python (copy the package if needed). In another language, port it and follow
   docs/api-reference.md. Don't re-derive the protocol from scratch.

## Recipes

```python
import json
from pathlib import Path

from c64ai import C64AIClient, agents, engine, functions
from c64ai.feedback import AgentFeed, EngineFeed

client = C64AIClient()                                   # settings from .env; logs in and refreshes itself

# Function: exact records (all values are strings)
rows = functions.execute_function(client, "uncovered-requirements", {"priority": "MUST"})

# Agent v2: ask, answer its questions, follow up in the same session
agent = next(a for a in agents.list_agents(client) if a.slug == "test-coverage-assistant")
result = agents.run_agent(client, agent, "Which requirements have no test case?")
while result.waiting_for_input:                         # the agent asked something back
    before = agents.get_execution(client, result.execution_id)
    agents.send_input(client, result.execution_id, "Only MUST requirements")
    result = agents.finish(client, result.execution_id, result.session_id,
                           after_sequence=int(before.get("last_sequence") or 0),
                           exclude_message_ids=agents.message_ids(before))
followup = agents.run_agent(client, agent, "And which of them fail?", session_id=result.session_id)

# Analysis Engine: files in, answer + files out, follow-ups in the same session
profile = engine.list_profiles(client)[0]
session = engine.EngineSession(client, profile)
session.add_file("coverage.json", json.dumps(rows).encode(), "JSON array of ... Columns: ...")
run = session.ask("Chart the uncovered requirements per category.")
paths = session.save_outputs(run, Path("output/my-run"))

# Progress for a UI: one readable line per meaningful event
feed = AgentFeed()                                       # or EngineFeed()
line = feed.describe(event)                              # None = nothing worth showing
```

`agents.run_agent`, `agents.finish` and `EngineSession.ask` accept `on_event=callback` for live
progress. `agents.run_agent(..., use_stream=True)` uses SSE.

## API rules (non-negotiable)

**Auth**
- Send `Authorization: Bearer <access_token>` on every call. Refresh before expiry, keep the newest
  refresh token (Keycloak rotates it), and on a `401` refresh or log in once and retry.
- An agent start needs the caller's `refresh_token` in its body. `REFRESH_TOKEN_INVALID_V2`: log in
  again and retry with a new `Idempotency-Key`.
- Tokens stay server-side: never in a browser, a URL, a log or a committed file.

**Starting work**
- Every start (agent execution, `/input`, engine run) sends a **new** `Idempotency-Key` (UUID). Reuse
  a key only to retry the *identical* request after a network error.
- Agents: start the newest **published** version (`agent_version`). Drafts start through
  `versions/{v}/draft-executions` with `draft_revision`. `Agent.runnable()` picks for you.
- Functions: `version=0` runs the latest published version. Parameters and returned values are
  **strings**.

**Following**
- Follow the **event log by sequence** (`after_sequence`), not the status alone and not with blind
  sleeps. A turn ends with `SUCCEEDED`, `FAILED`, `TIMED_OUT`, `CANCELLED` or `WAITING_FOR_INPUT`.
  After `/input`, continue from the last sequence you saw. A `410` means the cursor expired: read the
  snapshot.
- Read results from the **snapshot** once the turn has ended. The answer is the last assistant message
  in `transcript`.
- SSE (`/stream`) may be buffered by proxies, so combine it with log reads (`agents.follow` does).
  `observation.*` frames are stream control messages, not events.

**Analysis Engine**
- Upload one file per call and **describe every file** in `dataset_descriptions` (what it holds, its
  key, how it links to the other files). File names use `[A-Za-z0-9._-]`. `README.md`,
  `instructions.md`, `request.json` and `manifest.json` are reserved (`engine.safe_name`).
- A follow-up seals a **new** input set that lists **all** of the session's files, and passes the
  session id. After `SESSION_NOT_RESUMABLE_V2`, `SESSION_NOT_FOUND_V2`, `SESSION_PIN_MISMATCH_V2` or
  `SESSION_DELETING_V2`, start a new session with the same files (`EngineSession` does this).
- Ask for the deliverables in `/workspace/outputs/` (`engine.OUTPUTS_HINT` is appended for you) and
  download the snapshot's `artifacts`. Strip the `<deliver-assets>` block from answers
  (`engine.clean_answer`).
- Use the profile's latest version. A fresh sandbox takes 30–120 s to start, so set timeouts at least
  as long as the profile's deadline.
- The engine can't reach DCH or the internet. Give it the data as files (pattern: sample 05).

**Graph**
- Labels and relationship types come from the import. They may be prefixed, so check with
  `tools/discover.py` or the graph explorer. All property values are strings, so use `toInteger()` and
  `toFloat()` in Cypher.

## Testing

- **Mock:** `C64AI_MOCK=1` serves every endpoint used here, including SSE, sessions, drafts and errors.
  `C64AI_MOCK_SPEED=0.05` makes it 20× faster. A one-word agent prompt makes the agent ask back
  (`WAITING_FOR_INPUT`). `[mock:fail]` in engine instructions makes a run fail.
- **Drive the TUIs without a keyboard** by piping the answers, one per prompt:
  `printf '1\n\n\n' | C64AI_MOCK=1 C64AI_MOCK_SPEED=0.05 python samples/04_analysis_engine/main.py`
- **Live:** verify once on the real stack before you call the work done. Agent turns take seconds.
  Engine runs take 1–2 minutes and cost tokens: don't loop them.
- `samples/07_feedback_events` saves `events.jsonl`, `snapshot.json` and the tool results: good
  fixtures for tests and for debugging wrong answers.

## Conventions in this repository

- Python ≥ 3.9 (`from __future__ import annotations`). Dependencies: only `requests`, `rich` and
  `python-dotenv`.
- One folder per sample: `main.py` plus `README.md`. The first docstring line `Sample NN · Title: summary`
  is what `run.py` lists. The UI lives in `c64ai/tui.py` and `c64ai/choose.py`; the protocol modules
  contain no UI.
- Users pick agents, functions and profiles from lists (`c64ai/choose.py`). Don't make them type slugs.
- When you change the protocol code, keep `c64ai/mock.py` in step with the live shapes in
  docs/api-reference.md, and rerun every sample in mock mode.
- Outputs go under `output/` (git-ignored). Never commit `.env` or `output/`.
- This repository is public: no customer names, hostnames, credentials or real data. The sample data
  is fictional.
