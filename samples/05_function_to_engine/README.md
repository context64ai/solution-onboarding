# 05 · Function → file → Analysis Engine

Execute a DCH function, store its records as a file, and hand that file to the Analysis Engine for an
analysis.

```bash
python samples/05_function_to_engine/main.py
```

This is the pattern for **exact data + flexible analysis**. The function delivers exactly the data you
defined in the knowledge graph. The engine, which has no access to DCH, computes, charts and explains
it.

```
DCH function ──records──▶ <function>.json ──upload + description──▶ Analysis Engine ──▶ answer + files
```

## What happens

1. **Execute** the function: `POST /linked-data-api/api/graph/functions/{slug}?version=0` (see [02](../02_functions/)).
2. **Store** the records as `output/05_function_to_engine/<date-time>/<function>.json`. Keep the file:
   it records exactly what the engine was given.
3. **Describe** it for the engine: function name and version, the parameters, the number of records
   and the column names.
4. **Upload** it and run the analysis (see [04](../04_analysis_engine/)), then ask follow-ups in the
   same session.

## In your own code

```python
import json
from c64ai import C64AIClient, engine, functions

client = C64AIClient()
rows = functions.execute_function(client, "failed-test-steps")
session = engine.EngineSession(client, engine.list_profiles(client)[0])
session.add_file("failed-test-steps.json", json.dumps(rows).encode(),
                 f"JSON array of {len(rows)} failed or blocked test steps from the DCH function "
                 f"'failed-test-steps'. Columns: {', '.join(rows[0])}.", "application/json")
result = session.ask("Group the failures by root cause and suggest what to fix first.")
```

## Tips

- Send JSON for nested values and CSV for flat tables. The engine reads both with pandas.
- Several functions can feed one session: add one file per function result.
- Values from the graph are often strings (`"3"`). Say so in the description; the sample does.
- Large results: the engine reads files of many MB, but a function that aggregates in Cypher is
  faster and cheaper than letting the engine aggregate millions of rows.
