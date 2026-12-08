"""OFFLINE MOCK of a DCH stack (C64AI_MOCK=1), so you can try every sample without a DCH.

It speaks the same wire format as the real services (Keycloak token endpoint, Linked Data functions,
M4AI v2 agents with sequenced events + SSE, Analysis Engine runs), so the samples run exactly the
same code paths. The "intelligence" is canned: answers are computed from ../sample-data/*.csv.
Events appear over time like on a real stack; C64AI_MOCK_SPEED=0.1 makes everything 10x faster.

Instruction switches for the Analysis Engine: `[mock:fail]` ends the run FAILED.
A one-word agent prompt makes the agent ask a question back (WAITING_FOR_INPUT).
"""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Optional
from urllib.parse import parse_qs, urlparse

import requests
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict

from c64ai.config import REPO_ROOT

_LOCK = threading.Lock()
TERMINAL = {"SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED"}


def _speed() -> float:
    try:
        return max(float(os.environ.get("C64AI_MOCK_SPEED", "1")), 0.001)
    except ValueError:
        return 1.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# =============================================================================================
# Sample data and the "analysis" the mock can do
# =============================================================================================

def _read_csv(name: str) -> list[dict]:
    path = REPO_ROOT / "sample-data" / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _rows_from(data: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8", errors="replace"))))


def coverage(requirements: list[dict], test_cases: list[dict], steps: list[dict] | None = None) -> list[dict]:
    """One row per requirement: its test cases and a coverage status
    (UNCOVERED: no test case · FAILING: a test failed · NOT_VERIFIED: tests never passed · VERIFIED)."""
    rows = []
    for r in requirements:
        tests = [t for t in test_cases if t.get("requirement_id") == r.get("requirement_id")]
        statuses = [t.get("status") for t in tests]
        if not tests:
            state = "UNCOVERED"
        elif "FAILED" in statuses:
            state = "FAILING"
        elif all(s == "PASSED" for s in statuses):
            state = "VERIFIED"
        else:
            state = "NOT_VERIFIED"
        rows.append({
            "requirement_id": r.get("requirement_id"),
            "title": r.get("title"),
            "category": r.get("category"),
            "priority": r.get("priority"),
            "status": r.get("status"),
            "test_cases": len(tests),
            "passed": statuses.count("PASSED"),
            "failed": statuses.count("FAILED"),
            "not_executed": len(tests) - statuses.count("PASSED") - statuses.count("FAILED"),
            "coverage_status": state,
        })
    return rows


def _failed_steps(test_cases: list[dict], steps: list[dict], requirements: list[dict]) -> list[dict]:
    tc = {t["test_case_id"]: t for t in test_cases}
    req = {r["requirement_id"]: r for r in requirements}
    out = []
    for s in steps:
        if s.get("status") not in ("FAILED", "BLOCKED"):
            continue
        t = tc.get(s.get("test_case_id"), {})
        r = req.get(t.get("requirement_id"), {})
        out.append({
            "requirement_id": r.get("requirement_id"), "priority": r.get("priority"),
            "test_case_id": t.get("test_case_id"), "test_case": t.get("title"), "step_id": s.get("step_id"),
            "step_status": s.get("status"), "expected_result": s.get("expected_result"),
            "actual_result": s.get("actual_result"),
        })
    return out


def _coverage_markdown(rows: list[dict], failed: list[dict]) -> str:
    total = len(rows)
    by = {k: [r for r in rows if r["coverage_status"] == k] for k in ("VERIFIED", "FAILING", "NOT_VERIFIED", "UNCOVERED")}
    covered = total - len(by["UNCOVERED"])
    must_uncovered = [r for r in by["UNCOVERED"] if r["priority"] == "MUST"]
    lines = [
        f"**{covered} of {total} requirements ({covered * 100 // max(total, 1)} %) have at least one test case**, "
        f"but only **{len(by['VERIFIED'])} are verified** (all their tests passed).",
        "",
        f"**Not covered ({len(by['UNCOVERED'])})**, {len(must_uncovered)} of them MUST:",
    ]
    lines += [f"- {r['requirement_id']} {r['title']} ({r['priority']})" for r in by["UNCOVERED"]]
    lines += ["", f"**Failing ({len(by['FAILING'])})**:"]
    for r in by["FAILING"]:
        why = next((f for f in failed if f["requirement_id"] == r["requirement_id"] and f["step_status"] == "FAILED"), None)
        detail = f": {why['test_case_id']} expected “{why['expected_result']}”, got “{why['actual_result']}”" if why else ""
        lines.append(f"- {r['requirement_id']} {r['title']} ({r['priority']}){detail}")
    lines += ["", f"**Covered but never verified ({len(by['NOT_VERIFIED'])})**:"]
    lines += [f"- {r['requirement_id']} {r['title']}: test blocked or not run" for r in by["NOT_VERIFIED"]]
    return "\n".join(lines)


def _bar_svg(counts: dict[str, int], title: str) -> str:
    """A small, dependency-free SVG bar chart."""
    colours = {"VERIFIED": "#2e9d5b", "FAILING": "#d64545", "NOT_VERIFIED": "#e0a030", "UNCOVERED": "#8a8f98"}
    width, bar, gap, top = 520, 34, 14, 36
    height = top + len(counts) * (bar + gap)
    biggest = max(counts.values() or [1])
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{title}">',
             f'<text x="0" y="20" font-size="15" font-weight="600" fill="#1f2933">{title}</text>']
    for i, (label, value) in enumerate(counts.items()):
        y = top + i * (bar + gap)
        w = int((width - 230) * value / biggest) if biggest else 0
        parts.append(f'<text x="0" y="{y + 22}" font-size="13" fill="#52606d">{label}</text>')
        parts.append(f'<rect x="150" y="{y}" width="{max(w, 2)}" height="{bar}" rx="4" fill="{colours.get(label, "#3b6fd8")}"/>')
        parts.append(f'<text x="{158 + w}" y="{y + 22}" font-size="13" font-weight="600" fill="#1f2933">{value}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def _table_html(rows: list[dict], columns: list[str], limit: int = 40) -> str:
    head = "".join(f"<th>{c}</th>" for c in columns)
    body = []
    for r in rows[:limit]:
        cells = []
        for c in columns:
            value = r.get(c, "")
            cls = f' class="status-{str(value).lower()}"' if c in ("coverage_status", "status") else ""
            cells.append(f"<td{cls}>{value}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def analyse(files: dict[str, bytes], instructions: str, turn: int) -> tuple[str, dict[str, bytes]]:
    """The mock engine's "work": (answer markdown, {output path: bytes})."""
    requirements = _rows_from(files["requirements.csv"]) if "requirements.csv" in files else []
    test_cases = _rows_from(files["test_cases.csv"]) if "test_cases.csv" in files else []
    steps = _rows_from(files["test_steps.csv"]) if "test_steps.csv" in files else []
    records: list[dict] = []
    for name, data in files.items():
        if name.endswith(".json"):
            try:
                parsed = json.loads(data)
                records = parsed if isinstance(parsed, list) else []
            except ValueError:
                pass
    template = next((data.decode("utf-8", "replace") for name, data in files.items() if name.endswith(".html")), None)

    if requirements:
        rows = coverage(requirements, test_cases, steps)
        failed = _failed_steps(test_cases, steps, requirements)
    elif records and isinstance(records[0], dict) and "coverage_status" in records[0]:
        rows, failed = records, []
    else:
        rows, failed = [], []

    outputs: dict[str, bytes] = {}
    prefix = f"_Mock analysis, turn {turn} of this session._\n\n" if turn > 1 else ""
    if rows:
        body = _coverage_markdown(rows, failed)
        counts = {k: sum(1 for r in rows if r.get("coverage_status") == k)
                  for k in ("VERIFIED", "FAILING", "NOT_VERIFIED", "UNCOVERED")}
        csv_buffer = io.StringIO()
        writer = csv.DictWriter(csv_buffer, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
        outputs["outputs/coverage.csv"] = csv_buffer.getvalue().encode()
        outputs["outputs/coverage-by-status.svg"] = _bar_svg(counts, "Requirements by coverage status").encode()
    elif records:
        columns = list(records[0].keys()) if isinstance(records[0], dict) else ["value"]
        body = (f"The file holds **{len(records)} records** with the columns {', '.join(f'`{c}`' for c in columns)}.\n\n"
                "First record:\n\n```json\n" + json.dumps(records[0], indent=2, ensure_ascii=False)[:800] + "\n```")
        counts = {}
    else:
        listing = "\n".join(f"- **{n}**: {len(d)} bytes" for n, d in sorted(files.items()))
        body = f"I read {len(files)} file(s):\n\n{listing}"
        counts = {}

    if template:
        outputs["outputs/report.html"] = _fill_template(template, rows, failed, counts, instructions).encode()
        answer = prefix + "I filled **report-template.html** with the data and wrote `outputs/report.html`.\n\n" + body
    else:
        answer = prefix + body
    outputs["outputs/summary.md"] = ("# Summary\n\n" + answer + "\n").encode()
    return answer, outputs


def _fill_template(template: str, rows: list[dict], failed: list[dict], counts: dict, instructions: str) -> str:
    total = len(rows)
    covered = total - counts.get("UNCOVERED", 0)
    must_uncovered = [r for r in rows if r.get("coverage_status") == "UNCOVERED" and r.get("priority") == "MUST"]
    kpis = [
        (f"{covered * 100 // max(total, 1)} %", "Requirements with a test case", ""),
        (str(counts.get("VERIFIED", 0)), "Verified requirements", ""),
        (str(counts.get("FAILING", 0)), "Requirements with failing tests", "bad"),
        (str(len(must_uncovered)), "MUST requirements without tests", "bad"),
    ]
    findings = [f"<li><strong>{r['requirement_id']}</strong> {r['title']} has no test case ({r['priority']}).</li>"
                for r in rows if r.get("coverage_status") == "UNCOVERED"]
    findings += [f"<li><strong>{f['test_case_id']}</strong> ({f['requirement_id']}): expected {f['expected_result']}, "
                 f"got {f['actual_result']}.</li>" for f in failed if f["step_status"] == "FAILED"]
    slots = {
        "title": "Test coverage report",
        "subtitle": "EV wallbox · requirements, test cases and test steps",
        "kpis": "\n".join(f'<div class="kpi {cls}"><span class="kpi-value">{v}</span>'
                          f'<span class="kpi-label">{label}</span></div>' for v, label, cls in kpis),
        "summary": (f"<p>{covered} of {total} requirements have at least one test case, but only "
                    f"{counts.get('VERIFIED', 0)} are verified. {len(must_uncovered)} MUST requirements have no test "
                    f"at all and {counts.get('FAILING', 0)} requirements have failing tests.</p>"
                    "<p><em>Generated by the offline mock engine.</em></p>"),
        "chart": _bar_svg(counts, "Requirements by coverage status") if counts else "",
        "findings": "<ul>" + "\n".join(findings) + "</ul>",
        "table": _table_html(rows, ["requirement_id", "title", "priority", "test_cases", "passed", "failed",
                                    "coverage_status"]) if rows else "",
        "footer": f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC from the uploaded data files.",
    }
    return re.sub(r"<!--\s*SLOT:(\w+).*?-->", lambda m: slots.get(m.group(1), ""), template, flags=re.S)


# =============================================================================================
# State
# =============================================================================================

@dataclass
class _Timeline:
    events: list[dict] = field(default_factory=list)
    ready: list[float] = field(default_factory=list)

    def add(self, event: dict, delay: float) -> None:
        last = self.ready[-1] if self.ready else time.monotonic()
        self.ready.append(max(last, time.monotonic()) + delay * _speed())
        self.events.append(event)

    def visible(self) -> list[dict]:
        now = time.monotonic()
        return [e for e, at in zip(self.events, self.ready) if at <= now]

    def cut_future(self) -> None:
        now = time.monotonic()
        keep = [(e, at) for e, at in zip(self.events, self.ready) if at <= now]
        self.events, self.ready = [e for e, _ in keep], [at for _, at in keep]


@dataclass
class _Execution(_Timeline):
    execution_id: str = ""
    session_id: str = ""
    agent_slug: str = ""
    version: int = 1
    question: str = ""
    draft: bool = False
    artifacts: dict[str, tuple[str, bytes]] = field(default_factory=dict)  # id -> (name, bytes)
    tool_names: dict[str, str] = field(default_factory=dict)  # tool call id -> technical tool name


@dataclass
class _Run(_Timeline):
    run_id: str = ""
    session_id: str = ""
    profile_id: str = ""
    profile_version: int = 1
    input_set_id: str = ""
    answer: str = ""
    files: dict[str, bytes] = field(default_factory=dict)
    outputs: dict[str, bytes] = field(default_factory=dict)
    artifact_ids: dict[str, str] = field(default_factory=dict)
    error_code: Optional[str] = None
    turn: int = 1
    previous_run_id: Optional[str] = None
    created: str = field(default_factory=_now_iso)


TOKENS: set = set()
REFRESH: set = set()
EXECUTIONS: dict[str, _Execution] = {}
RUNS: dict[str, _Run] = {}
FILES: dict[str, dict] = {}
INPUTS: dict[str, dict] = {}
SESSIONS: dict[str, dict] = {}
IDEMPOTENT: dict[str, str] = {}

AGENTS = [
    {"agent_id": "a0000000-0000-4000-8000-000000000001", "slug": "test-coverage-assistant",
     "title": "Test coverage assistant",
     "description": "Answers questions about requirements, test cases and their coverage.",
     "versions": [{"version": 1, "revision": 1, "state": "PUBLISHED"}, {"version": 2, "revision": 1, "state": "PUBLISHED"},
                  {"version": 3, "revision": 4, "state": "DRAFT"}]},
    {"agent_id": "a0000000-0000-4000-8000-000000000002", "slug": "requirements-qa", "title": "Requirements Q&A",
     "description": "Looks up single requirements and their test cases.",
     "versions": [{"version": 1, "revision": 1, "state": "PUBLISHED"}]},
    {"agent_id": "a0000000-0000-4000-8000-000000000003", "slug": "release-readiness", "title": "Release readiness (draft)",
     "description": "Work in progress: judges whether a release can go out. Runs as a draft.",
     "versions": [{"version": 1, "revision": 2, "state": "DRAFT"}]},
]

PROFILES = [
    {"profile_id": "e0000000-0000-4000-8000-000000000001", "title": "Standard analysis", "version": 3,
     "latest_version": 3, "engine_id": "code-analysis", "engine_revision": "code-analysis/0.7.4",
     "model_protocol": "openai-compatible-chat", "model": {"title": "mock-model", "model_id": "mock"},
     "cpu_count": 1, "memory_mib": 2048, "deadline_seconds": 1800, "lifecycle_state": "active"},
    {"profile_id": "e0000000-0000-4000-8000-000000000002", "title": "Large datasets", "version": 1,
     "latest_version": 1, "engine_id": "code-analysis", "engine_revision": "code-analysis/0.7.4",
     "model_protocol": "openai-compatible-chat", "model": {"title": "mock-model-large", "model_id": "mock-large"},
     "cpu_count": 4, "memory_mib": 8192, "deadline_seconds": 3600, "lifecycle_state": "active"},
]

# Functions as the Linked Data API v2 lists them (DCH 4 lists no query/parameters; the detail has them).
FUNCTIONS = [
    {"id": "f0000000-0000-4000-8000-000000000001", "slug": "requirement-coverage", "title": "Requirement coverage",
     "description": "Every requirement with its number of test cases and a coverage status.",
     "parameters": [],
     "query": "MATCH (r:Requirement)\nOPTIONAL MATCH (t:TestCase)-[:VERIFIES]->(r)\n"
              "WITH r, collect(t.status) AS statuses\nRETURN r.requirement_id AS requirement_id, r.title AS title,\n"
              "  r.priority AS priority, size(statuses) AS test_cases,\n"
              "  CASE WHEN size(statuses) = 0 THEN 'UNCOVERED'\n"
              "       WHEN 'FAILED' IN statuses THEN 'FAILING'\n"
              "       WHEN all(s IN statuses WHERE s = 'PASSED') THEN 'VERIFIED'\n"
              "       ELSE 'NOT_VERIFIED' END AS coverage_status\nORDER BY requirement_id"},
    {"id": "f0000000-0000-4000-8000-000000000002", "slug": "uncovered-requirements", "title": "Uncovered requirements",
     "description": "Requirements without any test case, filtered by priority (MUST, SHOULD, COULD or ALL).",
     "parameters": ["priority"],
     "query": "MATCH (r:Requirement)\nWHERE NOT (:TestCase)-[:VERIFIES]->(r)\n"
              "  AND ($priority = 'ALL' OR r.priority = $priority)\n"
              "RETURN r.requirement_id AS requirement_id, r.title AS title, r.priority AS priority,\n"
              "  r.category AS category, r.owner_team AS owner_team\nORDER BY requirement_id"},
    {"id": "f0000000-0000-4000-8000-000000000003", "slug": "tests-for-requirement", "title": "Tests for a requirement",
     "description": "The test cases and steps that verify one requirement.",
     "parameters": ["requirement_id"],
     "query": "MATCH (t:TestCase)-[:VERIFIES]->(r:Requirement {requirement_id: $requirement_id})\n"
              "OPTIONAL MATCH (t)-[:HAS_STEP]->(s:TestStep)\n"
              "RETURN t.test_case_id AS test_case_id, t.title AS title, t.status AS status,\n"
              "  s.step_number AS step, s.action AS action, s.expected_result AS expected,\n"
              "  s.actual_result AS actual, s.status AS step_status\nORDER BY test_case_id, toInteger(step)"},
    {"id": "f0000000-0000-4000-8000-000000000004", "slug": "failed-test-steps", "title": "Failed and blocked test steps",
     "description": "Every failed or blocked test step with its test case and requirement.",
     "parameters": [],
     "query": "MATCH (r:Requirement)<-[:VERIFIES]-(t:TestCase)-[:HAS_STEP]->(s:TestStep)\n"
              "WHERE s.status IN ['FAILED', 'BLOCKED']\n"
              "RETURN r.requirement_id AS requirement_id, r.priority AS priority, t.test_case_id AS test_case_id,\n"
              "  t.title AS test_case, s.step_id AS step_id, s.status AS step_status,\n"
              "  s.expected_result AS expected_result, s.actual_result AS actual_result"},
]


def _data() -> tuple[list[dict], list[dict], list[dict]]:
    return _read_csv("requirements.csv"), _read_csv("test_cases.csv"), _read_csv("test_steps.csv")


def _run_function(slug: str, params: dict) -> Optional[list[dict]]:
    reqs, tcs, steps = _data()
    if slug == "requirement-coverage":
        return [{k: r[k] for k in ("requirement_id", "title", "priority", "test_cases", "coverage_status")}
                for r in coverage(reqs, tcs)]
    if slug == "uncovered-requirements":
        priority = str(params.get("priority") or "ALL").upper()
        return [{"requirement_id": r["requirement_id"], "title": r["title"], "priority": r["priority"],
                 "category": r["category"], "owner_team": r["owner_team"]}
                for r in reqs if not any(t["requirement_id"] == r["requirement_id"] for t in tcs)
                and priority in ("ALL", r["priority"])]
    if slug == "tests-for-requirement":
        rid = str(params.get("requirement_id") or "").upper()
        out = []
        for t in (t for t in tcs if t["requirement_id"] == rid):
            for s in (s for s in steps if s["test_case_id"] == t["test_case_id"]):
                out.append({"test_case_id": t["test_case_id"], "title": t["title"], "status": t["status"],
                            "step": s["step_number"], "action": s["action"], "expected": s["expected_result"],
                            "actual": s["actual_result"], "step_status": s["status"]})
        return out
    if slug == "failed-test-steps":
        return _failed_steps(tcs, steps, reqs)
    return None


# =============================================================================================
# Agents: plan an execution's events
# =============================================================================================

def _agent_event(ex: _Execution, event_type: str, payload: dict, delay: float, **extra: Any) -> None:
    event = {"schema_version": "2.0", "event_id": str(uuid.uuid4()), "sequence": len(ex.events) + 1,
             "event_type": event_type, "occurred_at": _now_iso(), "execution_id": ex.execution_id,
             "session_id": ex.session_id, "payload": {"payload_version": "2.0", **payload}, **extra}
    ex.add(event, delay)


def _fix_times(ex: _Execution) -> None:
    """occurred_at = when the event becomes visible (so durations in reports look real)."""
    offset = time.time() - time.monotonic()
    for event, at in zip(ex.events, ex.ready):
        event["occurred_at"] = datetime.fromtimestamp(at + offset, timezone.utc).isoformat().replace("+00:00", "Z")


def _agent_answer(question: str) -> tuple[str, list[tuple[str, str, list[dict]]]]:
    """(answer, [(tool display name, description, rows the tool returned)]) computed from the sample data."""
    reqs, tcs, steps = _data()
    rows = coverage(reqs, tcs)
    q = question.lower()
    match = re.search(r"req-\d{3}", q)
    if match:
        rid = match.group(0).upper()
        req = next((r for r in reqs if r["requirement_id"] == rid), None)
        found = _run_function("tests-for-requirement", {"requirement_id": rid}) or []
        tools = [("Query tables & summaries", "Query selected properties and grouped statistics, returned directly.",
                  [r for r in reqs if r["requirement_id"] == rid]),
                 ("Run function tests-for-requirement", f'requirement_id = "{rid}"', found)]
        if not req:
            return f"I could not find **{rid}** in the knowledge graph.", tools
        tests = [t for t in tcs if t["requirement_id"] == rid]
        lines = [f"**{rid} {req['title']}** ({req['priority']}, {req['category']}): {req['description']}", ""]
        if not tests:
            lines.append("⚠ This requirement has **no test case**: it is not covered.")
        for t in tests:
            lines.append(f"- **{t['test_case_id']}** {t['title']}: {t['status']}"
                         + (f" (last run {t['last_executed']})" if t["last_executed"] else " (never run)"))
            for s in steps:
                if s["test_case_id"] == t["test_case_id"] and s["status"] in ("FAILED", "BLOCKED"):
                    lines.append(f"  - step {s['step_number']} {s['status']}: expected “{s['expected_result']}”, "
                                 f"got “{s['actual_result']}”")
        return "\n".join(lines), tools
    tools = [("Query tables & summaries", "Query selected properties and grouped statistics, returned directly.",
              _run_function("requirement-coverage", {}) or [])]
    if "fail" in q or "block" in q or "risk" in q or "ready" in q:
        tools.append(("Run function failed-test-steps", "Every failed or blocked test step.",
                      _run_function("failed-test-steps", {}) or []))
    return _coverage_markdown(rows, _failed_steps(tcs, steps, reqs)), tools


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _model_call(ex: _Execution, index: int, context_tokens: int, delay: float, *, completion: int, tools: int,
                text: int, finish: str) -> tuple[dict, dict]:
    """The two context.assembled events of one model call: before (context size) and after (usage)."""
    manifest = {"manifest_id": str(uuid.uuid4()), "model_call_index": index, "input_tokens": context_tokens,
                "input_allowance": 200_000, "counting_method": "model-aware",
                "sources": [{"source_type": "compiled-agent", "count": 1}, {"source_type": "current-input", "count": 1}]
                + [{"source_type": "tool-result", "count": 1}] * (index - 1)}
    done = {**manifest, "model_activity": {"outcome": "SUCCEEDED", "usage_source": "provider_reported",
                                           "usage": {"prompt_tokens": context_tokens * 2, "completion_tokens": completion,
                                                     "total_tokens": context_tokens * 2 + completion},
                                           "finish_reason": finish, "text_characters": text, "tool_call_count": tools,
                                           "refused": False, "elapsed_ms": round(delay * 1000 * _speed(), 1),
                                           "started_at": _now_iso(), "finished_at": _now_iso()}}
    payload = {"entity_id": manifest["manifest_id"], "revision": 1, "status": None, "artifact_id": None}
    _agent_event(ex, "context.assembled", payload, 0.1, context_manifest=manifest)
    _agent_event(ex, "assistant.progress.updated", {"status": "Calling model"}, 0.05)
    return payload, done


def _plan_execution(ex: _Execution, question: str, *, resumed: bool = False) -> None:
    if not resumed:
        _agent_event(ex, "execution.queued", {"attempt": 1}, 0.8)
    _agent_event(ex, "execution.started", {"attempt": 1}, 0.4)
    _agent_event(ex, "agent.started", {"attempt": 1}, 0.05)
    if len(question.split()) == 1 and not resumed:  # one word: ask back
        payload, done = _model_call(ex, 1, 9000, 1.0, completion=60, tools=0, text=120, finish="stop")
        _agent_event(ex, "context.assembled", payload, 1.0, context_manifest=done)
        _agent_event(ex, "assistant.output.completed", {
            "message_id": str(uuid.uuid4()), "role": "assistant", "content_type": "text/plain",
            "content": f"Could you be more specific about “{question}”? For example: which requirement, "
                       "category or test status are you interested in?"}, 0.1)
        _agent_event(ex, "execution.waiting_for_input", {"attempt": 1}, 0.2)
        _fix_times(ex)
        return
    answer, tools = _agent_answer(question)
    calls = sum(1 for e in ex.events if e["event_type"] == "context.assembled") // 2  # earlier calls (resume)
    payload, done = _model_call(ex, calls + 1, 13000, 1.5, completion=250, tools=len(tools), text=0, finish="tool_calls")
    _agent_event(ex, "context.assembled", payload, 1.5, context_manifest=done)
    for index, (name, description, rows) in enumerate(tools):
        call_id, artifact_id = str(uuid.uuid4()), str(uuid.uuid4())
        presentation = {"tool_call_id": call_id, "display_name": name, "display_description": description,
                        "projection": None}
        ex.tool_names[call_id] = "m4ai.memory.graph.execute_cypher_rows" if index == 0 else "m4ai.functions.execute"
        _agent_event(ex, "tool.call.started", {"entity_id": call_id, "revision": 1, "status": "RUNNING",
                                               "artifact_id": None}, 0.2, tool_presentation=presentation)
        result = {"result": {"columns": list(rows[0].keys()) if rows else [], "rows": rows, "row_count": len(rows)}}
        ex.artifacts[artifact_id] = ("tool-result.json", json.dumps(result, ensure_ascii=False).encode())
        _agent_event(ex, "artifact.created", {"entity_id": artifact_id, "revision": 1, "status": None,
                                              "artifact_id": None}, 0.6)
        _agent_event(ex, "tool.call.completed", {"entity_id": call_id, "revision": 1, "status": "COMPLETED",
                                                 "artifact_id": artifact_id}, 0.05, tool_presentation=presentation)
        if index == 0 and ex.agent_slug == "test-coverage-assistant":
            parent = str(uuid.uuid4())
            _agent_event(ex, "subagent.started", {"entity_id": parent}, 0.2,
                         subagent={"target_alias": "test-analyst", "parent_tool_call_id": parent})
            _agent_event(ex, "subagent.completed", {"entity_id": parent}, 0.8,
                         subagent={"target_alias": "test-analyst", "parent_tool_call_id": parent})
    payload, done = _model_call(ex, calls + 2, 15000, 1.2, completion=len(answer) // 4, tools=0, text=len(answer), finish="stop")
    message_id = str(uuid.uuid4())
    for i in range(0, len(answer), 80):
        _agent_event(ex, "assistant.output.delta", {"message_id": message_id, "role": "assistant",
                                                    "content": answer[i:i + 80], "content_type": "text/plain"}, 0.05)
    _agent_event(ex, "context.assembled", payload, 0.1, context_manifest=done)
    _agent_event(ex, "assistant.output.completed", {"message_id": message_id, "role": "assistant", "content": answer,
                                                    "content_type": "text/plain"}, 0.05)
    _agent_event(ex, "agent.succeeded", {"attempt": 1}, 0.05)
    _agent_event(ex, "execution.succeeded", {"attempt": 1}, 0.05)
    _fix_times(ex)


def _execution_status(ex: _Execution) -> str:
    status = "ACCEPTED"
    names = {"accepted": "ACCEPTED", "queued": "QUEUED", "started": "RUNNING", "input_provided": "RUNNING",
             "waiting_for_input": "WAITING_FOR_INPUT", "cancel_requested": "CANCEL_REQUESTED",
             "succeeded": "SUCCEEDED", "failed": "FAILED", "timed_out": "TIMED_OUT", "cancelled": "CANCELLED"}
    for e in ex.visible():
        if e["event_type"].startswith("execution."):
            status = names.get(e["event_type"].split(".", 1)[1], status)
    return status


def _execution_snapshot(ex: _Execution) -> dict:
    visible = ex.visible()
    messages: dict[str, dict] = {}
    first: dict[str, int] = {}
    manifests: dict[str, dict] = {}
    tools: dict[str, dict] = {}
    for e in visible:
        p = e["payload"]
        if e["event_type"] in ("message.created", "assistant.output.completed"):
            messages[p["message_id"]] = {"message_id": p["message_id"], "role": p["role"], "content": p["content"]}
        elif e["event_type"] == "assistant.output.delta":
            current = messages.setdefault(p["message_id"], {"message_id": p["message_id"], "role": "assistant",
                                                            "content": ""})
            current["content"] += p["content"]
        elif e["event_type"] == "context.assembled":
            manifests[e["context_manifest"]["manifest_id"]] = e["context_manifest"]
        elif e["event_type"].startswith("tool.call."):
            tools[p["entity_id"]] = p
        if "message_id" in p:
            first.setdefault(p["message_id"], e["sequence"])
    status = _execution_status(ex)
    when = {e["event_type"]: e["occurred_at"] for e in visible}
    visible_ids = {e["payload"].get("entity_id") for e in visible if e["event_type"] == "artifact.created"}
    return {
        "schema_version": "2.0", "execution_id": ex.execution_id, "session_id": ex.session_id, "status": status,
        "target": {"type": "AGENT", "slug": ex.agent_slug, "version": ex.version,
                   "source_phase": "DRAFT" if ex.draft else "PUBLISHED"},
        "last_sequence": visible[-1]["sequence"] if visible else 0,
        "started_at": when.get("execution.started"),
        "finished_at": next((when[k] for k in when if k in ("execution.succeeded", "execution.failed",
                                                            "execution.cancelled", "execution.timed_out")), None),
        "messages": list(messages.values()),
        "transcript": [{"kind": "message", "entry_id": m["message_id"], "role": m["role"], "content": m["content"],
                        "first_sequence": first[m["message_id"]]} for m in messages.values()],
        "context_manifests": list(manifests.values()),
        "tools": list(tools.values()),
        "artifacts": [{"artifact_id": aid, "media_type": "application/json", "size_bytes": len(data),
                       "classification": "RESTRICTED"}
                      for aid, (_, data) in ex.artifacts.items() if aid in visible_ids],
        "plan": None, "subagents": [], "analyses": [],
        "safe_error_category": None,
    }


# =============================================================================================
# Analysis Engine: plan a run's events
# =============================================================================================

ENGINE_TOP_KIND = {"ACCEPTED": "accepted", "QUEUED": "queued", "RUNNING": "started", "SUCCEEDED": "succeeded",
                   "FAILED": "failed", "CANCELLED": "cancelled", "TIMED_OUT": "timed_out"}


def _engine_event(run: _Run, kind: str, payload: dict, delay: float) -> None:
    top = ENGINE_TOP_KIND.get(payload.get("status", ""), kind) if kind in ("status", "terminal") else kind
    run.add({"version": "1.0", "event_id": str(uuid.uuid4()), "run_id": run.run_id, "sequence": len(run.events) + 1,
             "kind": top, "created_at": _now_iso(), "payload": {"kind": kind, **payload},
             "analysis_engine_session_id": run.session_id}, delay)


def _plan_run(run: _Run, instructions: str, turn: int) -> None:
    def tool(name: str, args: dict, delay: float) -> None:
        item = f"toolu_{uuid.uuid4().hex[:24]}"  # the input streams in: first without it, then with it
        _engine_event(run, "tool", {"item_id": item, "tool_name": name, "tool_state": "started"}, delay)
        _engine_event(run, "tool", {"item_id": item, "tool_name": name, "tool_state": "started",
                                    "input_json": json.dumps(args)}, 0.2)
        _engine_event(run, "tool", {"item_id": item, "tool_name": name, "tool_state": "completed",
                                    "input_json": json.dumps(args), "output_json": json.dumps({"ok": True})}, 0.5)

    inputs = f"/inputs/run-{run.run_id}"
    _engine_event(run, "status", {"status": "QUEUED"}, 0.5)
    _engine_event(run, "status", {"status": "RUNNING"}, 0.5)
    _engine_event(run, "session", {"session_state": "started" if turn == 1 else "resumed",
                                   "analysis_engine_session_id": run.session_id}, 3.0)
    _engine_event(run, "progress", {"phase": "initializing"}, 0.05)
    _engine_event(run, "progress", {"phase": "working"}, 0.05)
    tool("bash", {"command": f"cd {inputs}; cat README.md; ls -la"}, 0.8)
    for name in sorted(run.files):
        tool("read", {"file_path": f"{inputs}/{name}"}, 0.3)
    if "[mock:fail]" in instructions:
        run.error_code = "MOCK_FAILURE"
        _engine_event(run, "terminal", {"status": "FAILED", "error_code": "MOCK_FAILURE"}, 0.5)
        _fix_run_times(run)
        return
    run.answer, run.outputs = analyse(run.files, instructions, turn)
    tool("write", {"file_path": "/workspace/analyse.py"}, 0.6)
    tool("bash", {"command": "cd /workspace && python analyse.py"}, 0.8)
    for path in run.outputs:
        tool("write", {"file_path": f"/workspace/{path}"}, 0.3)
    message = f"{uuid.uuid4()}:message"
    for i in range(0, len(run.answer), 200):
        _engine_event(run, "message", {"item_id": message, "text": run.answer[i:i + 200], "operation": "append"}, 0.05)
    _engine_event(run, "message", {"item_id": message, "text": run.answer, "operation": "replace"}, 0.05)
    _engine_event(run, "progress", {"phase": "turn_complete"}, 0.1)
    usage = {"input_tokens": 2400 + sum(len(d) for d in run.files.values()) // 4,
             "output_tokens": 300 + len(run.answer) // 4, "reasoning_tokens": 0, "model_requests": 4}
    _engine_event(run, "usage", {"usage": usage}, 0.1)
    _engine_event(run, "usage", {"usage": usage}, 0.0)
    for path, data in run.outputs.items():
        run.artifact_ids[path] = str(uuid.uuid4())
        _engine_event(run, "artifact", {"artifact": {"artifact_id": run.artifact_ids[path], "path": path,
                                                     "byte_length": len(data), "media_type": _media(path)}}, 0.3)
    _engine_event(run, "terminal", {"status": "SUCCEEDED"}, 0.05)
    _fix_run_times(run)


def _media(path: str) -> str:
    return {"html": "text/html", "svg": "image/svg+xml", "csv": "text/csv", "md": "text/markdown",
            "json": "application/json"}.get(path.rsplit(".", 1)[-1], "application/octet-stream")


def _fix_run_times(run: _Run) -> None:
    offset = time.time() - time.monotonic()
    for event, at in zip(run.events, run.ready):
        event["created_at"] = datetime.fromtimestamp(at + offset, timezone.utc).isoformat().replace("+00:00", "Z")


def _run_status(run: _Run) -> str:
    status = "ACCEPTED"
    for e in run.visible():
        if e["payload"]["kind"] in ("status", "terminal"):
            status = e["payload"]["status"]
    return status


def _run_snapshot(run: _Run) -> dict:
    status = _run_status(run)
    done = status in TERMINAL
    visible = run.visible()
    usage = next((e["payload"]["usage"] for e in reversed(visible) if e["payload"]["kind"] == "usage"), None)
    artifacts = [{"artifact_id": run.artifact_ids[path], "path": path, "byte_length": len(data), "media_type": _media(path)}
                 for path, data in run.outputs.items()] if done and status == "SUCCEEDED" else []
    started = next((e["created_at"] for e in visible if e["payload"].get("status") == "RUNNING"), None)
    return {
        "run_id": run.run_id, "status": status, "analysis_engine_session_id": run.session_id,
        "profile_id": run.profile_id, "profile_version": run.profile_version, "input_set_id": run.input_set_id,
        "engine_id": "code-analysis", "engine_revision": "code-analysis/0.7.4", "turn_index": run.turn,
        "previous_run_id": run.previous_run_id,
        "created_at": run.created, "started_at": started, "finished_at": visible[-1]["created_at"] if done else None,
        "answer": run.answer if done and status == "SUCCEEDED" else None,
        "artifacts": artifacts, "artifacts_complete": done, "usage": usage,
        "error_code": run.error_code if status == "FAILED" else None,
        "latest_sequence": len(visible),
    }


# =============================================================================================
# HTTP routing
# =============================================================================================

Handler = Callable[[requests.PreparedRequest, "re.Match[str]", dict], Any]
ROUTES: list[tuple[str, "re.Pattern[str]", Handler]] = []


def route(method: str, pattern: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        ROUTES.append((method, re.compile(pattern + r"/?$"), fn))
        return fn
    return register


class Reply:
    def __init__(self, status: int = 200, body: Any = None, content: bytes = b"", content_type: str = "application/json",
                 stream: Optional[Iterator[bytes]] = None):
        self.status, self.body, self.content, self.content_type, self.stream = status, body, content, content_type, stream


def _error(status: int, code: str, message: str) -> Reply:
    return Reply(status, {"error": {"code": code, "message": message}})


def _json_body(request: requests.PreparedRequest) -> dict:
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        return {}


def _jwt(claims: dict) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none', 'typ': 'JWT'})}.{part(claims)}.mock-signature"


@route("POST", r"/auth/realms/(?P<realm>[^/]+)/protocol/openid-connect/token")
def _token(request: requests.PreparedRequest, m: "re.Match[str]", _: dict) -> Reply:
    form = {k: v[0] for k, v in parse_qs(request.body if isinstance(request.body, str)
                                          else (request.body or b"").decode()).items()}
    grant = form.get("grant_type")
    if grant == "refresh_token":
        if form.get("refresh_token") not in REFRESH:
            return Reply(400, {"error": "invalid_grant", "error_description": "Token is not active"})
        user = json.loads(base64.urlsafe_b64decode(form["refresh_token"].split(".")[1] + "==")).get("preferred_username")
    elif grant == "password":
        if not form.get("username") or not form.get("password"):
            return Reply(401, {"error": "invalid_grant", "error_description": "Invalid user credentials"})
        user = form["username"]
    else:
        return Reply(400, {"error": "unsupported_grant_type"})
    now = int(time.time())
    issuer = f"{urlparse(request.url).scheme}://{urlparse(request.url).netloc}/auth/realms/{m.group('realm')}"
    access = _jwt({"exp": now + 300, "iat": now, "iss": issuer, "aud": "account", "typ": "Bearer",
                   "azp": form.get("client_id"), "preferred_username": user, "jti": str(uuid.uuid4()),
                   "realm_access": {"roles": ["dch-execute", "offline_access", "default-roles-mock"]},
                   "scope": "openid profile email"})
    refresh = _jwt({"exp": now + 1800, "iat": now, "typ": "Refresh", "preferred_username": user, "jti": str(uuid.uuid4())})
    TOKENS.add(access)
    REFRESH.add(refresh)
    if grant == "refresh_token":
        REFRESH.discard(form["refresh_token"])  # refresh tokens are single-use (rotation)
    return Reply(200, {"access_token": access, "expires_in": 300, "refresh_expires_in": 1800,
                       "refresh_token": refresh, "token_type": "Bearer", "scope": "openid profile email"})


# --- Linked Data API: functions --------------------------------------------------------------

def _function_listing(f: dict) -> dict:
    return {"id": f["id"], "slug": f["slug"], "title": f["title"], "description": f["description"],
            "version": [{"version": 1, "state": "published"}]}


@route("GET", r"/linked-data-api/api/v2/functions")
def _functions(_: Any, __: Any, query: dict) -> Reply:
    page, size = int(query.get("page", 1)), int(query.get("pageSize", 50))
    items = [_function_listing(f) for f in FUNCTIONS]
    return Reply(200, {"items": items[(page - 1) * size: page * size], "totalItems": len(items)})


def _find_function(key: str) -> Optional[dict]:
    return next((f for f in FUNCTIONS if key in (f["id"], f["slug"])), None)


@route("GET", r"/linked-data-api/api/v2/functions/(?P<id>[^/]+)")
def _function(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    f = _find_function(m.group("id"))
    if not f:
        return Reply(404, {"title": "Function not found"})
    return Reply(200, {**_function_listing(f), "version": [
        {"version": 1, "state": "published", "query": f["query"], "parameters": f["parameters"]}]})


@route("POST", r"/linked-data-api/api/(?:graph/functions/(?P<slug>[^/]+)|v2/functions/(?P<id>[^/]+)/execute)")
def _execute_function(request: requests.PreparedRequest, m: "re.Match[str]", _: dict) -> Reply:
    f = _find_function(m.group("slug") or m.group("id") or "")
    if not f:
        return Reply(404, {"title": "Function not found"})
    missing = [p for p in f["parameters"] if not (_json_body(request).get("parameters") or {}).get(p)]
    if missing:
        return Reply(400, {"title": f"Missing parameter(s): {', '.join(missing)}"})
    return Reply(200, _run_function(f["slug"], _json_body(request).get("parameters") or {}))


# --- M4AI v2: agents and executions -----------------------------------------------------------

@route("GET", r"/m4ai/api/v2/agents")
def _agents(_: Any, __: Any, query: dict) -> Reply:
    search = (query.get("search") or "").lower()
    items = [a for a in AGENTS if search in (a["slug"] + a["title"]).lower()]
    page, size = int(query.get("page", 1)), int(query.get("page_size", 20))
    return Reply(200, {"items": items[(page - 1) * size: page * size],
                       "pagination": {"page": page, "page_size": size, "total_items": len(items)}})


@route("POST", r"/m4ai/api/v2/agents/(?P<slug>[^/]+)/(?:executions|versions/(?P<version>\d+)/draft-executions)")
def _start_execution(request: requests.PreparedRequest, m: "re.Match[str]", _: dict) -> Reply:
    agent = next((a for a in AGENTS if a["slug"] == m.group("slug")), None)
    if not agent:
        return Reply(404, {"detail": {"code": "AGENT_NOT_FOUND", "message": f"Agent {m.group('slug')} not found"}})
    body = _json_body(request)
    key = request.headers.get("Idempotency-Key", "")
    if key in IDEMPOTENT:
        ex = EXECUTIONS[IDEMPOTENT[key]]
    else:
        question = str((body.get("input") or {}).get("content") or "").rsplit("## Question", 1)[-1].strip()
        ex = _Execution(execution_id=str(uuid.uuid4()), session_id=body.get("session_id") or str(uuid.uuid4()),
                        agent_slug=agent["slug"], version=int(m.group("version") or body.get("agent_version") or 1),
                        question=question, draft=bool(m.group("version")))
        EXECUTIONS[ex.execution_id] = ex
        if key:
            IDEMPOTENT[key] = ex.execution_id
        _agent_event(ex, "execution.accepted", {"attempt": 1}, 0)
        _agent_event(ex, "message.created", {"message_id": str(uuid.uuid4()), "role": "user", "content": question,
                                             "content_type": "text/plain"}, 0)
        _agent_event(ex, "agent.ready", {"attempt": 1}, 0)
        _plan_execution(ex, question)
    base = f"/m4ai/api/v2/executions/{ex.execution_id}"
    return Reply(202, {"schema_version": "2.0", "execution_id": ex.execution_id, "session_id": ex.session_id,
                       "status": "ACCEPTED", "target": {"type": "AGENT", "slug": ex.agent_slug, "version": ex.version},
                       "stream_url": f"{base}/stream", "events_url": f"{base}/events", "snapshot_url": base})


def _execution(m: "re.Match[str]") -> Optional[_Execution]:
    return EXECUTIONS.get(m.group("id"))


@route("GET", r"/m4ai/api/v2/executions/(?P<id>[^/]+)")
def _snapshot(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    ex = _execution(m)
    return Reply(200, _execution_snapshot(ex)) if ex else _error(404, "NOT_FOUND", "Execution not found")


@route("GET", r"/m4ai/api/v2/executions/(?P<id>[^/]+)/events")
def _events(_: Any, m: "re.Match[str]", query: dict) -> Reply:
    ex = _execution(m)
    if not ex:
        return _error(404, "NOT_FOUND", "Execution not found")
    after, limit = int(query.get("after_sequence", 0)), int(query.get("limit", 500))
    newer = [e for e in ex.visible() if e["sequence"] > after]
    page = newer[:limit]
    return Reply(200, {"events": page, "next_after_sequence": page[-1]["sequence"] if page else after,
                       "has_more": len(newer) > limit, "status": _execution_status(ex)})


@route("GET", r"/m4ai/api/v2/executions/(?P<id>[^/]+)/stream")
def _stream(_: Any, m: "re.Match[str]", query: dict) -> Reply:
    ex = _execution(m)
    if not ex:
        return _error(404, "NOT_FOUND", "Execution not found")

    def frames() -> Iterator[bytes]:
        cursor, lease_end = int(query.get("after_sequence", 0)), time.monotonic() + 60 * _speed()
        while time.monotonic() < lease_end:
            for e in ex.visible():
                if e["sequence"] > cursor:
                    cursor = e["sequence"]
                    yield f"id: {e['event_id']}\nevent: {e['event_type']}\ndata: {json.dumps(e)}\n\n".encode()
            if _execution_status(ex) in TERMINAL | {"WAITING_FOR_INPUT"} and cursor >= len(ex.events):
                return
            yield b": heartbeat\n\n"
            time.sleep(0.1)
        yield b"event: observation.reconnecting\ndata: {}\n\n"

    return Reply(200, content_type="text/event-stream", stream=frames())


@route("GET", r"/m4ai/api/v2/executions/(?P<id>[^/]+)/tool-calls")
def _tool_calls(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    ex = _execution(m)
    calls: dict[str, dict] = {}
    for e in ex.visible() if ex else []:
        if e["event_type"].startswith("tool.call."):
            call_id = e["payload"]["entity_id"]
            tool_id = ex.tool_names.get(call_id, "")
            calls[call_id] = {
                "tool_call_id": call_id, "tool_name": tool_id.rsplit(".", 1)[-1], "status": e["payload"]["status"],
                "display_name": e["tool_presentation"]["display_name"],
                "display_description": e["tool_presentation"]["display_description"], "effect": "READ",
                "provenance": {"tool_id": tool_id}}
    return Reply(200, {"tool_calls": list(calls.values())})


@route("POST", r"/m4ai/api/v2/executions/(?P<id>[^/]+)/input")
def _input(request: requests.PreparedRequest, m: "re.Match[str]", _: dict) -> Reply:
    ex = _execution(m)
    if not ex or _execution_status(ex) != "WAITING_FOR_INPUT":
        return _error(409, "NOT_WAITING_FOR_INPUT", "Execution is not waiting for input")
    content = str(_json_body(request).get("content") or "")
    _agent_event(ex, "message.created", {"message_id": str(uuid.uuid4()), "role": "user", "content": content,
                                         "content_type": "text/plain"}, 0)
    _agent_event(ex, "execution.input_provided", {"attempt": 1}, 0.2)
    _plan_execution(ex, f"{ex.question} {content}", resumed=True)
    return Reply(202, {"status": "ACCEPTED"})


@route("POST", r"/m4ai/api/v2/executions/(?P<id>[^/]+)/cancel")
def _cancel(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    ex = _execution(m)
    if ex and _execution_status(ex) not in TERMINAL:
        ex.cut_future()
        _agent_event(ex, "execution.cancelled", {"attempt": 1}, 0)
        _fix_times(ex)
    return Reply(202, {"status": "CANCEL_REQUESTED"})


@route("GET", r"/m4ai/api/v2/executions/(?P<id>[^/]+)/artifacts/(?P<aid>[^/]+)")
def _agent_artifact(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    ex = _execution(m)
    artifact = ex.artifacts.get(m.group("aid")) if ex else None
    if not artifact:
        return _error(404, "ARTIFACT_NOT_FOUND", "Unknown artifact")
    return Reply(200, content=artifact[1], content_type="application/json")


# --- M4AI v2: Analysis Engine -----------------------------------------------------------------

@route("GET", r"/m4ai/api/v2/analysis-engines")
def _engines(*_: Any) -> Reply:
    return Reply(200, [{"engine_id": "code-analysis", "engine_revision": "code-analysis/0.7.4",
                        "runtime_image_bound": True, "capabilities": {"default_deadline_seconds": 1800}}])


@route("GET", r"/m4ai/api/v2/analysis-engine-profiles/page")
def _profiles(*_: Any) -> Reply:
    return Reply(200, {"items": PROFILES, "page": 1, "page_size": 100, "total_items": len(PROFILES)})


@route("POST", r"/m4ai/api/v2/analysis-engine-files")
def _upload(request: requests.PreparedRequest, *_: Any) -> Reply:
    body = request.body if isinstance(request.body, bytes) else (request.body or "").encode()
    boundary = re.search(r"boundary=([^;]+)", request.headers.get("Content-Type", ""))
    name, data, media = "file", body, "application/octet-stream"
    if boundary:
        for part in body.split(b"--" + boundary.group(1).strip('"').encode()):
            head, _, content = part.partition(b"\r\n\r\n")
            if b'name="file"' in head:
                found = re.search(rb'filename="([^"]*)"', head)
                kind = re.search(rb"Content-Type: ([^\r\n]+)", head)
                name = found.group(1).decode() if found else "file"
                media = kind.group(1).decode() if kind else media
                data = content[:-2] if content.endswith(b"\r\n") else content
    file_id = str(uuid.uuid4())
    FILES[file_id] = {"name": name, "data": data, "media_type": media}
    return Reply(201, {"file_id": file_id, "state": "READY", "display_name": name, "media_type": media,
                       "byte_length": len(data)})


@route("POST", r"/m4ai/api/v2/analysis-engine-inputs")
def _inputs(request: requests.PreparedRequest, *_: Any) -> Reply:
    body = _json_body(request)
    missing = [f for f in body.get("file_ids", []) if f not in FILES]
    if missing:
        return _error(404, "FILE_NOT_FOUND_V2", f"Unknown file {missing[0]}")
    if not any(p["profile_id"] == body.get("profile_id") for p in PROFILES):
        return _error(404, "PROFILE_NOT_FOUND_V2", "Profile not found")
    input_set_id = str(uuid.uuid4())
    INPUTS[input_set_id] = body
    members = [{"file_id": f, "path": FILES[f]["name"], "byte_length": len(FILES[f]["data"])} for f in body["file_ids"]]
    return Reply(201, {"input_set_id": input_set_id, "state": "SEALED", "members": members})


@route("POST", r"/m4ai/api/v2/analysis-engine-runs")
def _start_run(request: requests.PreparedRequest, *_: Any) -> Reply:
    body = _json_body(request)
    key = request.headers.get("Idempotency-Key", "")
    if key in IDEMPOTENT:
        run = RUNS[IDEMPOTENT[key]]
        return Reply(202, {"run_id": run.run_id, "status": _run_status(run), "analysis_engine_session_id": run.session_id})
    inputs = INPUTS.get(body.get("input_set_id", ""))
    if inputs is None:
        return _error(404, "INPUT_SET_NOT_FOUND_V2", "Unknown input set")
    session_id = body.get("analysis_engine_session_id")
    if session_id:
        session = SESSIONS.get(session_id)
        if session is None:
            return _error(409, "SESSION_NOT_FOUND_V2", "Unknown session")
        active = RUNS.get(session.get("last_run_id") or "")
        if active and _run_status(active) not in TERMINAL:
            return _error(409, "SESSION_BUSY_V2", "Another run is active in this session")
    else:
        session_id = str(uuid.uuid4())
        SESSIONS[session_id] = {"session_id": session_id, "turn_count": 0, "resumability": "resumable"}
    session = SESSIONS[session_id]
    session["turn_count"] += 1
    run = _Run(run_id=str(uuid.uuid4()), session_id=session_id, profile_id=body.get("profile_id", ""),
               profile_version=int(body.get("profile_version") or 1), input_set_id=body["input_set_id"],
               files={FILES[f]["name"]: FILES[f]["data"] for f in inputs.get("file_ids", [])},
               turn=session["turn_count"], previous_run_id=session.get("last_run_id"))
    RUNS[run.run_id] = run
    session["last_run_id"] = run.run_id
    if key:
        IDEMPOTENT[key] = run.run_id
    _plan_run(run, str(inputs.get("instructions") or ""), session["turn_count"])
    return Reply(202, {"run_id": run.run_id, "status": "ACCEPTED", "analysis_engine_session_id": session_id})


@route("GET", r"/m4ai/api/v2/analysis-engine-runs/(?P<id>[^/]+)")
def _run(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    run = RUNS.get(m.group("id"))
    return Reply(200, _run_snapshot(run)) if run else _error(404, "RUN_NOT_FOUND_V2", "Unknown run")


@route("GET", r"/m4ai/api/v2/analysis-engine-runs/(?P<id>[^/]+)/events")
def _run_events(_: Any, m: "re.Match[str]", query: dict) -> Reply:
    run = RUNS.get(m.group("id"))
    if not run:
        return _error(404, "RUN_NOT_FOUND_V2", "Unknown run")
    after, limit = int(query.get("after_sequence", 0)), int(query.get("limit", 500))
    newer = [e for e in run.visible() if e["sequence"] > after]
    return Reply(200, {"items": newer[:limit], "latest_sequence": len(run.visible()), "has_more": len(newer) > limit,
                       "status": _run_status(run)})


@route("POST", r"/m4ai/api/v2/analysis-engine-runs/(?P<id>[^/]+)/cancel")
def _cancel_run(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    run = RUNS.get(m.group("id"))
    if run and _run_status(run) not in TERMINAL:
        run.cut_future()
        _engine_event(run, "terminal", {"status": "CANCELLED"}, 0)
    return Reply(202, {"status": "CANCEL_REQUESTED"})


@route("GET", r"/m4ai/api/v2/analysis-engine-runs/(?P<id>[^/]+)/artifacts/(?P<aid>[^/]+)/content")
def _run_artifact(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    run = RUNS.get(m.group("id"))
    for path, artifact_id in (run.artifact_ids.items() if run else []):
        if artifact_id == m.group("aid"):
            data = run.outputs.get(path) or run.files.get(path.split("/", 1)[-1], b"")
            return Reply(200, content=data, content_type="application/octet-stream")
    return _error(404, "ARTIFACT_NOT_FOUND_V2", "Unknown artifact")


@route("GET", r"/m4ai/api/v2/analysis-engines/sessions/(?P<id>[^/]+)")
def _session(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    session = SESSIONS.get(m.group("id"))
    return Reply(200, session) if session else _error(404, "SESSION_NOT_FOUND_V2", "Unknown session")


@route("DELETE", r"/m4ai/api/v2/analysis-engines/sessions/(?P<id>[^/]+)")
def _delete_session(_: Any, m: "re.Match[str]", __: dict) -> Reply:
    SESSIONS.pop(m.group("id"), None)
    return Reply(204)


# =============================================================================================
# The transport adapter
# =============================================================================================

class _Stream:
    """A response body that produces bytes over time (SSE)."""

    def __init__(self, chunks: Iterator[bytes]):
        self.chunks = chunks

    def stream(self, chunk_size: int = 1, decode_content: bool = True) -> Iterator[bytes]:
        yield from self.chunks

    def read(self, *_: Any) -> bytes:
        return b"".join(self.chunks)

    def close(self) -> None:
        pass


class MockAdapter(BaseAdapter):
    """Mounted on the mock base URL by C64AIClient when C64AI_MOCK=1."""

    def send(self, request: requests.PreparedRequest, stream: bool = False, timeout: Any = None,
             verify: Any = True, cert: Any = None, proxies: Any = None) -> requests.Response:
        url = urlparse(request.url)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        reply = Reply(404, {"title": f"The mock has no route for {request.method} {url.path}"})
        with _LOCK:
            for method, pattern, handler in ROUTES:
                match = pattern.match(url.path)
                if request.method == method and match:
                    if "/openid-connect/token" not in url.path:
                        token = (request.headers.get("Authorization") or "").replace("Bearer ", "")
                        if token not in TOKENS:
                            reply = Reply(401, {"error": "invalid_token"})
                            break
                    reply = handler(request, match, query)
                    break
        response = requests.Response()
        response.status_code = reply.status
        response.reason = {200: "OK", 201: "Created", 202: "Accepted", 204: "No Content", 400: "Bad Request",
                           401: "Unauthorized", 404: "Not Found", 409: "Conflict"}.get(reply.status, "")
        response.headers = CaseInsensitiveDict({"Content-Type": reply.content_type})
        response.url = request.url
        response.request = request
        response.encoding = "utf-8"
        if reply.stream is not None:
            response.raw = _Stream(reply.stream)
        else:
            data = json.dumps(reply.body).encode() if reply.body is not None else reply.content
            response.raw = io.BytesIO(data)
        return response

    def close(self) -> None:
        pass
