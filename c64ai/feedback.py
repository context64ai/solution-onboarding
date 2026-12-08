"""Turn the event logs of agents and Analysis Engine runs into feedback a user understands.

Both APIs report EVERYTHING they do as numbered events. Use them for:
- live progress ("Calling model", "Query tables & summaries", "Running a command: python ...")
- transparency (which tools ran, what data they returned, which files were made)
- cost and limits (tokens per model call, context size vs. allowance, model requests)
- debugging (status timeline, error codes/categories, the raw log)

    feed = AgentFeed()                         # or EngineFeed()
    for event in agents.follow(client, id):
        line = feed.describe(event)            # None for noise (e.g. every streamed text delta)
        if line: print(line.icon, line.text, line.detail)
    report = agent_report(events, snapshot)    # or engine_report(events, snapshot)

Agent events (`event_type`), as a DCH 4 stack sends them:
  execution.{accepted,queued,started,waiting_for_input,input_provided,cancel_requested,succeeded,failed,
             timed_out,cancelled}    the execution's lifecycle (drives the status)
  agent.{ready,started,succeeded,...} the agent runtime inside the execution
  message.created                     a message (your prompt: role=user)
  context.assembled                   a model call: context size, and once done tokens + duration
  assistant.progress.updated          a short phase text ("Calling model")
  assistant.output.{delta,completed}  the answer, streamed and final
  tool.call.{started,completed,failed,denied}  tool calls; `tool_presentation` has a readable name
  artifact.created                    a stored tool result (the data a tool returned; downloadable)
  subagent.*, skill.loaded, plan.updated, analysis.updated  when the agent uses them
Analysis Engine events (`payload.kind`):
  status, terminal, session, progress (initializing | working | turn_complete), tool (bash/read/write/...),
  message (append | replace), usage, artifact
Unknown types are shown generically, so you always see everything the stack sends.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional


@dataclass
class Line:
    icon: str
    text: str
    detail: str = ""
    style: str = ""  # a rich style: "green", "red", "dim", ...


def _obj(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _short(value: Any, limit: int = 120) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _time(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def seconds_between(start: Any, end: Any) -> Optional[float]:
    a, b = _time(start), _time(end)
    return round((b - a).total_seconds(), 1) if a and b else None


def _count(values: Any) -> dict:
    counts: dict = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


STATUS_STYLE = {
    "SUCCEEDED": "green", "FAILED": "red", "TIMED_OUT": "red", "CANCELLED": "yellow",
    "WAITING_FOR_INPUT": "magenta", "RUNNING": "cyan", "QUEUED": "dim", "ACCEPTED": "dim",
}

# =============================================================================================
# Agents (M4AI v2 executions)
# =============================================================================================

AGENT_STATUS_TEXT = {
    "accepted": "Accepted by the stack",
    "queued": "Queued",
    "started": "Execution started",
    "waiting_for_input": "The agent asks you a question",
    "input_provided": "Your answer was handed to the agent",
    "cancel_requested": "Stopping",
    "succeeded": "Finished",
    "failed": "Failed",
    "timed_out": "Timed out",
    "cancelled": "Cancelled",
}


def artifact_id_of(payload: dict) -> Optional[str]:
    """`artifact.created` carries the id in `entity_id` (its `artifact_id` field is empty)."""
    return payload.get("artifact_id") or payload.get("entity_id")


class AgentFeed:
    """Stateful: one line per streamed message and per model call, not one per event."""

    def __init__(self) -> None:
        self.writing: set = set()
        self.model_calls: set = set()

    def describe(self, event: dict) -> Optional[Line]:
        kind = event.get("event_type", "")
        p = event.get("payload") or {}
        tool = event.get("tool_presentation") or {}
        sub = event.get("subagent") or {}
        nested = " (sub-agent)" if event.get("origin_execution_id") else ""

        if kind.startswith("execution."):
            state = kind.split(".", 1)[1]
            return Line("●", AGENT_STATUS_TEXT.get(state, state) + nested, _short(p.get("error_category") or ""),
                        STATUS_STYLE.get(state.upper(), ""))
        if kind.startswith("agent."):
            state = kind.split(".", 1)[1]
            return Line("·", f"Agent runtime {state}" + nested, _short(p.get("error_category") or ""), "dim")
        if kind == "message.created":
            role = p.get("role", "")
            if role == "user":
                return Line("›", "Prompt received" + nested, _short(p.get("content"), 80), "dim")
            return Line("✎", f"Message from {role or 'agent'}" + nested, _short(p.get("content"), 80))
        if kind == "context.assembled":
            return self._model_call(event.get("context_manifest") or {}, nested)
        if kind == "assistant.output.delta":
            if p.get("message_id") in self.writing:
                return None  # one line per message, not per token
            self.writing.add(p.get("message_id"))
            return Line("✎", "Streaming the answer" + nested, "", "dim")
        if kind == "assistant.output.completed":
            return Line("✎", "Answer complete" + nested, f"{len(p.get('content') or '')} characters", "green")
        if kind == "assistant.progress.updated":
            return Line("…", _short(p.get("status") or p.get("message") or "Working", 100) + nested, "", "cyan")
        if kind.startswith("tool.call."):
            state = kind.rsplit(".", 1)[1]
            icon = {"started": "⚙", "completed": "✔", "failed": "✘", "denied": "⛔"}.get(state, "⚙")
            style = {"completed": "green", "failed": "red", "denied": "red"}.get(state, "")
            detail = tool.get("display_description") or state
            if p.get("error_category"):
                detail = f"{p['error_category']}: {detail}"
            return Line(icon, (tool.get("display_name") or "Tool call") + nested, _short(detail), style)
        if kind == "artifact.created":
            return Line("📄", "Tool result stored" + nested, f"artifact {str(artifact_id_of(p))[:8]}…", "dim")
        if kind.startswith("subagent."):
            state = kind.split(".", 1)[1]
            return Line("⇄", f"Sub-agent {sub.get('target_alias') or ''} {state}".replace("  ", " "), "", "blue")
        if kind == "skill.loaded":
            return Line("★", "Loaded a skill", _short(p.get("name") or p.get("entity_id")), "blue")
        if kind == "plan.updated":
            return Line("☰", "Plan updated", _plan_summary(p), "blue")
        if kind == "analysis.updated":
            a = p.get("analysis") or {}
            done, total = a.get("completed_chunks") or 0, a.get("total_chunks") or 0
            return Line("▤", "Analysing query results in parts", f"{done} of {total} parts" if total else "", "blue")
        return Line("·", kind or "event", _short(json.dumps(p, ensure_ascii=False), 100), "dim")

    def _model_call(self, manifest: dict, nested: str) -> Optional[Line]:
        number = manifest.get("model_call_index")
        activity = manifest.get("model_activity") or {}
        done = bool(activity.get("outcome") and activity.get("finished_at"))
        key = (manifest.get("manifest_id"), done)
        if key in self.model_calls:
            return None
        self.model_calls.add(key)
        if not done:
            size = manifest.get("input_tokens")
            allowance = manifest.get("input_allowance")
            detail = f"{size:,} context tokens" if isinstance(size, int) else ""
            if isinstance(size, int) and allowance:
                detail += f" of {allowance:,} allowed"
            return Line("◆", f"Model call {number}{nested}", detail, "dim")
        usage = activity.get("usage") or {}
        parts = [f"{usage.get('prompt_tokens', 0):,} in / {usage.get('completion_tokens', 0):,} out tokens"]
        if activity.get("elapsed_ms"):
            parts.append(f"{activity['elapsed_ms'] / 1000:.1f} s")
        if activity.get("finish_reason"):
            parts.append(str(activity["finish_reason"]))
        style = "dim" if activity.get("outcome") == "SUCCEEDED" else "red"
        return Line("◆", f"Model call {number} done{nested}", ", ".join(parts), style)


def _plan_summary(payload: dict) -> str:
    plan = payload.get("plan") if isinstance(payload.get("plan"), dict) else payload
    steps = plan.get("steps") or plan.get("items") or []
    if isinstance(steps, list) and steps:
        titles = [str(s.get("title") or s.get("description") or s) if isinstance(s, dict) else str(s) for s in steps]
        return _short(f"{len(steps)} steps: " + "; ".join(titles), 140)
    return ""


def model_calls(snapshot: dict, events: list[dict] | None = None) -> list[dict]:
    """One row per model call: context tokens, provider-reported usage, duration, finish reason.
    Source: the snapshot's `context_manifests` (or the `context.assembled` events)."""
    manifests = list(snapshot.get("context_manifests") or [])
    if not manifests:  # fall back to the last version of each manifest in the events
        latest: dict = {}
        for e in events or []:
            if e.get("event_type") == "context.assembled" and e.get("context_manifest"):
                latest[e["context_manifest"].get("manifest_id")] = e["context_manifest"]
        manifests = list(latest.values())
    rows = []
    for m in manifests:
        activity = m.get("model_activity") or {}
        usage = activity.get("usage") or {}
        rows.append({
            "call": m.get("model_call_index"),
            "context_tokens": m.get("input_tokens"),
            "allowance": m.get("input_allowance"),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "seconds": round(activity["elapsed_ms"] / 1000, 1) if activity.get("elapsed_ms") else None,
            "finish_reason": activity.get("finish_reason"),
            "tool_calls": activity.get("tool_call_count"),
            "outcome": activity.get("outcome"),
            "sources": _count(s.get("source_type") for s in m.get("sources") or []),
        })
    return sorted(rows, key=lambda r: r["call"] or 0)


