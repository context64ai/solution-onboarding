"""Interactive pickers shared by the samples: the user picks from what the stack offers, by number,
instead of typing slugs or ids."""

from __future__ import annotations

from pathlib import Path

from c64ai import agents, engine, functions, tui
from c64ai.client import C64AIClient
from c64ai.config import REPO_ROOT

SAMPLE_DATA = REPO_ROOT / "sample-data"

# Good descriptions make much better analyses: tell the engine what each file holds and how files link.
SAMPLE_DESCRIPTIONS = {
    "requirements.csv": "Product requirements of an EV wallbox, one row per requirement. Key: requirement_id. "
                        "priority is MUST/SHOULD/COULD, status APPROVED/DRAFT.",
    "test_cases.csv": "Test cases, one row per test case. Key: test_case_id. requirement_id links to "
                      "requirements.csv. status is PASSED/FAILED/BLOCKED/NOT_RUN; last_executed is empty if never run.",
    "test_steps.csv": "Steps of the test cases. Key: step_id. test_case_id links to test_cases.csv. "
                      "status per step: PASSED/FAILED/BLOCKED/SKIPPED/NOT_RUN; actual_result explains failures.",
}


def choose_agent(client: C64AIClient) -> agents.Agent:
    """GET /m4ai/api/v2/agents, then pick one."""
    with tui.console.status("Loading agents…"):
        found = agents.list_agents(client)

    def runs(agent: agents.Agent) -> str:
        target = agent.runnable()
        return f"v{target['version']} {target['state'].lower()}" if target else "nothing to run"

    return tui.pick("V2 agents on this stack", found, [
        ("Agent", lambda a: a.title), ("Slug", lambda a: a.slug), ("Runs", runs), ("Description", lambda a: a.description),
    ], what="agent")


def choose_profile(client: C64AIClient) -> engine.Profile:
    """GET /m4ai/api/v2/analysis-engines (health) + .../analysis-engine-profiles/page, then pick one."""
    with tui.console.status("Loading Analysis Engine profiles…"):
        engines = engine.list_engines(client)
        profiles = engine.list_profiles(client)
    unbound = [e.get("engine_id") for e in engines if not e.get("runtime_image_bound")]
    if unbound:
        tui.console.print(f"[yellow]Warning:[/] engine(s) {', '.join(unbound)} have no runtime image: runs will fail "
                          "with IMAGE_UNBOUND_V2.")
    return tui.pick("Analysis Engine profiles", profiles, [
        ("Profile", lambda p: p.title), ("Version", lambda p: p.version), ("Model", lambda p: p.model),
        ("Limits", lambda p: p.limits),
    ], what="Analysis Engine profile")


def choose_function(client: C64AIClient) -> functions.Function:
    """GET /linked-data-api/api/v2/functions, pick one, then GET .../functions/{id} for its parameters."""
    with tui.console.status("Loading functions…"):
        found = sorted(functions.list_functions(client), key=lambda f: (not f.published, f.name))
    chosen = tui.pick("Functions on this stack", found, [
        ("Function", lambda f: f.name), ("Title", lambda f: f.title), ("Version", lambda f: f.version),
        ("State", lambda f: f.state), ("Description", lambda f: f.description),
    ], what="function")
    with tui.console.status("Loading the function's parameters…"):
        return functions.get_function(client, chosen.id)


def ask_parameters(function: functions.Function) -> dict:
    """Asks for every parameter of the function. Graph values are strings, so we send strings."""
    if not function.parameters:
        tui.info("This function takes no parameters.")
        return {}
    tui.info("Parameters (graph property values are strings):")
    return {name: tui.ask(f"  {name}") for name in function.parameters}


def choose_sample_files(default: str = "all") -> list[Path]:
    """Pick one or more of the CSV files in sample-data/."""
    files = sorted(SAMPLE_DATA.glob("*.csv"))
    return tui.pick("Sample data files", files, [
        ("File", lambda p: p.name), ("Rows", lambda p: max(sum(1 for _ in p.open(encoding="utf-8")) - 1, 0)),
        ("What it holds", lambda p: SAMPLE_DESCRIPTIONS.get(p.name, "")),
    ], multi=True, default=default, what="sample file")
