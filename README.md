# C64AI stack · samples and onboarding

Small, runnable Python samples that show how to build on the C64AI stack:
**DCH** (Data Context Hub: your data as a knowledge graph, with published functions) and **M4AI v2**
(agents and the Analysis Engine). Each sample is one folder with a short `main.py`, a simple terminal UI
and a README.

- **Pick, don't type.** The samples list the agents, functions and Analysis Engine profiles your stack
  offers. You choose by number, so you never type a slug.
- **Try it offline first.** `C64AI_MOCK=1` runs every sample against a built-in mock of the stack. No
  account is needed.
- **Built for coding agents.** [`AGENTS.md`](AGENTS.md), a compact [API reference](docs/api-reference.md),
  a reusable client ([`c64ai/`](c64ai/)) and a [stack inventory tool](tools/discover.py) let Claude
  Code, Codex & co. build on DCH without guessing. [More below](#build-with-a-coding-agent-claude-code-codex-).

```bash
pip install -r requirements.txt
C64AI_MOCK=1 python run.py        # offline: pick a sample and watch it run
```

---

## The stack in one minute

```
                 one host, one Keycloak token
 your code ──▶ ┌──────────────────────────────────────────────────────────────────────────────┐
               │ /auth/…              Keycloak         log in, refresh the token            │
               │ /linked-data-api/…   Functions        exact, versioned queries on the graph │──▶ knowledge graph
               │ /m4ai/api/v2/…       Agents v2        questions in natural language; the    │──▶ graph, functions,
               │                                       agent plans and calls tools           │    sub-agents
               │                      Analysis Engine  a sandboxed Python analyst working    │──▶ files out:
               │                                       on the files you give it              │    CSV, charts, HTML
               └──────────────────────────────────────────────────────────────────────────────┘
```

Which one to use:

| You need | Use | Why | Sample |
|---|---|---|---|
| Exact data: a KPI, a table, a lookup | **Function** | Same parameters, same records. Fast, cheap, testable. | [02](samples/02_functions/) |
| Answers to open questions about your data | **Agent v2** | Plans, picks its tools, asks back when unclear, keeps the conversation | [03](samples/03_agent_v2/) |
| Calculations, charts, reports from files | **Analysis Engine** | Runs real Python (pandas, matplotlib) in a sandbox and returns files | [04](samples/04_analysis_engine/) |
| Exact data *and* a flexible analysis of it | **Function → file → Engine** | The function fixes the data; the engine computes and explains | [05](samples/05_function_to_engine/) |
| The same report layout every time | **Engine + template** | A template and house rules at session start, a finished HTML report back | [06](samples/06_html_report/) |

## Quickstart

You need Python 3.9 or newer. For the live stack you also need a DCH 4 user with the realm role
`dch-execute`.

```bash
git clone <this repository> && cd solution-onboarding
python3 -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 1 · offline, against the built-in mock
C64AI_MOCK=1 python run.py                                 # Windows: set C64AI_MOCK=1 && python run.py

# 2 · against your stack
cp .env.example .env                                       # fill in URL, realm, client, user, password
python run.py
```

`run.py` lists the samples. You can also run any sample directly, for example
`python samples/03_agent_v2/main.py`. Results are saved under `output/` (git-ignored).

To run the samples on your stack's own data, upload the [sample data](sample-data/) (three CSV files)
to DCH and connect them, as described in the sample-data README.

## The samples

| | Sample | What you see |
|---|---|---|
| 01 | [Authenticate](samples/01_authenticate/) | The Keycloak login, what the token says (user, roles), an authenticated call, a token refresh |
| 02 | [Functions](samples/02_functions/) | Pick a function, see its Cypher, fill in its parameters, execute it, save JSON + CSV |
| 03 | [Agent v2](samples/03_agent_v2/) | Pick an agent, ask, follow it live (model calls, tools, results), answer its questions, continue the conversation |
| 04 | [Analysis Engine](samples/04_analysis_engine/) | Upload → seal → start → follow → answer + files, step by step; follow-ups in the same session |
| 05 | [Function → Engine](samples/05_function_to_engine/) | A function's records stored as a file, described and analysed by the engine |
| 06 | [HTML report from a template](samples/06_html_report/) | A template and a session prompt sent with every new session; a finished HTML report opens in your browser; follow-ups change it |
| 07 | [Feedback & events](samples/07_feedback_events/) | Every event with its sequence, model calls and tokens, tool calls and their stored results, timing, files, usage, sessions, saved as raw JSON |

Plus [`tools/discover.py`](tools/discover.py): a Markdown or JSON inventory of your stack (agents,
functions with their parameters and Cypher, profiles).

## Sample data

[`sample-data/`](sample-data/) holds three linked CSV files for a fictional EV wallbox:
**24 requirements, 27 test cases, 64 test steps**. Some requirements have no test case, and some tests
fail or never ran, so every sample has something to find. Its [README](sample-data/README.md) explains
how to load and connect the files in DCH, gives four ready-made functions (Cypher), and has the answer
key.

## Feedback: know what is happening

Agents and the Analysis Engine report every step as **numbered events**: no gaps, read in order,
resumable from any sequence number. The samples turn them into one line per step:

```
   4.5s ◆ Model call 1 done  25,053 in / 131 out tokens, 1.2 s, tool_calls
   4.5s ⚙ Query tables & summaries  Query selected properties and grouped statistics
   4.5s 📄 Tool result stored  artifact b2bf1d86…
  20.1s ⌂ Session started  5a4b938e-…                     (Analysis Engine)
  59.8s ⚙ Running a command  cd /workspace/outputs; python3 build_report.py
  86.9s 📄 File  outputs/report.html (13,849 bytes)
```

You get model calls (context size, tokens in and out, duration, finish reason), tool calls and the data
they returned, sub-agents, questions back to you, the answer as it is written, output files, token
usage, timing and error codes. [Sample 07](samples/07_feedback_events/) shows all of it, explains every
event type and saves the raw events for your own UI, audit trail or tests.

## Build with a coding agent (Claude Code, Codex, …)

This repository is written for coding agents as much as for people. Point your agent at it and let it
build your solution on DCH.

| What | Why it helps the agent |
|---|---|
| [`AGENTS.md`](AGENTS.md) | The API rules, recipes, the test workflow and the conventions. Codex, Cursor, Copilot and most other agents read it automatically. [`CLAUDE.md`](CLAUDE.md) points Claude Code to it. |
| [`c64ai/`](c64ai/) | A small client, tested against a live stack. The agent reuses it instead of re-deriving the protocol. |
| [`docs/api-reference.md`](docs/api-reference.md) | Every call on one page, for ports to other languages |
| [`tools/discover.py`](tools/discover.py) | The real slugs, parameter names and graph labels of *your* stack, so the agent doesn't guess |
| Mock mode | The agent runs and tests everything without credentials, then verifies once on the live stack |
| [`samples/`](samples/) | One worked example per pattern to copy from |

### Set it up

1. **Give the agent this repository.** Either build your solution inside a copy of it (for example
   `solutions/my-app/`), or keep it next to your project and name its path in your first prompt.
   Python projects can simply copy the `c64ai/` package.
2. **Create `.env` yourself** (see [`.env.example`](.env.example)). Don't paste credentials into the
   chat: the agent's code reads them from the environment.
3. **Create the inventory:** `python tools/discover.py > stack.md`. Hand it to the agent, or let the
   agent run the command.
4. **Mock first, then live.** Ask the agent to test against `C64AI_MOCK=1` and then run once on the
   real stack and show you the output.

### Prompts that work

Start every task with the context, then the goal:

```text
Read AGENTS.md and docs/api-reference.md in ../solution-onboarding. The inventory of our DCH stack is
in stack.md. Reuse the c64ai package. Use only agents, functions and profiles listed in stack.md.
Test against the mock (C64AI_MOCK=1) first, then run once against the live stack and show me the output.

Goal: …
```

Example goals:

- **Web app**: *"A FastAPI backend and a single-page frontend showing the requirement coverage from the
  function `requirement-coverage`, with a chat panel that asks the agent `test-coverage-assistant`. Show
  its progress live, like `AgentFeed` in c64ai/feedback.py. Keep tokens server-side."*
- **Scheduled report**: *"A script for a weekly job: execute `failed-test-steps`, pass the result to
  the Analysis Engine with the template and prompt of samples/06_html_report, and save the report as
  reports/<date>.html. Exit non-zero if a step fails."*
- **Port**: *"Port c64ai/client.py, agents.py and engine.py to TypeScript (Node 20, fetch). Follow
  docs/api-reference.md and the rules in AGENTS.md. Add tests that use responses recorded from
  c64ai/mock.py."*
- **Debug an agent**: *"The agent `X` answers '…' wrongly. Run samples/07_feedback_events with that
  question and read events.jsonl, report.json and tool-results/. Tell me which tool calls and data led
  to the answer."*

### Tips

- **Discover, don't guess.** Slugs, parameter names and graph labels (often prefixed, such as
  `myproject_Requirement`) come from `tools/discover.py`. Remind the agent when it invents one.