def agent_report(events: list[dict], snapshot: dict, tool_calls: list[dict] | None = None) -> dict:
    """Everything an execution tells you, condensed: timing, model calls, tools, results, errors."""
    tools: dict[str, dict] = {}
    for e in events:
        if not e.get("event_type", "").startswith("tool.call."):
            continue
        p, presentation = e.get("payload") or {}, e.get("tool_presentation") or {}
        tool_id = p.get("entity_id") or presentation.get("tool_call_id")
        if not tool_id:
            continue
        entry = tools.setdefault(tool_id, {"name": None, "description": None, "status": None, "tool_name": None,
                                           "result_artifact": None, "started": e.get("occurred_at"), "finished": None})
        entry["name"] = presentation.get("display_name") or entry["name"]
        entry["description"] = presentation.get("display_description") or entry["description"]
        entry["status"] = p.get("status") or e["event_type"].rsplit(".", 1)[1].upper()
        entry["result_artifact"] = p.get("artifact_id") or entry["result_artifact"]
        if e["event_type"] != "tool.call.started":
            entry["finished"] = e.get("occurred_at")
    for call in tool_calls or []:  # the tool-calls endpoint adds the technical name and provenance
        entry = tools.get(call.get("tool_call_id"))
        if entry is not None:
            entry["tool_name"] = call.get("tool_name") or (call.get("provenance") or {}).get("tool_id")
            entry["name"] = entry["name"] or call.get("display_name")
    calls = model_calls(snapshot, events)
    created = next((e.get("occurred_at") for e in events if e.get("event_type") == "execution.accepted"), None)
    return {
        "status": snapshot.get("status"),
        "error_category": snapshot.get("safe_error_category"),
        "agent_version": (snapshot.get("target") or {}).get("version"),
        "source_phase": (snapshot.get("target") or {}).get("source_phase"),
        "queued_seconds": seconds_between(created, snapshot.get("started_at")),
        "running_seconds": seconds_between(snapshot.get("started_at"), snapshot.get("finished_at")),
        "events": len(events),
        "event_types": _count(e.get("event_type") for e in events),
        "model_calls": calls,
        "prompt_tokens": sum(c["prompt_tokens"] or 0 for c in calls),
        "completion_tokens": sum(c["completion_tokens"] or 0 for c in calls),
        "tools": [{**t, "seconds": seconds_between(t["started"], t["finished"])} for t in tools.values()],
        "artifacts": list(snapshot.get("artifacts") or []),
        "subagents": snapshot.get("subagents") or sorted({(e.get("subagent") or {}).get("target_alias") or "?"
                                                          for e in events if e.get("event_type", "").startswith("subagent.")}),
        "analyses": snapshot.get("analyses") or [],
        "plan": snapshot.get("plan"),
        "skills": sum(1 for e in events if e.get("event_type") == "skill.loaded"),
    }


