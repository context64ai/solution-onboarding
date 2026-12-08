# 06 · HTML report from a template

Every new session starts with the same HTML template and the same prompt (your house rules). The
Analysis Engine turns the data into a finished, self-contained HTML report. Follow-ups change the
report.

```bash
python samples/06_html_report/main.py
```

| File | Role |
|---|---|
| [`report-template.html`](report-template.html) | The look: CSS plus `<!-- SLOT:name … -->` comments that say what goes where and in which markup |
| [`session-prompt.md`](session-prompt.md) | The rules: fill every slot, keep the CSS, no JavaScript or external resources, numbers only from the data, write `/workspace/outputs/report.html` |
| `main.py` | Starts the session with both and sends follow-ups |

## What happens

```
session start   upload report-template.html + the data (sample CSVs, or a function result)
                instructions = session-prompt.md + "## Request" + what you asked for
                       │
                       ▼
                outputs/report.html  →  output/06_html_report/<date-time>/turn-1/outputs/report.html  →  browser

follow-up       same session: the engine still has the template, the data, its own script and the
                conversation, so you send only the change ("add a section per owner team")
                       │
                       ▼
                turn-2/outputs/report.html
```

On the test stack, the first turn took about 90 s. The engine wrote a pandas script, filled all eight
slots, left the style untouched and checked the HTML before it answered.

## Make it your own

- **Look**: change the CSS and the sections in `report-template.html`. Keep a `SLOT` comment for each
  part the engine should write, and describe the expected markup inside the comment. That is the
  contract the engine follows.
- **Rules**: change `session-prompt.md` for your audience, language, number formats or confidentiality
  notes.
- **Data**: any files or function results. Describe each one (see [04](../04_analysis_engine/)).

The same pattern works for other fixed formats: a Markdown status report, a CSV in a target layout, or
a JSON file for another system. Upload the template, state the rules once per session, and send only the
changes after that.

## Tips

- The prompt goes with the **first** turn only. The session remembers it, and the follow-up
  instructions refer to it.
- When the report must be *exactly* reproducible (same layout every week), let the engine keep the
  script it wrote (`outputs/build_report.py` on the test stack) and ask it to rerun that script on new
  data.
