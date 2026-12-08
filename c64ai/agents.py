"""M4AI v2 agents. A start only ACCEPTS an execution (HTTP 202); you then follow its event log.

    agents = list_agents(client)                                  GET  /m4ai/api/v2/agents
    ex = start_execution(client, agent, "question")               POST /m4ai/api/v2/agents/{slug}/executions
    for event in follow(client, ex.execution_id):                 GET  /m4ai/api/v2/executions/{id}/events
        ...                                                       (or the SSE stream: .../stream)
    snapshot = get_execution(client, ex.execution_id)             GET  /m4ai/api/v2/executions/{id}
    answer = answer_of(snapshot)

- Sessions are conversations: pass `session_id` of an earlier execution to ask a follow-up.
- WAITING_FOR_INPUT: the agent asked YOU something. Answer with send_input(); the same execution goes on.
- Events are numbered (`sequence`) from 1 without gaps. Keep the last one as your cursor.
- HTTP 410 on the event log = the cursor expired: re-read the snapshot and continue from `last_sequence`.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional

import requests

from c64ai.client import ApiError, C64AIClient

SCHEMA_VERSION = "2.0"
TERMINAL = {"SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED"}
WAITING = "WAITING_FOR_INPUT"
STATUS_OF_EVENT = {
    "execution.accepted": "ACCEPTED",
    "execution.queued": "QUEUED",
    "execution.started": "RUNNING",
    "execution.input_provided": "RUNNING",
    "execution.waiting_for_input": WAITING,
    "execution.cancel_requested": "CANCEL_REQUESTED",
    "execution.succeeded": "SUCCEEDED",
    "execution.failed": "FAILED",
    "execution.timed_out": "TIMED_OUT",
    "execution.cancelled": "CANCELLED",
}


def ends_turn(status: str | None) -> bool:
    """True when the agent is done for now: finished, or waiting for your answer."""
    return status in TERMINAL or status == WAITING


class CursorExpired(ApiError):
    """The stack no longer holds the events after our cursor: resync from the snapshot."""


@dataclass
class Agent:
    agent_id: str
    slug: str
    title: str
    description: str
    versions: list[dict] = field(default_factory=list)  # [{version, state, revision}]
    raw: dict = field(default_factory=dict, repr=False)

    def runnable(self, version: int | None = None) -> Optional[dict]:
        """The version to run: the pinned one, else the newest PUBLISHED, else the newest DRAFT."""
        candidates = sorted(
            (v for v in self.versions if v.get("state") in ("PUBLISHED", "DRAFT") and isinstance(v.get("version"), int)),
            key=lambda v: v["version"],
            reverse=True,
        )
        if version is not None:
            return next((v for v in candidates if v["version"] == version), None)
        return next((v for v in candidates if v["state"] == "PUBLISHED"), None) or (candidates[0] if candidates else None)

    @property
    def published_version(self) -> int | None:
        published = [v["version"] for v in self.versions if v.get("state") == "PUBLISHED"]
        return max(published) if published else None


@dataclass
class Execution:
    execution_id: str
    session_id: str
    version: int | None
    raw: dict = field(default_factory=dict, repr=False)


# ---------------------------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------------------------

def list_agents(client: C64AIClient, search: str | None = None) -> list[Agent]:
    params = {"search": search} if search else {}
    return [
        Agent(
            agent_id=str(item.get("agent_id", "")),
            slug=item.get("slug", ""),
            title=item.get("title") or item.get("slug", ""),
            description=item.get("description") or "",
            versions=[v for v in item.get("versions") or [] if isinstance(v, dict)],
            raw=item,
        )
        for item in client.pages("m4ai", "v2/agents", size=20, params=params)
    ]


# ---------------------------------------------------------------------------------------------
# Start, answer, cancel
# ---------------------------------------------------------------------------------------------

def start_execution(
    client: C64AIClient, agent: Agent, prompt: str, *, session_id: str | None = None, version: int | None = None
) -> Execution:
    """Starts the agent (HTTP 202). Drafts run through the draft endpoint, like "Run agent" in the DCH UI."""
    target = agent.runnable(version)
    if target is None:
        raise ApiError(f"Agent '{agent.slug}' has no published or draft version to run.")

    def send(key: str) -> dict:
        body = {
            "schema_version": SCHEMA_VERSION,
            "session_id": session_id,  # None = a new conversation
            "input": {"content": prompt, "content_type": "text/plain"},
            # The run may outlive the access token: M4AI renews the credentials with this one.
            "refresh_token": client.refresh_token,
        }
        if target["state"] == "DRAFT":
            body["draft_revision"] = target.get("revision") or 1
            path = f"v2/agents/{agent.slug}/versions/{target['version']}/draft-executions"
        else:
            body["agent_version"] = target["version"]
            path = f"v2/agents/{agent.slug}/executions"
        # Same key + same body = the run that already started (safe to retry after a network error).
        return client.post("m4ai", path, json_body=body, headers={"Idempotency-Key": key})

    key = str(uuid.uuid4())
    try:
        data = send(key)
    except ApiError as error:
        if error.code != "REFRESH_TOKEN_INVALID_V2":
            raise
        client.login()  # the refresh token was used up: new login, new key, once more
        data = send(key + "-retry")
    return Execution(
        execution_id=str(data["execution_id"]),
        session_id=str(data.get("session_id") or ""),
        version=(data.get("target") or {}).get("version") or target["version"],
        raw=data,
    )


def send_input(client: C64AIClient, execution_id: str, content: str) -> None:
    """Answers an agent that asked a question (status WAITING_FOR_INPUT). The execution continues."""
    client.post(
        "m4ai",
        f"v2/executions/{execution_id}/input",
        json_body={"content": content, "content_type": "text/plain"},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )


def cancel(client: C64AIClient, execution_id: str) -> None:
    client.post("m4ai", f"v2/executions/{execution_id}/cancel", timeout=15)


# ---------------------------------------------------------------------------------------------
# Observe: snapshot, event log, SSE stream
# ---------------------------------------------------------------------------------------------

def get_execution(client: C64AIClient, execution_id: str) -> dict:
    """Canonical state: status, last_sequence, transcript, messages, target, safe_error_category."""
    return client.get("m4ai", f"v2/executions/{execution_id}")


def list_events(client: C64AIClient, execution_id: str, after_sequence: int = 0, limit: int = 500) -> dict:
    """One page of the event log: {events, next_after_sequence, has_more, status}."""
    try:
        return client.get(
            "m4ai", f"v2/executions/{execution_id}/events", params={"after_sequence": after_sequence, "limit": limit}
        )
    except ApiError as error:
        if error.status == 410:
            raise CursorExpired("The execution's event history has expired.", 410) from error
        raise


def list_tool_calls(client: C64AIClient, execution_id: str) -> list[dict]:
    """Every tool call: [{tool_call_id, tool_name, display_name, status, ...}]."""
    data = client.get("m4ai", f"v2/executions/{execution_id}/tool-calls", params={"limit": 500})
    return list((data or {}).get("tool_calls") or [])


def download_artifact(client: C64AIClient, execution_id: str, artifact_id: str) -> bytes:
    """An artifact of the execution (e.g. a stored tool result: the JSON rows a graph query returned)."""
    return client.request("GET", "m4ai", f"v2/executions/{execution_id}/artifacts/{artifact_id}",
                          headers={"Accept": "*/*"}).content


def stream_events(client: C64AIClient, execution_id: str, after_sequence: int, *, read_timeout: float = 10) -> Iterator[dict]:
    """ONE lease of the SSE stream (the stack closes it after about 60 s). Reconnect from your cursor.
    Ends quietly when the stream goes silent for `read_timeout` seconds (gateways may buffer SSE)."""
    response = client.request(
        "GET", "m4ai", f"v2/executions/{execution_id}/stream", params={"after_sequence": after_sequence},
        headers={"Accept": "text/event-stream"}, stream=True, timeout=(15, read_timeout),
    )
    name, data = None, []
    try:
        for line in response.iter_lines(decode_unicode=True):
            if line is None or line.startswith(":"):  # ":" = heartbeat comment
                continue
            if line:
                key, _, value = line.partition(":")
                value = value[1:] if value.startswith(" ") else value
                if key == "event":
                    name = value
                elif key == "data":
                    data.append(value)
                continue
            payload, event_name, name, data = "\n".join(data), name, None, []  # blank line = end of frame
            if event_name == "observation.reconnecting":
                return
            if event_name == "observation.error":
                raise CursorExpired("The stream asked for a resync from the snapshot.", 410)
            try:
                event = json.loads(payload) if payload else None
            except ValueError:
                continue
            if isinstance(event, dict) and isinstance(event.get("sequence"), int):
                yield event
    except requests.RequestException:
        return  # read timeout / dropped connection: the caller catches up from the event log
    finally:
        response.close()


def follow(
    client: C64AIClient, execution_id: str, *, after_sequence: int = 0, poll_seconds: float = 2.0,
    timeout_seconds: float = 20 * 60, use_stream: bool = False, resumed: bool = False,
) -> Iterator[dict]:
    """Yields every event of the execution in order until the turn ends (finished or WAITING_FOR_INPUT).

    use_stream=False: polls the event log every `poll_seconds` (simple and reliable).
    use_stream=True:  follows the SSE stream and reads the log whenever the stream is quiet.
    resumed=True:     you just answered with send_input(): the status still reads WAITING_FOR_INPUT
                      until the stack logs `execution.input_provided`, so don't stop on it before that.
    """
    cursor, status = after_sequence, None
    deadline = time.time() + timeout_seconds
    seen_lifecycle = not resumed

    def accept(event: dict) -> bool:
        nonlocal cursor, status, seen_lifecycle
        seq = event.get("sequence")
        if not isinstance(seq, int) or seq <= cursor:
            return False
        cursor = seq
        if event.get("event_type") in STATUS_OF_EVENT and not event.get("origin_execution_id"):
            status = STATUS_OF_EVENT[event["event_type"]]
            seen_lifecycle = True
        return True

    def from_page(page_status: str | None) -> str | None:
        if page_status == WAITING and not seen_lifecycle:
            return status  # the stale WAITING_FOR_INPUT from before our answer
        return page_status or status

    while True:
        if use_stream:
            try:
                for event in stream_events(client, execution_id, cursor, read_timeout=max(poll_seconds * 3, 5)):
                    if accept(event):
                        yield event
                    if ends_turn(status):
                        break
            except CursorExpired:
                pass  # the log read below resyncs
        try:
            while True:  # catch up with the event log
                page = list_events(client, execution_id, cursor)
                for event in page.get("events") or []:
                    if accept(event):
                        yield event
                status = from_page(page.get("status"))
                if not page.get("has_more") or not page.get("events"):
                    break
        except CursorExpired:
            snapshot = get_execution(client, execution_id)
            cursor = int(snapshot.get("last_sequence") or cursor)
            status = from_page(snapshot.get("status"))
        if ends_turn(status):
            return
        if time.time() > deadline:
            raise ApiError(f"The agent did not finish within {timeout_seconds / 60:.0f} minutes (status {status}).")
        time.sleep(poll_seconds if not use_stream else 0.5)


def answer_of(snapshot: dict, exclude_message_ids: set | None = None) -> str | None:
    """The agent's answer: its assistant messages in order. `transcript` (ordered by first_sequence) is
    canonical; `messages` is NOT ordered and only the fallback."""
    exclude = exclude_message_ids or set()
    entries = [
        e for e in snapshot.get("transcript") or []
        if isinstance(e, dict) and e.get("kind") == "message" and e.get("role") == "assistant"
        and e.get("content") and e.get("entry_id") not in exclude
    ]
    if entries:
        entries.sort(key=lambda e: e.get("first_sequence") if isinstance(e.get("first_sequence"), int) else 10**12)
        return "\n\n".join(e["content"] for e in entries)
    parts = [m["content"] for m in snapshot.get("messages") or []
             if m.get("role") == "assistant" and m.get("content") and m.get("message_id") not in exclude]
    return "\n\n".join(parts) if parts else None


def message_ids(snapshot: dict) -> set:
    """Ids of the messages already in a snapshot (exclude them from the answer after send_input)."""
    ids = {m.get("message_id") for m in snapshot.get("messages") or []}
    ids |= {e.get("entry_id") for e in snapshot.get("transcript") or []}
    return {i for i in ids if i}


# ---------------------------------------------------------------------------------------------
# Convenience: one call from question to answer
# ---------------------------------------------------------------------------------------------

@dataclass
class AgentResult:
    execution_id: str
    session_id: str
    status: str
    answer: str | None
    artifacts: list[dict]  # stored tool results: [{artifact_id, media_type, size_bytes, tool}]
    events: list[dict]
    snapshot: dict

    @property
    def waiting_for_input(self) -> bool:
        return self.status == WAITING


def run_agent(
    client: C64AIClient, agent: Agent, prompt: str, *, session_id: str | None = None,
    on_event: Callable[[dict], None] | None = None, use_stream: bool = False,
) -> AgentResult:
    """start_execution + follow + get_execution. Pass the result's session_id to ask a follow-up."""
    execution = start_execution(client, agent, prompt, session_id=session_id)
    return finish(client, execution.execution_id, execution.session_id, on_event=on_event, use_stream=use_stream)