# =============================================================================================
# Analysis Engine runs
# =============================================================================================

ENGINE_PHASE = {
    "initializing": "Starting the sandbox",
    "working": "Working on the files",
    "turn_complete": "Publishing the results",
}
ENGINE_STATUS = {
    "ACCEPTED": "Accepted, waiting for a free sandbox",
    "QUEUED": "Waiting for a free sandbox",
    "RUNNING": "Running",
    "CANCEL_REQUESTED": "Stopping",
    "SUCCEEDED": "Finished",
    "FAILED": "Failed",
    "TIMED_OUT": "Timed out",
    "CANCELLED": "Cancelled",
}
ENGINE_TOOL = {
    "bash": "Running a command",
    "write": "Writing a file",
    "edit": "Editing a file",
    "read": "Reading a file",
    "grep": "Searching the files",
    "glob": "Listing files",
}


def engine_kind(event: dict) -> str:
    return str(_obj(event.get("payload")).get("kind") or event.get("kind") or "")


def _tool_detail(payload: dict) -> str:
    args = _obj(payload.get("input_json") or payload.get("input"))
    for key in ("command", "file_path", "path", "pattern", "glob"):
        if isinstance(args.get(key), str):
            return _short(args[key], 140)
    return ""


class EngineFeed:
    """Stateful. A tool call arrives as many events (its input streams in): one line per call, printed
    as soon as its input is known. Repeated usage events are shown once."""

    def __init__(self) -> None:
        self.shown_tools: set = set()
        self.shown_messages: set = set()
        self.phase: str | None = None
        self.usage: str | None = None

    def describe(self, event: dict) -> Optional[Line]:
        p = _obj(event.get("payload"))
        kind = engine_kind(event)
        if kind in ("status", "terminal"):
            status = str(p.get("status") or "")
            return Line("●", ENGINE_STATUS.get(status, status.title() or kind), p.get("error_code") or "",
                        STATUS_STYLE.get(status, ""))
        if kind == "progress":
            phase = str(p.get("phase") or "working")
            if phase == self.phase:
                return None
            self.phase = phase
            return Line("…", ENGINE_PHASE.get(phase, phase), "", "cyan")
        if kind == "tool":
            name, item = str(p.get("tool_name") or "tool"), p.get("item_id")
            if p.get("error_json"):
                return Line("✘", f"{ENGINE_TOOL.get(name, name)} failed", _short(p.get("error_json")), "red")
            detail = _tool_detail(p)
            if item in self.shown_tools or (not detail and p.get("tool_state") != "completed"):
                return None  # wait until the input is known; show each call once
            self.shown_tools.add(item)
            return Line("⚙", ENGINE_TOOL.get(name, f"Using {name}"), detail)
        if kind == "message":
            if p.get("item_id") in self.shown_messages:
                return None
            self.shown_messages.add(p.get("item_id"))
            return Line("✎", "Writing the answer", "", "dim")
        if kind == "artifact":
            artifact = _obj(p.get("artifact"))
            size = artifact.get("byte_length")
            return Line("📄", "File", f"{artifact.get('path')}" + (f" ({size:,} bytes)" if size else ""), "green")
        if kind == "usage":
            text = usage_text(_obj(p.get("usage")))
            if text == self.usage:
                return None
            self.usage = text
            return Line("Σ", "Usage", text, "dim")
        if kind == "session":
            return Line("⌂", f"Session {p.get('session_state') or ''}".strip(),
                        _short(p.get("analysis_engine_session_id"), 40), "dim")
        return Line("·", kind or "event", _short(json.dumps(p, ensure_ascii=False), 100), "dim")


