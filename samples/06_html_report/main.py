"""Sample 06 · HTML report from a template: every new session starts with the same template and prompt,
and the Analysis Engine turns the data into a finished HTML report. Follow-ups change the report.

    session start:  upload report-template.html + the data files
                    instructions = session-prompt.md (the house rules) + your request
    follow-ups:     same session: the engine still has the template, the data and the conversation,
                    so you only send the change ("add a section per owner team")
    result:         outputs/report.html, downloaded per turn and opened in your browser

Change report-template.html (look and slots) and session-prompt.md (rules) to make it your own report.
Run:  python samples/06_html_report/main.py
"""

from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root, so `import c64ai` works

from c64ai import C64AIClient, engine, functions, tui  # noqa: E402
from c64ai.choose import (SAMPLE_DESCRIPTIONS, ask_parameters, choose_function, choose_profile,  # noqa: E402
                          choose_sample_files)
from c64ai.feedback import EngineFeed, usage_text  # noqa: E402

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "report-template.html"
SESSION_PROMPT = HERE / "session-prompt.md"
DEFAULT_REQUEST = ("Create a test coverage report for the release review: how many requirements are covered and "
                   "verified, which MUST requirements have no test, which tests fail and why.")


def start_session(client: C64AIClient, profile: engine.Profile) -> engine.EngineSession:
    """A new session always gets the template first, then the data the user picks."""
    session = engine.EngineSession(client, profile)
    session.add_file(TEMPLATE.name, TEMPLATE.read_bytes(),
                     "The HTML template every report must follow. Fill its SLOT comments; keep its style.",
                     "text/html")
    tui.console.print(f"  [green]✔[/] {TEMPLATE.name} (template)")

    source = tui.pick("Which data should the report use?", ["Sample CSV files", "The result of a DCH function"],
                      [("Data", lambda x: x)], default="1", what="data source")
    if source.startswith("Sample"):
        for path in choose_sample_files():
            session.add_file(path.name, path.read_bytes(), SAMPLE_DESCRIPTIONS.get(path.name), "text/csv")
            tui.console.print(f"  [green]✔[/] {path.name}")
    else:
        function = choose_function(client)
        parameters = ask_parameters(function)
        with tui.console.status("Running the function…"):
            rows = functions.execute_function(client, function, parameters,
                                              version=0 if function.published else function.version or 0)
        name = f"{function.name}.json"
        session.add_file(name, json.dumps(rows, ensure_ascii=False, indent=1).encode(),
                         f"JSON array of {len(rows)} records from the DCH function '{function.name}' "
                         f"with parameters {json.dumps(parameters)}.", "application/json")
        tui.console.print(f"  [green]✔[/] {name} ({len(rows)} records)")
    return session


def main() -> None:
    client = C64AIClient()
    tui.banner("06 · HTML report from a template", "Template + house rules at session start, a finished report back",
               client.settings)
    out = tui.run_folder("06_html_report")  # output/06_html_report/<date-time>/

    tui.section("1. Pick a profile")
    profile = choose_profile(client)

    tui.section("2. Start the session: template + data")
    session = start_session(client, profile)

    request = tui.ask("What should the report show?", default=DEFAULT_REQUEST)
    # The session prompt goes with the FIRST turn only: the session keeps the conversation afterwards.
    instructions = f"{SESSION_PROMPT.read_text(encoding='utf-8')}\n\n## Request\n\n{request}"
    turn = 0
    while instructions:
        turn += 1
        tui.section(f"3. Turn {turn}: " + ("generate the report" if turn == 1 else "update the report"))
        with tui.LiveFeed(EngineFeed()) as on_event:
            result = session.ask(instructions, on_event=on_event)
        tui.markdown(f"Engine · {result.status}", result.answer or f"Error code: {result.error_code}",
                     style="green" if result.status == "SUCCEEDED" else "red")
        saved = session.save_outputs(result, out / f"turn-{turn}")
        report = next((p for p in saved if p.name == "report.html"), None)
        tui.key_values("About this turn", {
            "report": tui.relative(report) if report else "not produced — check the answer above",
            "other files": ", ".join(tui.relative(p) for p in saved if p != report) or None,
            "usage": usage_text(result.usage),
            "session": result.session_id,
        })
        if report and tui.confirm("Open the report in your browser?", default=True):
            webbrowser.open(report.resolve().as_uri())
        change = tui.ask("Change something in the report? (empty = done)", default="")
        instructions = (f"Update /workspace/outputs/report.html: {change}. Keep following report-template.html "
                        "and the rules from the start of this session.") if change else ""


if __name__ == "__main__":
    tui.run(main)
