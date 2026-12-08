"""Sample 04 · Analysis Engine: give the engine data files and a task, follow the run, get the answer + files.

The Analysis Engine is a sandboxed coding analyst (bash, Python with pandas & matplotlib, no network). It
works on the files you upload and leaves its results as files (reports, charts, tables). Every step is a
separate API call, shown one by one below:

    profile   GET  /m4ai/api/v2/analysis-engine-profiles/page?lifecycle_state=active   (made in the DCH UI)
    upload    POST /m4ai/api/v2/analysis-engine-files       multipart field "file"   -> file_id   (per file)
    seal      POST /m4ai/api/v2/analysis-engine-inputs      {profile_id, profile_version, instructions,
                                                             file_ids, dataset_descriptions} -> input_set_id
    start     POST /m4ai/api/v2/analysis-engine-runs        {..., input_set_id, analysis_engine_session_id}
                                                             Idempotency-Key  -> 202 run_id + session id
    follow    GET  /m4ai/api/v2/analysis-engine-runs/{run_id}/events?after_sequence=N   + the snapshot
    result    GET  /m4ai/api/v2/analysis-engine-runs/{run_id}        answer, artifacts, usage, error_code
    files     GET  /m4ai/api/v2/analysis-engine-runs/{run_id}/artifacts/{artifact_id}/content

A follow-up continues the SAME session (workspace + conversation): seal a new input set that lists all of
the session's files again, and start with analysis_engine_session_id. Run:  python samples/04_analysis_engine/main.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root, so `import c64ai` works

from c64ai import ApiError, C64AIClient, engine, tui  # noqa: E402
from c64ai.choose import SAMPLE_DESCRIPTIONS, choose_profile, choose_sample_files  # noqa: E402
from c64ai.feedback import EngineFeed, engine_report, usage_text  # noqa: E402

DEFAULT_TASK = ("Analyse the test coverage of the requirements: which requirements have no test case, which have "
                "failing or never-executed tests, and what does that mean for the MUST requirements? Create a CSV "
                "with one row per requirement and its coverage status, and a bar chart (PNG) of the coverage status "
                "per category.")


def main() -> None:
    client = C64AIClient()
    tui.banner("04 · Analysis Engine", "Upload data files, give a task, follow the sandbox, download the results",
               client.settings)
    out = tui.run_folder("04_analysis_engine")  # output/04_analysis_engine/<date-time>/

    tui.section("1. Pick a profile (engine + model + limits, created in the DCH UI)")
    profile = choose_profile(client)

    tui.section("2. Pick the data files")
    files = choose_sample_files()
    extra = tui.ask("Add one of your own files? Path (empty = no)", default="")
    if extra:
        files.append(Path(extra).expanduser())

    tui.section("3. Upload the files")
    file_ids, descriptions = {}, {}
    for path in files:
        name = engine.safe_name(path.name)
        file_ids[name] = engine.upload_file(client, name, path.read_bytes())
        descriptions[name] = SAMPLE_DESCRIPTIONS.get(name) or tui.ask(f"What does {name} hold? (one sentence)")
        tui.console.print(f"  [green]✔[/] {name} → file_id [dim]{file_ids[name]}[/]")

    session_id, turn = None, 0
    task = tui.ask("Task for the engine", default=DEFAULT_TASK)
    while task:
        turn += 1
        tui.section(f"4. Run {turn}" + (" · same session (workspace and conversation kept)" if session_id else ""))
        # Seal: the task + ALL files of the session (a follow-up lists them again).
        input_set_id = engine.seal_inputs(client, profile, task + engine.OUTPUTS_HINT, list(file_ids.values()),
                                          descriptions)
        tui.info(f"sealed input set {input_set_id}")
        try:
            started = engine.start_run(client, profile, input_set_id, session_id=session_id)
        except ApiError as error:
            if not (session_id and error.code in engine.SESSION_GONE):
                raise
            tui.console.print(f"[yellow]{error.code}:[/] the old session can't continue, starting a fresh one.")
            started = engine.start_run(client, profile, input_set_id, session_id=None)
        run_id = started["run_id"]
        session_id = started.get("analysis_engine_session_id") or session_id
        tui.info(f"run {run_id} · session {session_id} · a fresh sandbox takes ~30-120 s to start")

        events = []
        with tui.LiveFeed(EngineFeed()) as on_event:
            for event in engine.follow(client, run_id):
                events.append(event)
                on_event(event)
        snapshot = engine.get_run(client, run_id)
        session_id = snapshot.get("analysis_engine_session_id") or session_id

        status = snapshot.get("status")
        tui.markdown(f"Answer · {status}", engine.clean_answer(snapshot.get("answer"))
                     or f"No answer. Error code: {snapshot.get('error_code')}",
                     style="green" if status == "SUCCEEDED" else "red")
        report = engine_report(events, snapshot)
        folder = out / f"run-{turn}"
        saved = []
        for artifact in report["outputs"]:  # only the deliverables (outputs/...)
            target = folder / artifact["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(engine.download_artifact(client, run_id, artifact["artifact_id"]))
            saved.append(target)
        tui.key_values("About this run", {
            "files": ", ".join(tui.relative(p) for p in saved) or "none",
            "usage": usage_text(report["usage"]),
            "time": f"{report['queued_seconds'] or 0:.0f} s waiting for a sandbox, "
                    f"{report['running_seconds'] or 0:.0f} s running" if report["running_seconds"] is not None else None,
            "commands": len([t for t in report["tools"] if t["tool"] == "bash"]),
            "error": report["error_code"],
        })
        task = tui.ask("Follow-up task in the same session (empty = quit)", default="")

    if session_id and tui.confirm("Delete the session's workspace on the stack?", default=False):
        engine.delete_session(client, session_id)
        tui.console.print("[green]✔ Session deleted.[/]")


if __name__ == "__main__":
    tui.run(main)
