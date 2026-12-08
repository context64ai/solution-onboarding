"""M4AI Analysis Engine: a sandboxed coding analyst. Give it files and a task; it works on them
(bash, Python with pandas/matplotlib, read/write files; NO network) and returns an answer plus the files
it made (reports, charts, tables).

    profiles = list_profiles(client)                       GET  /m4ai/api/v2/analysis-engine-profiles/page
    file_id = upload_file(client, "data.csv", data)        POST /m4ai/api/v2/analysis-engine-files   (multipart)
    input_set_id = seal_inputs(client, profile, task, [file_id], {"data.csv": "what it holds"})
                                                           POST /m4ai/api/v2/analysis-engine-inputs
    run = start_run(client, profile, input_set_id)         POST /m4ai/api/v2/analysis-engine-runs     (202)
    for event in follow(client, run["run_id"]): ...        GET  /m4ai/api/v2/analysis-engine-runs/{id}/events
    snapshot = get_run(client, run["run_id"])              GET  /m4ai/api/v2/analysis-engine-runs/{id}
    data = download_artifact(client, run_id, artifact_id)  GET  .../analysis-engine-runs/{id}/artifacts/{aid}/content

A **profile** (engine revision, model, CPU/memory/time limits) is created in the DCH UI.
A **session** is the engine's workspace + conversation: pass `session_id` to ask a follow-up; the
follow-up's input set lists ALL files of the session again (EngineSession does that for you).
"""

from __future__ import annotations

import mimetypes
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Optional

from c64ai.client import ApiError, C64AIClient

TERMINAL = {"SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED"}
MAX_INSTRUCTIONS = 100_000
RESERVED_NAMES = {"request.json", "instructions.md", "readme.md", "manifest.json"}  # the engine's own files
# After these errors the session can not continue: start a fresh one.
SESSION_GONE = {"SESSION_NOT_RESUMABLE_V2", "SESSION_NOT_FOUND_V2", "SESSION_PIN_MISMATCH_V2", "SESSION_DELETING_V2"}
# Appended to every task, so the deliverables are easy to tell apart from the inputs.
OUTPUTS_HINT = (
    "\n\nWrite every file you create for the user (reports, charts, tables) to /workspace/outputs/. "
    "Answer in markdown."
)


@dataclass
class Profile:
    profile_id: str
    title: str
    version: int  # use the LATEST version: an engine upgrade retires old ones
    engine_id: str
    model: str
    limits: str
    raw: dict = field(default_factory=dict, repr=False)


def _profile(item: dict) -> Profile:
    model = item.get("model") or {}
    limits = []
    if item.get("cpu_count"):
        limits.append(f"{item['cpu_count']} CPU")
    if item.get("memory_mib"):
        limits.append(f"{item['memory_mib']} MiB")
    if item.get("deadline_seconds"):
        limits.append(f"{int(item['deadline_seconds']) // 60} min")
    return Profile(
        profile_id=str(item.get("profile_id", "")),
        title=item.get("title") or str(item.get("profile_id", "")),
        version=int(item.get("latest_version") or item.get("version") or 1),
        engine_id=item.get("engine_id") or "",
        model=model.get("title") or model.get("model_id") or item.get("model_protocol") or "",
        limits=", ".join(limits),
        raw=item,
    )


# ---------------------------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------------------------

def list_engines(client: C64AIClient) -> list[dict]:
    """[{engine_id, engine_revision, runtime_image_bound}]. No bound image = runs fail (IMAGE_UNBOUND_V2)."""
    data = client.get("m4ai", "v2/analysis-engines")
    return data if isinstance(data, list) else list((data or {}).get("items") or [])


def list_profiles(client: C64AIClient) -> list[Profile]:
    items = client.pages("m4ai", "v2/analysis-engine-profiles/page", size=100, params={"lifecycle_state": "active"})
    return [_profile(item) for item in items]


# ---------------------------------------------------------------------------------------------
# One run: upload -> seal -> start -> follow -> result
# ---------------------------------------------------------------------------------------------

