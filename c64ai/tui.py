"""Small terminal UI helpers (rich): banner, numbered pickers, prompts, live progress, error handling.
Nothing here talks to DCH. The samples stay readable because the UI lives here."""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table
from rich.text import Text

from c64ai.client import ApiError
from c64ai.config import REPO_ROOT, Settings, load_settings
from c64ai.feedback import Line

console = Console()

Column = tuple[str, Callable[[Any], Any]]


def banner(title: str, subtitle: str, settings: Settings | None = None) -> None:
    settings = settings or load_settings()
    if settings.mock:
        where = "[black on yellow] OFFLINE MOCK MODE [/] canned answers, no DCH needed (C64AI_MOCK=1)"
    else:
        where = f"[dim]Stack[/] {settings.base_url}   [dim]User[/] {settings.username}"
    console.print(Panel(f"[bold]{title}[/]\n{subtitle}\n\n{where}", border_style="cyan", padding=(1, 2)))


def section(title: str) -> None:
    console.rule(f"[bold cyan]{title}", align="left")


def info(text: str) -> None:
    console.print(f"[dim]{text}[/]")


# ---------------------------------------------------------------------------------------------
# Pickers and prompts
# ---------------------------------------------------------------------------------------------

def pick(title: str, items: Sequence[Any], columns: list[Column], *, multi: bool = False,
         default: str | None = None, what: str = "item") -> Any:
    """Shows a numbered table and returns the chosen item (or list, when multi=True).
    Type a number, several numbers ("1,3"), "all", or any text to filter the list."""
    if not items:
        console.print(f"[red]No {what} available on this stack.[/] Create one in the DCH UI first.")
        raise SystemExit(1)
    if len(items) == 1 and not multi:
        console.print(f"[dim]Only one {what} available:[/] [bold]{columns[0][1](items[0])}[/]")
        return items[0]
    shown = list(items)
    while True:
        table = Table(title=title, title_justify="left", title_style="bold", header_style="dim", show_lines=False)
        table.add_column("#", justify="right", style="cyan")
        for name, _ in columns:
            table.add_column(name, overflow="fold")
        for number, item in enumerate(shown, 1):
            table.add_row(str(number), *[_cell(get(item)) for _, get in columns])
        console.print(table)
        hint = "Pick a number" + (" (several: 1,3 · all)" if multi else "") + " or type to filter"
        answer = Prompt.ask(hint, default=default, console=console) or ""
        answer = answer.strip()
        if multi and answer.lower() == "all":
            return shown
        numbers = [n for n in re.split(r"[,\s]+", answer) if n]
        if numbers and all(n.isdigit() and 1 <= int(n) <= len(shown) for n in numbers):
            chosen = [shown[int(n) - 1] for n in numbers]
            return chosen if multi else chosen[0]
        matches = [i for i in items if answer.lower() in " ".join(str(get(i)) for _, get in columns).lower()]
        if not matches:
            console.print(f"[yellow]Nothing matches “{answer}”. Showing everything.[/]")
            shown = list(items)
        elif len(matches) == 1 and not multi:
            console.print(f"[dim]→[/] [bold]{columns[0][1](matches[0])}[/]")
            return matches[0]
        else:
            shown = matches


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    text = " ".join(text.split())
    return text if len(text) <= 70 else text[:69] + "…"


def ask(prompt: str, default: str | None = None) -> str:
    return (Prompt.ask(f"[bold]{prompt}[/]", default=default, console=console) or "").strip()


def confirm(prompt: str, default: bool = True) -> bool:
    return Confirm.ask(prompt, default=default, console=console)


# ---------------------------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------------------------

def markdown(title: str, text: str | None, style: str = "green") -> None:
    console.print(Panel(Markdown(text or "_(empty)_"), title=title, title_align="left", border_style=style,
                        padding=(1, 2)))


def records(rows: list[dict], title: str = "Records", limit: int = 15) -> None:
    """A table of function records (first `limit` rows, columns of the first row)."""
    if not rows:
        console.print("[yellow]No records.[/]")
        return
    keys = list(rows[0].keys()) if isinstance(rows[0], dict) else ["value"]
    table = Table(title=f"{title} ({len(rows)} rows)", title_justify="left", header_style="bold")
    for key in keys[:8]:
        table.add_column(str(key), overflow="fold", max_width=40)
    for row in rows[:limit]:
        values = [row.get(k) for k in keys[:8]] if isinstance(row, dict) else [row]
        table.add_row(*[_cell(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for v in values])
    console.print(table)
    if len(rows) > limit:
        info(f"… {len(rows) - limit} more rows")


def key_values(title: str, values: dict) -> None:
    table = Table(title=title, title_justify="left", show_header=False, box=None, padding=(0, 2))
    table.add_column(style="dim", no_wrap=True)
    table.add_column(overflow="fold")
    for key, value in values.items():
        if value not in (None, "", [], {}):
            table.add_row(str(key), " ".join(str(value).split()) if not isinstance(value, Text) else value)
    console.print(table)


def output_dir(sample: str) -> Path:
    folder = load_settings().output_dir / sample
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def run_folder(sample: str) -> Path:
    """A fresh folder per run of a sample, output/<sample>/<date-time>/, so results of runs never mix."""
    folder = output_dir(sample) / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def save_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return path


def relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------------------------
# Live progress
# ---------------------------------------------------------------------------------------------

class LiveFeed:
    """Prints one line per meaningful event while a spinner shows the latest activity.

        with LiveFeed(AgentFeed()) as on_event:
            agents.run_agent(client, agent, prompt, on_event=on_event)
    """

    def __init__(self, feed: Any, *, raw: bool = False):
        self.feed = feed
        self.raw = raw  # also print sequence + raw event type (sample 07)
        self.started = time.time()
        self.status = console.status("Starting…", spinner="dots")

    def __enter__(self) -> Callable[[dict], None]:
        self.started = time.time()
        self.status.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.status.stop()

    def __call__(self, event: dict) -> None:
        line: Optional[Line] = self.feed.describe(event)
        elapsed = f"[dim]{time.time() - self.started:6.1f}s[/]"
        if self.raw:
            kind = event.get("event_type") or event.get("kind") or (event.get("payload") or {}).get("kind")
            console.print(f"{elapsed} [dim]#{event.get('sequence', '?'):<4} {kind}[/]")
        if line is None:
            return
        detail = f"  [dim]{line.detail}[/]" if line.detail else ""
        style = line.style or "default"
        console.print(f"{elapsed} {line.icon} [{style}]{line.text}[/]{detail}", highlight=False)
        self.status.update(f"{line.text}…")


# ---------------------------------------------------------------------------------------------
# Running a sample
# ---------------------------------------------------------------------------------------------

def run(main: Callable[[], None]) -> None:
    """Runs a sample with a friendly message for missing settings, API errors and Ctrl+C."""
    settings = load_settings()
    if settings.missing:
        console.print(Panel(
            "Missing settings: [bold]" + ", ".join(settings.missing) + "[/]\n\n"
            "Copy [bold].env.example[/] to [bold].env[/] in the repository root and fill it in,\n"
            "or try the samples offline first:  [bold]C64AI_MOCK=1 python run.py[/]",
            title="Configuration", border_style="yellow"))
        sys.exit(2)
    try:
        main()
    except ApiError as error:
        console.print(f"\n[bold red]API error:[/] {error}")
        if error.hint:
            console.print(f"[yellow]Hint:[/] {error.hint}")
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        console.print("\n[dim]Stopped.[/]")
        sys.exit(130)
