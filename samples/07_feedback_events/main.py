"""Sample 07 · Feedback & events: everything agents and the Analysis Engine tell you while and after they work.

Both report every step as numbered events (no gaps, apply in order). This sample prints each event with its
sequence number and type, then builds a full report and saves the raw material for your own UI or logs:

  Agent v2                                          Analysis Engine
  - lifecycle   execution.* / agent.*               - status, session, progress phases
  - model calls context.assembled: context size,    - every tool call: bash commands, files read/written
                tokens in/out, duration, reason     - the answer as it is written (message append/replace)
  - tools       tool.call.* + GET .../tool-calls    - output files (artifact) and token usage (usage)
  - tool results artifact.created -> download the   - snapshot: timing, turn, engine revision, error_code
                data each tool returned             - session: GET/DELETE .../analysis-engines/sessions/{id}
  - answer      assistant.output.delta/completed
  - snapshot    timing, context_manifests, tools, artifacts, error category
  Two ways to follow: poll GET .../events (simple, reliable) or the SSE stream GET .../stream (live; the
  gateway may buffer it, so the client also reads the log whenever the stream is quiet).

Run:  python samples/07_feedback_events/main.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root, so `import c64ai` works

from rich.table import Table  # noqa: E402

from c64ai import C64AIClient, agents, engine, tui  # noqa: E402
from c64ai.choose import SAMPLE_DESCRIPTIONS, choose_agent, choose_profile, choose_sample_files  # noqa: E402
from c64ai.feedback import (AgentFeed, EngineFeed, agent_report, engine_kind, engine_report,  # noqa: E402
                            usage_text)


def table(title: str, columns: list[str], rows: list[list]) -> None:
    if not rows:
        return
    t = Table(title=title, title_justify="left", header_style="bold")
    for column in columns:
        t.add_column(column, overflow="fold", max_width=60)
    for row in rows:
        t.add_row(*["" if v is None else str(v) for v in row])
    tui.console.print(t)


def save_raw(folder: Path, events: list[dict], snapshot: dict, report: dict, extra: dict | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "events.jsonl").open("w", encoding="utf-8") as f:
        for event in events:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    tui.save_json(folder / "snapshot.json", snapshot)
    tui.save_json(folder / "report.json", report)
    for name, data in (extra or {}).items():
        tui.save_json(folder / name, data)
    tui.console.print(f"\nRaw material saved to [bold]{tui.relative(folder)}/[/]: events.jsonl, snapshot.json, "
                      f"report.json{''.join(', ' + n for n in (extra or {}))}")


# ---------------------------------------------------------------------------------------------
# Agent v2
# ---------------------------------------------------------------------------------------------

def agent_demo(client: C64AIClient, out: Path) -> None:
    agent = choose_agent(client)
    prompt = tui.ask("Your question", default="Which MUST requirements are not covered by any test case?")
    mode = tui.pick("How should we follow the execution?", [
        ("poll", "Poll the event log every 2 s (GET .../events)"),
        ("stream", "SSE stream (GET .../stream) + the log when the stream is quiet"),
    ], [("Mode", lambda m: m[0]), ("How", lambda m: m[1])], default="1", what="mode")

    tui.section("Live: every event (sequence, type) and what it means")
    with tui.LiveFeed(AgentFeed(), raw=True) as on_event:
        result = agents.run_agent(client, agent, prompt, on_event=on_event, use_stream=mode[0] == "stream")
    if result.waiting_for_input:
        tui.info("The agent asked a question back (WAITING_FOR_INPUT). Sample 03 shows how to answer it.")
    tool_calls = agents.list_tool_calls(client, result.execution_id)
    report = agent_report(result.events, result.snapshot, tool_calls)

    tui.section("Report")
    tui.markdown(f"Answer · {result.status}", result.answer, style="green" if result.status == "SUCCEEDED" else "red")
    tui.key_values("Execution", {
        "status": report["status"], "error category": report["error_category"],
        "agent version": f"{report['agent_version']} ({report['source_phase']})",
        "queued": f"{report['queued_seconds']} s", "running": f"{report['running_seconds']} s",
        "execution / session": f"{result.execution_id} / {result.session_id}",
        "events": report["events"],
    })
    table("Model calls (context.assembled): tokens in context / sent / generated", ["#", "Context", "In", "Out", "Sec",
                                                                                    "Finish", "Tools", "Sources"],
          [[c["call"], c["context_tokens"], c["prompt_tokens"], c["completion_tokens"], c["seconds"],
            c["finish_reason"], c["tool_calls"], ", ".join(f"{k} {v}" for k, v in c["sources"].items())]
           for c in report["model_calls"]])
    table("Tool calls (tool.call.* + GET .../tool-calls)", ["Tool", "Technical name", "Status", "Seconds", "Result"],
          [[t["name"], t["tool_name"], t["status"], t["seconds"], (t["result_artifact"] or "")[:8]]
           for t in report["tools"]])
    table("Event types", ["Type", "Count"], [[k, v] for k, v in report["event_types"].items()])
    if report["subagents"] or report["analyses"] or report["plan"]:
        tui.key_values("Also used", {"sub-agents": report["subagents"], "analyses": report["analyses"],
                                     "plan": report["plan"]})

    folder = out / f"agent-{result.execution_id}"
    if result.artifacts and tui.confirm(f"Download the {len(result.artifacts)} stored tool result(s)? "
                                        "(the data the agent based its answer on)", default=True):
        for artifact in result.artifacts:
            data = agents.download_artifact(client, result.execution_id, artifact["artifact_id"])
            target = folder / "tool-results" / f"{artifact['artifact_id']}.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            try:
                rows = (json.loads(data).get("result") or {}).get("row_count")
            except (ValueError, AttributeError):
                rows = None
            tui.console.print(f"  [green]✔[/] {artifact.get('tool') or 'tool'} → {tui.relative(target)}"
                              + (f" ({rows} rows)" if rows is not None else ""))
    save_raw(folder, result.events, result.snapshot, report, {"tool-calls.json": tool_calls})


# ---------------------------------------------------------------------------------------------
# Analysis Engine
# ---------------------------------------------------------------------------------------------

def engine_demo(client: C64AIClient, out: Path) -> None:
    profile = choose_profile(client)
    files = choose_sample_files()
    task = tui.ask("Task", default="Which requirements have no test case? Write them to a CSV file.")
    session = engine.EngineSession(client, profile)
    for path in files:
        session.add_file(path.name, path.read_bytes(), SAMPLE_DESCRIPTIONS.get(path.name), "text/csv")

    tui.section("Live: every event (sequence, kind) and what it means")
    with tui.LiveFeed(EngineFeed(), raw=True) as on_event:
        result = session.ask(task, on_event=on_event)
    report = engine_report(result.events, result.snapshot)

    tui.section("Report")
    tui.markdown(f"Answer · {result.status}", result.answer or f"Error code: {result.error_code}",
                 style="green" if result.status == "SUCCEEDED" else "red")
    tui.key_values("Run", {
        "status": report["status"], "error code": report["error_code"],
        "waiting for a sandbox": f"{report['queued_seconds']} s", "running": f"{report['running_seconds']} s",
        "session / turn": f"{report['session_id']} / {report['turn']}",
        "profile version": report["profile_version"], "engine": report["engine_revision"],
        "usage": usage_text(report["usage"]), "events": report["events"],
    })
    table("Tool calls (what the engine did in its sandbox)", ["Tool", "Command / file", "State", "Seconds", "Error"],
          [[t["tool"], t["detail"], t["state"], t["seconds"], t["error"]] for t in report["tools"]])
    table("Output files", ["Path", "Type", "Bytes"],
          [[a.get("path"), a.get("media_type"), a.get("byte_length")] for a in report["outputs"]])
    table("Event kinds", ["Kind", "Count"], [[k, v] for k, v in report["event_kinds"].items()])
    messages = [e for e in result.events if engine_kind(e) == "message"]
    tui.info(f"The answer arrived in {len(messages)} message events (append = more text, replace = final text).")

    folder = out / f"engine-{result.run_id}"
    saved = session.save_outputs(result, folder)
    session_info = engine.get_session(client, result.session_id) if result.session_id else None
    if session_info:
        tui.key_values("Session (GET .../analysis-engines/sessions/{id})",
                       {k: v for k, v in session_info.items() if not isinstance(v, (dict, list))})
    save_raw(folder, result.events, result.snapshot, report, {"session.json": session_info or {}})
    if saved:
        tui.console.print("Output files: " + ", ".join(tui.relative(p) for p in saved))
    if result.session_id and tui.confirm("Delete the session (frees its workspace)?", default=True):
        engine.delete_session(client, result.session_id)
        tui.console.print("[green]✔ Session deleted.[/]")


def main() -> None:
    client = C64AIClient()
    tui.banner("07 · Feedback & events", "Every event, model call, tool call, file and token, and how to use them",
               client.settings)
    out = tui.output_dir("07_feedback_events")
    choice = tui.pick("What do you want to observe?", ["Agent v2 execution", "Analysis Engine run"],
                      [("Observe", lambda x: x)], default="1", what="option")
    if choice.startswith("Agent"):
        agent_demo(client, out)
    else:
        engine_demo(client, out)


if __name__ == "__main__":
    tui.run(main)
