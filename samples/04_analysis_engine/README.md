# 04 · Analysis Engine

Give the Analysis Engine data files and a task, follow it live while it works in its sandbox, then
download the answer and the files it created. Ask follow-ups in the same session.

```bash
python samples/04_analysis_engine/main.py
```

The **Analysis Engine** is a sandboxed coding analyst: a model with bash and Python (pandas,
matplotlib, …), **without network access and without DCH access**. It sees only the files you give it,
and it leaves its results as files: CSVs, charts, Markdown or HTML reports. A **profile**, created in
the DCH UI, fixes the engine, the model and the limits (CPU, memory, time).

## What happens

Every step is its own call, and the sample shows them one by one:

| Step | Call | Returns |
|---|---|---|
| Pick a profile | `GET {base}/m4ai/api/v2/analysis-engine-profiles/page?lifecycle_state=active` | `profile_id`, `version` |
| Upload (per file) | `POST .../v2/analysis-engine-files`, multipart with one part `file` | `file_id` |
| Seal the inputs | `POST .../v2/analysis-engine-inputs` with `{profile_id, profile_version, instructions, file_ids, dataset_descriptions}` | `input_set_id` |
| Start | `POST .../v2/analysis-engine-runs` with `{profile_id, profile_version, input_set_id, analysis_engine_session_id}` and an `Idempotency-Key` | `202` with `run_id` and the session id |
| Follow | `GET .../v2/analysis-engine-runs/{run_id}/events?after_sequence=N` | `{items, has_more, status}` |
| Result | `GET .../v2/analysis-engine-runs/{run_id}` | `answer`, `artifacts`, `usage`, `error_code` |
| Files | `GET .../v2/analysis-engine-runs/{run_id}/artifacts/{artifact_id}/content` | the bytes |
| Clean up | `DELETE .../v2/analysis-engines/sessions/{session_id}` | |

`dataset_descriptions` maps each file name to one sentence about what it holds and how it links to the
other files. **Describe every file**: it makes a big difference to the result.

## Sessions and follow-ups

The first run creates a **session**: a workspace plus the conversation. To continue, seal a new input
set that lists **all** of the session's files again, and start with `analysis_engine_session_id`. The
engine keeps its earlier work, so "now as a chart per category" works.

These error codes mean the session can't continue: `SESSION_NOT_RESUMABLE_V2`, `SESSION_NOT_FOUND_V2`,
`SESSION_PIN_MISMATCH_V2` and `SESSION_DELETING_V2`. Start a fresh session with the same files (the
sample and `EngineSession` do this automatically). `SESSION_BUSY_V2` means a run of the session is
still active.

## In your own code

```python
from pathlib import Path
from c64ai import C64AIClient, engine

client = C64AIClient()
profile = engine.list_profiles(client)[0]
session = engine.EngineSession(client, profile)
session.add_file("requirements.csv", Path("sample-data/requirements.csv").read_bytes(),
                 "One row per requirement. Key: requirement_id.")
result = session.ask("Which requirements are MUST and still DRAFT? Write them to a CSV.")
print(result.answer)
session.save_outputs(result, Path("output/mine"))
```

## Tips

- A run takes **30–120 s** before the first event while a fresh sandbox starts. That's normal.
- The engine finds your files in `/inputs/run-<id>/`. Ask it to write its deliverables to
  `/workspace/outputs/`: the samples add this hint to every task (`engine.OUTPUTS_HINT`). The snapshot's
  `artifacts` then lists exactly those files.
- File names: letters, digits, `.`, `_` and `-`. `README.md`, `instructions.md`, `request.json` and
  `manifest.json` are reserved for the engine's own files (`engine.safe_name` takes care of this).
- Answers may end with a `<deliver-assets>` block for the engine's own bookkeeping.
  `engine.clean_answer` removes it.
- `IMAGE_UNBOUND_V2` means the engine has no runtime image on this stack. Ask your DCH admin.