- **Insist on the API rules** in `AGENTS.md`:
  - follow events by sequence instead of polling the status
  - send a new `Idempotency-Key` per start
  - re-list all files on an engine follow-up
  - keep tokens out of browsers and logs
- **Extend the mock** with your own agents and functions (`c64ai/mock.py`) and you get fast, offline
  tests for the solution.
- **Engine runs cost time and tokens** (about 1–2 minutes each). Let the agent iterate against the mock
  and run live only to verify.

## When something goes wrong

The samples print the error and a hint. The most common:

| You see | Meaning |
|---|---|
| `401` | Wrong user, password, client or realm in `.env` |
| `403` | Logged in, but the user lacks the realm role `dch-execute` |
| `404` | Not on this stack, or not published: pick from the list instead of typing |
| `REFRESH_TOKEN_INVALID_V2` | The refresh token was already used; the client logs in again by itself |
| `SESSION_*_V2` | The engine session can't continue; the samples start a fresh one with the same files |
| `IMAGE_UNBOUND_V2`, `ENGINE_REVISION_UNAVAILABLE_V2` | The Analysis Engine isn't set up on this stack: ask your DCH admin |
| SSL errors | Company proxy: set `C64AI_VERIFY_SSL=/path/to/ca-bundle.pem` |

All error codes are listed in [docs/api-reference.md](docs/api-reference.md#errors).

## Repository layout

```
run.py                     pick a sample and run it
samples/NN_name/           one sample per folder: main.py + README.md (06 also has its template and prompt)
c64ai/                     the client used by every sample
  client.py                  login, token refresh, HTTP with error codes
  functions.py               list, detail, execute
  agents.py                  start, follow (log or SSE), answer questions, results, tool results
  engine.py                  profiles, upload, seal, run, follow, outputs, sessions (EngineSession)
  feedback.py                events → readable progress lines and reports
  tui.py, choose.py          the terminal UI and the pickers
  mock.py                    the offline stack (C64AI_MOCK=1)
sample-data/               3 linked CSV files + how to load them into DCH
tools/discover.py          inventory of your stack for people and coding agents
docs/api-reference.md      every call on one page
AGENTS.md, CLAUDE.md       instructions for coding agents
```

Three dependencies: `requests`, `rich` and `python-dotenv`. All sample data is fictional. Licensed under
[Apache 2.0](LICENSE).
