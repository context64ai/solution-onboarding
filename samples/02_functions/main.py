"""Sample 02 · Functions: list the DCH functions, pick one, fill in its parameters, execute it, save the records.

A function is a versioned, parameterised graph query (Cypher) published in DCH. Same parameters, same
records: use functions when you know which data you need (KPIs, tables, lookups, inputs for analyses).

    list      GET  {base}/linked-data-api/api/v2/functions?page=1&pageSize=50
    detail    GET  {base}/linked-data-api/api/v2/functions/{id}          -> query + parameter names
    execute   POST {base}/linked-data-api/api/graph/functions/{slug}?version=0   {"parameters": {...}}
              (or POST .../api/v2/functions/{id}/execute?version=0 with C64AI_FUNCTIONS_PATH=v2)

version=0 runs the latest PUBLISHED version. Run:  python samples/02_functions/main.py
"""

import csv
import io
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root, so `import c64ai` works

from rich.syntax import Syntax  # noqa: E402

from c64ai import C64AIClient, functions, tui  # noqa: E402
from c64ai.choose import ask_parameters, choose_function  # noqa: E402


def to_csv(rows: list) -> str:
    """Records -> CSV (nested values as JSON)."""
    if not rows or not isinstance(rows[0], dict):
        return ""
    keys = list(dict.fromkeys(k for row in rows for k in row))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=keys)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                         for k, v in row.items()})
    return buffer.getvalue()


def main() -> None:
    client = C64AIClient()
    tui.banner("02 · Functions", "Pick a DCH function, give its parameters, execute it, save the records",
               client.settings)
    out = tui.output_dir("02_functions")

    while True:
        tui.section("1. Pick a function")
        function = choose_function(client)
        if function.description:
            tui.info(function.description)
        if function.query:  # the Cypher behind the function (first lines)
            lines = function.query.strip().splitlines()
            preview = "\n".join(lines[:12]) + (f"\n// … {len(lines) - 12} more lines" if len(lines) > 12 else "")
            tui.console.print(Syntax(preview[:1500], "cypher", theme="ansi_dark", word_wrap=True))

        tui.section("2. Parameters")
        parameters = ask_parameters(function)

        tui.section("3. Execute")
        version = 0 if function.published else function.version or 0
        if not function.published:
            tui.console.print(f"[yellow]Not published:[/] running its {function.state} version {version} explicitly.")
        path = (f"linked-data-api/api/v2/functions/{function.id}/execute" if client.settings.functions_path == "v2"
                else f"linked-data-api/api/graph/functions/{function.name}")
        tui.info(f"POST {path}?version={version}  {json.dumps({'parameters': parameters})}")
        started = time.time()
        with tui.console.status("Running the query on the knowledge graph…"):
            rows = functions.execute_function(client, function, parameters, version=version)
        tui.console.print(f"[green]✔ {len(rows)} record(s)[/] in {time.time() - started:.1f} s")
        tui.records(rows, title=function.name)

        json_file = tui.save_json(out / f"{function.name}.json", rows)
        csv_text = to_csv(rows)
        if csv_text:
            (out / f"{function.name}.csv").write_text(csv_text, encoding="utf-8")
        tui.console.print(f"Saved [bold]{tui.relative(json_file)}[/]" + (" and .csv" if csv_text else ""))

        if not tui.confirm("Run another function?", default=False):
            break


if __name__ == "__main__":
    tui.run(main)