def usage_text(usage: dict | None) -> str:
    if not usage:
        return ""
    parts = []
    # As the engine reports them; input_tokens may leave out cached context, so it can be tiny.
    for key, label in (("input_tokens", "input tokens"), ("output_tokens", "output tokens"),
                       ("reasoning_tokens", "reasoning tokens"), ("model_requests", "model requests")):
        if usage.get(key):
            parts.append(f"{usage[key]:,} {label}")
    return ", ".join(parts) or _short(json.dumps(usage), 100)


def engine_report(events: list[dict], snapshot: dict) -> dict:
    """Everything a run tells you, condensed: timing, tools with their commands, files, usage, errors."""
    tools: dict[str, dict] = {}
    for e in events:
        if engine_kind(e) != "tool":
            continue
        p = _obj(e.get("payload"))
        entry = tools.setdefault(p.get("item_id") or str(len(tools)), {
            "tool": p.get("tool_name"), "detail": "", "state": None, "error": None,
            "started": e.get("created_at"), "finished": None})
        entry["detail"] = _tool_detail(p) or entry["detail"]
        entry["state"] = p.get("tool_state") or entry["state"]
        entry["error"] = _short(p.get("error_json"), 200) if p.get("error_json") else entry["error"]
        if p.get("tool_state") in ("completed", "failed"):
            entry["finished"] = e.get("created_at")
    artifacts = snapshot.get("artifacts") or []
    return {
        "status": snapshot.get("status"),
        "error_code": snapshot.get("error_code"),
        "session_id": snapshot.get("analysis_engine_session_id"),
        "turn": snapshot.get("turn_index"),
        "previous_run_id": snapshot.get("previous_run_id"),
        "profile_version": snapshot.get("profile_version"),
        "engine_revision": snapshot.get("engine_revision"),
        "queued_seconds": seconds_between(snapshot.get("created_at"), snapshot.get("started_at")),
        "running_seconds": seconds_between(snapshot.get("started_at"), snapshot.get("finished_at")),
        "events": len(events),
        "event_kinds": _count(engine_kind(e) for e in events),
        "tools": [{**t, "seconds": seconds_between(t["started"], t["finished"])} for t in tools.values()],
        "outputs": [a for a in artifacts if str(a.get("path", "")).startswith("outputs/")],
        "usage": snapshot.get("usage"),
    }
