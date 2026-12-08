"""Sample 05 · Function → file → Analysis Engine: the function DELIVERS exact graph data, the engine ANALYSES it.

    1. execute a DCH function          POST /linked-data-api/api/graph/functions/{slug}?version=0
    2. store its records as a file     output/05_function_to_engine/<function>.json   (kept for traceability)
    3. upload that file to the engine  POST /m4ai/api/v2/analysis-engine-files
       with a description that says where the data comes from (function, version, parameters, columns)
    4. run the analysis                seal -> start -> follow -> answer + output files

The engine has no network and no DCH access: it only sees the files you give it. Pass the data as
JSON (or CSV) and always describe it. Run:  python samples/05_function_to_engine/main.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root, so `import c64ai` works

from c64ai import C64AIClient, engine, functions, tui  # noqa: E402
from c64ai.choose import ask_parameters, choose_function, choose_profile  # noqa: E402
from c64ai.feedback import EngineFeed, usage_text  # noqa: E402

DEFAULT_TASK = ("Load the JSON file with pandas (pandas.json_normalize), describe its structure, compute the key "
                "statistics and the most important findings, and create one chart (PNG) that shows the most "
                "important distribution.")


def describe(function: functions.Function, parameters: dict, rows: list) -> str:
    """A description the engine can work with: origin, parameters, shape."""
    columns = list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []
    return (f"JSON array of {len(rows)} records returned by the DCH function '{function.name}' "
            f"({function.title}, version {function.version}) called with parameters {json.dumps(parameters)}. "
            + (f"Columns: {', '.join(columns)}. " if columns else "")
            + (f"The function: {function.description} " if function.description else "")
            + "Values coming from the knowledge graph may be strings even when they hold numbers.")


def main() -> None:
    client = C64AIClient()
    tui.banner("05 · Function → Analysis Engine", "Execute a function, store its result as a file, analyse the file",
               client.settings)
    out = tui.run_folder("05_function_to_engine")  # output/05_function_to_engine/<date-time>/

    tui.section("1. Execute a function")
    function = choose_function(client)
    parameters = ask_parameters(function)
    with tui.console.status("Running the function…"):
        rows = functions.execute_function(client, function, parameters,
                                          version=0 if function.published else function.version or 0)
    tui.records(rows, title=function.name, limit=5)
    if not rows:
        tui.console.print("[yellow]The function returned no records: nothing to analyse.[/]")
        return

    tui.section("2. Store the result as a file")
    data_file = tui.save_json(out / f"{function.name}.json", rows)
    description = describe(function, parameters, rows)
    tui.console.print(f"[green]✔[/] {tui.relative(data_file)} ({data_file.stat().st_size:,} bytes)")
    tui.info(f"Description for the engine: {description}")

    tui.section("3. Hand the file to the Analysis Engine")
    profile = choose_profile(client)
    session = engine.EngineSession(client, profile)
    file_id = session.add_file(data_file.name, data_file.read_bytes(), description, "application/json")
    tui.console.print(f"[green]✔ Uploaded[/] {data_file.name} → file_id [dim]{file_id}[/]")

    task = tui.ask("Task for the engine", default=DEFAULT_TASK)
    turn = 0
    while task:
        turn += 1
        tui.section(f"4. Analysis {turn}")
        task_with_context = f"{data_file.name} is the result of the DCH function '{function.name}'. {task}"
        with tui.LiveFeed(EngineFeed()) as on_event:
            result = session.ask(task_with_context if turn == 1 else task, on_event=on_event)
        tui.markdown(f"Answer · {result.status}", result.answer or f"Error code: {result.error_code}",
                     style="green" if result.status == "SUCCEEDED" else "red")
        saved = session.save_outputs(result, out / f"analysis-{turn}")
        tui.key_values("About this run", {
            "files": ", ".join(tui.relative(p) for p in saved) or "none",
            "usage": usage_text(result.usage),
            "session": result.session_id,
        })
        task = tui.ask("Follow-up task (empty = quit)", default="")


if __name__ == "__main__":
    tui.run(main)