def finish(
    client: C64AIClient, execution_id: str, session_id: str, *, after_sequence: int = 0,
    exclude_message_ids: set | None = None, on_event: Callable[[dict], None] | None = None,
    use_stream: bool = False,
) -> AgentResult:
    """Follows an execution until the turn ends and collects answer + artifacts."""
    events = []
    resumed = after_sequence > 0  # continuing an execution after send_input()
    for event in follow(client, execution_id, after_sequence=after_sequence, use_stream=use_stream, resumed=resumed):
        events.append(event)
        if on_event:
            on_event(event)
    snapshot = get_execution(client, execution_id)
    return AgentResult(
        execution_id=execution_id,
        session_id=snapshot.get("session_id") or session_id,
        status=snapshot.get("status") or "",
        answer=answer_of(snapshot, exclude_message_ids),
        artifacts=artifacts_of(snapshot, events),
        events=events,
        snapshot=snapshot,
    )


def artifacts_of(snapshot: dict, events: list[dict]) -> list[dict]:
    """The execution's artifacts: [{artifact_id, media_type, size_bytes, tool, ...}].
    On DCH 4 these are the stored results of tool calls (e.g. the rows a graph query returned), so you can
    see exactly which data the agent based its answer on. Download one with download_artifact()."""
    tool_of = {}
    for event in events:  # tool.call.completed names the artifact that holds its result
        payload = event.get("payload") or {}
        if event.get("event_type", "").startswith("tool.call.") and payload.get("artifact_id"):
            tool_of[payload["artifact_id"]] = (event.get("tool_presentation") or {}).get("display_name")
    listed = list(snapshot.get("artifacts") or [])
    if not listed:  # older stacks: only the events know them (the id is in `entity_id`)
        listed = [{"artifact_id": (e.get("payload") or {}).get("artifact_id") or (e.get("payload") or {}).get("entity_id")}
                  for e in events if e.get("event_type") == "artifact.created"]
    return [{**a, "tool": tool_of.get(a.get("artifact_id"))} for a in listed if a.get("artifact_id")]
