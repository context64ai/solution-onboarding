"""Start here: pick a sample by number and run it.

    python run.py                    against the DCH configured in .env
    C64AI_MOCK=1 python run.py       offline, against a built-in mock (no DCH needed)
"""

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from c64ai import tui  # noqa: E402


def samples() -> list[tuple[str, str, Path]]:
    found = []
    for folder in sorted((ROOT / "samples").iterdir()):
        main = folder / "main.py"
        if main.exists():
            doc = ast.get_docstring(ast.parse(main.read_text(encoding="utf-8"))) or ""
            title, _, summary = doc.splitlines()[0].partition(":") if doc else (folder.name, "", "")
            found.append((title.replace("Sample ", ""), summary.strip(), main))
    return found


def main() -> None:
    tui.banner("C64AI stack · samples", "Each sample is one folder with a main.py and a README.md. Pick one to run it.")
    while True:
        title, _, script = tui.pick("Samples", samples(), [("Sample", lambda s: s[0]), ("What it shows", lambda s: s[1])],
                                    what="sample")
        subprocess.run([sys.executable, str(script)], cwd=ROOT)
        if not tui.confirm("\nBack to the list?", default=True):
            break


if __name__ == "__main__":
    tui.run(main)
