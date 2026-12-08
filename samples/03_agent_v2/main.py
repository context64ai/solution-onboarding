"""Sample 03 · Agent v2: pick an M4AI v2 agent, ask it something, watch it work, ask follow-ups.

An agent reads the knowledge graph with tools (graph queries, functions, views, sub-agents) and answers in
natural language. Use it when the question is open and the agent should find the data itself.

    list      GET  /m4ai/api/v2/agents?page=1&page_size=20
    start     POST /m4ai/api/v2/agents/{slug}/executions      Idempotency-Key: <uuid>       -> 202
              {"schema_version": "2.0", "agent_version": 1, "session_id": null,
               "input": {"content": "...", "content_type": "text/plain"}, "refresh_token": "..."}
              (a DRAFT runs via POST .../agents/{slug}/versions/{v}/draft-executions + draft_revision)
    follow    GET  /m4ai/api/v2/executions/{id}/events?after_sequence=N    until the turn ends
    answer    GET  /m4ai/api/v2/executions/{id}                             transcript -> answer
    question  POST /m4ai/api/v2/executions/{id}/input   when the status is WAITING_FOR_INPUT
    follow-up the same start call with "session_id" of the previous execution

Run:  python samples/03_agent_v2/main.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root, so `import c64ai` works

from c64ai import C64AIClient, agents, tui  # noqa: E402
from c64ai.choose import choose_agent  # noqa: E402
from c64ai.feedback import AgentFeed, agent_report  # noqa: E402

DEFAULT_PROMPT = "Which requirements have no test case, and which have failing tests?"


def ask_agent(client: C64AIClient, agent: agents.Agent, prompt: str, session_id: str | None) -> agents.AgentResult:
    """One turn: start, follow the events live, and answer the agent's questions until it is done."""
    with tui.LiveFeed(AgentFeed()) as on_event:
        result = agents.run_agent(client, agent, prompt, session_id=session_id, on_event=on_event)
    while result.waiting_for_input:  # the agent asked YOU something: the same execution continues
        tui.markdown("The agent asks", result.answer, style="magenta")
        reply = ""
        while not reply:  # the agent needs a real answer to continue
            reply = tui.ask("Your answer")
        before = agents.get_execution(client, result.execution_id)
        agents.send_input(client, result.execution_id, reply)
        with tui.LiveFeed(AgentFeed()) as on_event:
            result = agents.finish(client, result.execution_id, result.session_id,
                                   after_sequence=int(before.get("last_sequence") or 0),
                                   exclude_message_ids=agents.message_ids(before), on_event=on_event)
    return result


def main() -> None:
    client = C64AIClient()
    tui.banner("03 · Agent v2", "Ask a DCH agent, watch its steps live, continue the conversation", client.settings)
    out = tui.output_dir("03_agent_v2")

    tui.section("1. Pick an agent")
    agent = choose_agent(client)
    target = agent.runnable()
    tui.info(f"Runs version {target['version']} ({target['state'].lower()})." if target else "")

    session_id, turn, transcript = None, 0, [f"# Conversation with {agent.title} ({agent.slug})\n"]
    prompt = tui.ask("Your question", default=DEFAULT_PROMPT)
    while prompt:
        turn += 1
        tui.section(f"Turn {turn}" + (" · same session" if session_id else " · new session"))
        result = ask_agent(client, agent, prompt, session_id)
        session_id = result.session_id

        style = "green" if result.status == "SUCCEEDED" else "red"
        tui.markdown(f"Answer · {result.status}", result.answer, style=style)
        report = agent_report(result.events, result.snapshot)
        tui.key_values("About this answer", {
            "execution": result.execution_id,
            "session": result.session_id,
            "tools used": ", ".join(dict.fromkeys(t["name"] for t in report["tools"] if t["name"])) or "none",
            "model calls": f"{len(report['model_calls'])} · {report['prompt_tokens']:,} prompt + "
                           f"{report['completion_tokens']:,} completion tokens" if report["model_calls"] else None,
            "time": f"{report['queued_seconds'] or 0:.0f} s queued, {report['running_seconds'] or 0:.0f} s running"
            if report["running_seconds"] is not None else None,
            "error": report["error_category"],
        })
        transcript += [f"## Turn {turn}\n\n**You:** {prompt}\n", f"**Agent ({result.status}):**\n\n{result.answer}\n"]
        (out / f"conversation-{session_id}.md").write_text("\n".join(transcript), encoding="utf-8")

        prompt = tui.ask("Follow-up question (empty = quit)", default="")
    tui.console.print(f"Conversation saved to [bold]{tui.relative(out)}/[/]")


if __name__ == "__main__":
    tui.run(main)