def safe_name(name: str) -> str:
    """A flat file name the engine accepts (no folders, not one of its reserved names)."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(c if c.isprintable() and c not in ':"<>|?*' else "_" for c in base).strip() or "file"
    if cleaned.lower() in RESERVED_NAMES:
        cleaned = f"input-{cleaned}"
    return cleaned[:255]


def upload_file(client: C64AIClient, name: str, data: bytes, media_type: str | None = None) -> str:
    """Uploads ONE file and returns its file_id."""
    name = safe_name(name)
    media_type = media_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
    result = client.post("m4ai", "v2/analysis-engine-files", files={"file": (name, data, media_type)}, timeout=300)
    return result["file_id"]


def seal_inputs(
    client: C64AIClient, profile: Profile, instructions: str, file_ids: list[str],
    descriptions: dict[str, str] | None = None,
) -> str:
    """Seals the run's input: the task + the files. `descriptions` are keyed by FILE NAME and tell the
    engine what each file holds - good descriptions give much better results. Returns the input_set_id."""
    body = {
        "profile_id": profile.profile_id,
        "profile_version": profile.version,
        "instructions": instructions[:MAX_INSTRUCTIONS],
        "file_ids": list(dict.fromkeys(file_ids)),
    }
    if descriptions:
        body["dataset_descriptions"] = descriptions
    return client.post("m4ai", "v2/analysis-engine-inputs", json_body=body)["input_set_id"]


def start_run(
    client: C64AIClient, profile: Profile, input_set_id: str, *, session_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Starts the run (HTTP 202): {run_id, analysis_engine_session_id, status}. session_id=None = new session."""
    body = {
        "profile_id": profile.profile_id,
        "profile_version": profile.version,
        "input_set_id": input_set_id,
        "analysis_engine_session_id": session_id,
    }
    return client.post("m4ai", "v2/analysis-engine-runs", json_body=body,
                       headers={"Idempotency-Key": idempotency_key or str(uuid.uuid4())})


def get_run(client: C64AIClient, run_id: str) -> dict:
    """Snapshot: status, answer, artifacts [{artifact_id, path, media_type, byte_length}], usage, error_code."""
    return client.get("m4ai", f"v2/analysis-engine-runs/{run_id}")


def list_events(client: C64AIClient, run_id: str, after_sequence: int = 0, limit: int = 500) -> dict:
    """One page of the run's event log: {items: [{sequence, kind, created_at, payload}], has_more, status}."""
    return client.get("m4ai", f"v2/analysis-engine-runs/{run_id}/events",
                      params={"after_sequence": after_sequence, "limit": limit})


def follow(client: C64AIClient, run_id: str, *, poll_seconds: float = 2.0,
           timeout_seconds: float = 30 * 60) -> Iterator[dict]:
    """Yields every event of the run in order until the run is finished. Polls the log + snapshot."""
    cursor, deadline = 0, time.time() + timeout_seconds

    def drain() -> Iterator[dict]:
        nonlocal cursor
        while True:
            page = list_events(client, run_id, cursor)
            items = page.get("items") or []
            for event in items:
                seq = event.get("sequence")
                if isinstance(seq, int) and seq <= cursor:
                    continue
                if isinstance(seq, int):
                    cursor = seq
                yield event
            if not page.get("has_more") or not items:
                return

    while True:
        yield from drain()
        if get_run(client, run_id).get("status") in TERMINAL:
            yield from drain()  # anything logged after the last read
            return
        if time.time() > deadline:
            raise ApiError(f"The analysis did not finish within {timeout_seconds / 60:.0f} minutes.")
        time.sleep(poll_seconds)


def cancel_run(client: C64AIClient, run_id: str) -> None:
    client.post("m4ai", f"v2/analysis-engine-runs/{run_id}/cancel", timeout=15)


