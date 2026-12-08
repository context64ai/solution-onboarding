"""Prints what your stack offers: agents, functions (with parameters and Cypher) and Analysis Engine profiles.

Markdown by default: give it to your coding agent, so it builds with real slugs, parameter names and graph
labels instead of guessing them. Use --json for scripts.

    python tools/discover.py > stack.md
    python tools/discover.py --json > stack.json
    C64AI_MOCK=1 python tools/discover.py         (the offline mock stack)

Read-only: it only lists and reads, it executes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repository root, so `import c64ai` works

from c64ai import C64AIClient, agents, engine, functions, tui  # noqa: E402

QUERY_LINES = 40


def inventory(client: C64AIClient) -> dict:
    found_agents = agents.list_agents(client)
    found_functions = [functions.get_function(client, f.id) for f in functions.list_functions(client)]
    profiles = engine.list_profiles(client)
    return {
        "stack": client.settings.root + (" (offline mock)" if client.settings.mock else ""),
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "agents": [{
            "slug": a.slug, "title": a.title, "description": a.description,
            "runs": a.runnable(), "versions": [{k: v.get(k) for k in ("version", "state")} for v in a.versions],
        } for a in found_agents],
        "functions": [{
            "slug": f.name, "id": f.id, "title": f.title, "description": f.description, "version": f.version,
            "state": f.state, "parameters": f.parameters, "query": f.query,
        } for f in sorted(found_functions, key=lambda f: (not f.published, f.name))],
        "analysis_engine_profiles": [{
            "title": p.title, "profile_id": p.profile_id, "version": p.version, "model": p.model, "limits": p.limits,
        } for p in profiles],
    }


def cell(value: object) -> str:
    return " ".join(str(value or "").split()).replace("|", "\\|")


def markdown(inv: dict) -> str:
    out = [f"# Stack inventory: {inv['stack']}", "",
           f"Generated {inv['generated']} by `python tools/discover.py`. Use these exact slugs, parameter names "
           "and graph labels. Graph property values are strings.", "",
           f"## Agents v2 ({len(inv['agents'])})", "",
           "| Slug | Title | Runs | Description |", "|---|---|---|---|"]
    for a in inv["agents"]:
        runs = f"v{a['runs']['version']} {a['runs']['state'].lower()}" if a["runs"] else "nothing to run"
        out.append(f"| `{a['slug']}` | {cell(a['title'])} | {runs} | {cell(a['description'])} |")
    out += ["", f"## Functions ({len(inv['functions'])})", "",
            "Execute: `POST /linked-data-api/api/graph/functions/{slug}?version=0` with `{\"parameters\": {...}}`.", ""]
    for f in inv["functions"]:
        params = ", ".join(f"`{p}`" for p in f["parameters"]) or "none"
        out += [f"### `{f['slug']}`: {cell(f['title'])}", "",
                f"Version {f['version']} ({f['state']}) · parameters: {params}", ""]
        if f["description"]:
            out += [cell(f["description"]), ""]
        if f["query"]:
            lines = f["query"].strip().splitlines()
            more = [f"// … {len(lines) - QUERY_LINES} more lines"] if len(lines) > QUERY_LINES else []
            out += ["```cypher", *lines[:QUERY_LINES], *more, "```", ""]
    out += [f"## Analysis Engine profiles ({len(inv['analysis_engine_profiles'])})", "",
            "| Title | profile_id | Version | Model | Limits |", "|---|---|---|---|---|"]
    for p in inv["analysis_engine_profiles"]:
        out.append(f"| {cell(p['title'])} | `{p['profile_id']}` | {p['version']} | {cell(p['model'])} | "
                   f"{cell(p['limits'])} |")
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    args = parser.parse_args()
    inv = inventory(C64AIClient())
    print(json.dumps(inv, indent=2, ensure_ascii=False) if args.json else markdown(inv))


if __name__ == "__main__":
    tui.run(main)
