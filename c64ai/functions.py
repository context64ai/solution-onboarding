"""DCH functions: versioned, parameterised graph queries that return records (Linked Data API v2).

    for f in list_functions(client):               GET  /linked-data-api/api/v2/functions?page=&pageSize=
        print(f.name, f.version, f.title)
    detail = get_function(client, f.id)            GET  /linked-data-api/api/v2/functions/{id}
    rows = execute_function(client, f, {"requirement_id": "REQ-001"})
        graph path (default):  POST /linked-data-api/api/graph/functions/{slug}?version=0   {parameters}
        v2 path:               POST /linked-data-api/api/v2/functions/{id}/execute?version=0  {parameters}

`version=0` runs the latest PUBLISHED version. Executing needs the user login with role `dch-execute`.
The result is a JSON array of records: `[{column: value, ...}, ...]`. Graph property values are strings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from c64ai.client import C64AIClient


@dataclass
class Function:
    id: str
    name: str  # the slug: what you call it by
    title: str
    description: str
    version: int | None  # highest published version (else highest version)
    state: str | None
    parameters: list[str] = field(default_factory=list)
    query: str | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def published(self) -> bool:
        return (self.state or "").lower() == "published"


def _versions(item: dict) -> list[dict]:
    versions = item.get("version") if isinstance(item.get("version"), list) else item.get("versions")
    return [v for v in versions or [] if isinstance(v, dict)]


def _pick_version(item: dict) -> dict:
    """The `version: [{version, state, query, parameters}]` entry to use: highest published, else highest."""
    versions = _versions(item)
    published = [v for v in versions if str(v.get("state", "")).lower() == "published"]
    return max(published or versions, key=lambda v: v.get("version") or 0, default={})


def parameter_names(value: Any) -> list[str]:
    """Parameters come as ["a", "b"], [{"name": "a"}, ...] or {"a": {...}} depending on the version."""
    if isinstance(value, dict):
        return list(value)
    if isinstance(value, list):
        names = []
        for p in value:
            if isinstance(p, str):
                names.append(p)
            elif isinstance(p, dict) and (p.get("name") or p.get("key")):
                names.append(str(p.get("name") or p.get("key")))
        return names
    return []


def _to_function(item: dict) -> Function:
    entry = _pick_version(item)
    return Function(
        id=str(item.get("id", "")),
        name=item.get("slug") or item.get("alias") or str(item.get("id", "")),
        title=item.get("title") or item.get("slug") or "",
        description=item.get("description") or "",
        version=entry.get("version"),
        state=entry.get("state"),
        parameters=parameter_names(item.get("parameters")) or parameter_names(entry.get("parameters")),
        query=item.get("query") or entry.get("query"),
        raw=item,
    )


def list_functions(client: C64AIClient) -> list[Function]:
    """The function catalogue. DCH 4 lists functions WITHOUT query and parameters: see get_function()."""
    items = client.pages("linked-data", "functions", page_key="page", size_key="pageSize", size=50)
    return [_to_function(item) for item in items]


def get_function(client: C64AIClient, function_id: str) -> Function:
    """One function with its query and parameter names."""
    return _to_function(client.get("linked-data", f"functions/{function_id}"))


def execute_function(
    client: C64AIClient, function: Function | str, parameters: dict | None = None, *, version: int = 0
) -> list[dict]:
    """Runs a function on the knowledge graph and returns its records."""
    slug = function.name if isinstance(function, Function) else function
    body = {"parameters": parameters or {}}
    if client.settings.functions_path == "v2":
        function_id = function.id if isinstance(function, Function) else function
        result = client.post("linked-data", f"functions/{function_id}/execute", params={"version": version},
                             json_body=body)
    else:
        result = client.post("graph", f"functions/{slug}", params={"version": version}, json_body=body)
    return result if isinstance(result, list) else (result or {}).get("items", result)