def download_artifact(client: C64AIClient, run_id: str, artifact_id: str) -> bytes:
    return client.request("GET", "m4ai", f"v2/analysis-engine-runs/{run_id}/artifacts/{artifact_id}/content",
                          headers={"Accept": "*/*"}).content


def get_session(client: C64AIClient, session_id: str) -> Optional[dict]:
    try:
        return client.get("m4ai", f"v2/analysis-engines/sessions/{session_id}")
    except ApiError as error:
        if error.status == 404:
            return None
        raise


def delete_session(client: C64AIClient, session_id: str) -> None:
    """Frees the workspace when the conversation is over."""
    client.request("DELETE", "m4ai", f"v2/analysis-engines/sessions/{session_id}", timeout=30)


def clean_answer(answer: str | None) -> str | None:
    """Removes the engine's internal <deliver-assets> block from the answer."""
    if not answer:
        return answer
    return re.sub(r"<deliver-assets>.*?</deliver-assets>", "", answer, flags=re.S).strip()


# ---------------------------------------------------------------------------------------------
# Convenience: a conversation with the engine
# ---------------------------------------------------------------------------------------------

@dataclass
class RunResult:
    run_id: str
    session_id: str | None
    status: str
    answer: str | None
    artifacts: list[dict]  # the WHOLE workspace (inputs too)
    usage: dict | None
    error_code: str | None
    events: list[dict]
    snapshot: dict

    @property
    def outputs(self) -> list[dict]:
        """Only the deliverables (files under outputs/)."""
        return [a for a in self.artifacts if str(a.get("path", "")).startswith("outputs/")]


class EngineSession:
    """One workspace, many questions:

        session = EngineSession(client, profile)
        session.add_file("requirements.csv", data, "One row per requirement")
        first = session.ask("Which requirements have no test case?")
        second = session.ask("Now chart it per category.")      # same workspace, same files
    """

    def __init__(self, client: C64AIClient, profile: Profile):
        self.client = client
        self.profile = profile
        self.session_id: str | None = None
        self.file_ids: dict[str, str] = {}  # name -> file_id, every file of the session
        self.descriptions: dict[str, str] = {}

    def add_file(self, name: str, data: bytes, description: str | None = None, media_type: str | None = None) -> str:
        name = safe_name(name)
        self.file_ids[name] = upload_file(self.client, name, data, media_type)
        if description:
            self.descriptions[name] = description
        return self.file_ids[name]

    def ask(self, instructions: str, *, on_event: Callable[[dict], None] | None = None) -> RunResult:
        input_set_id = seal_inputs(self.client, self.profile, instructions + OUTPUTS_HINT,
                                   list(self.file_ids.values()), self.descriptions)
        try:
            started = start_run(self.client, self.profile, input_set_id, session_id=self.session_id)
        except ApiError as error:
            if not (self.session_id and error.code in SESSION_GONE):
                raise
            self.session_id = None  # the old workspace is gone: start a fresh session with the same files
            started = start_run(self.client, self.profile, input_set_id, session_id=None)
        run_id = started["run_id"]
        self.session_id = started.get("analysis_engine_session_id") or self.session_id
        events = []
        for event in follow(self.client, run_id):
            events.append(event)
            if on_event:
                on_event(event)
        snapshot = get_run(self.client, run_id)
        self.session_id = snapshot.get("analysis_engine_session_id") or self.session_id
        return RunResult(
            run_id=run_id,
            session_id=self.session_id,
            status=snapshot.get("status") or "",
            answer=clean_answer(snapshot.get("answer")),
            artifacts=list(snapshot.get("artifacts") or []),
            usage=snapshot.get("usage"),
            error_code=snapshot.get("error_code"),
            events=events,
            snapshot=snapshot,
        )

    def save_outputs(self, result: RunResult, folder: Path) -> list[Path]:
        """Downloads the deliverables (outputs/...) into `folder`."""
        saved = []
        for artifact in result.outputs:
            target = folder / str(artifact["path"])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(download_artifact(self.client, result.run_id, artifact["artifact_id"]))
            saved.append(target)
        return saved
