# 02 · Functions

List the functions published in DCH, pick one, fill in its parameters, execute it and save the records
as JSON and CSV.

```bash
python samples/02_functions/main.py
```

A **function** is a versioned, parameterised graph query (Cypher) that someone published in DCH. The
same parameters always return the same records, so use functions when you know which data you need:
KPIs, tables, lookups, or the input for an analysis (see [05](../05_function_to_engine/)).

## What happens

| Step | Call |
|---|---|
| List | `GET {base}/linked-data-api/api/v2/functions?page=1&pageSize=50` |
| Detail (query + parameter names) | `GET {base}/linked-data-api/api/v2/functions/{id}` |
| Execute | `POST {base}/linked-data-api/api/graph/functions/{slug}?version=0` with body `{"parameters": {...}}` |
| Execute (alternative) | `POST {base}/linked-data-api/api/v2/functions/{id}/execute?version=0` (set `C64AI_FUNCTIONS_PATH=v2`) |

`version=0` runs the latest **published** version. To run a draft, pass its version number explicitly.
The sample does this for you and warns you.

The list does not include the query or the parameters, so the sample reads the detail of the function
you pick. Parameters are a list of names; the sample asks for each one.

## In your own code

```python
from c64ai import C64AIClient, functions

client = C64AIClient()
rows = functions.execute_function(client, "uncovered-requirements", {"priority": "MUST"})
```

## Tips

- **Graph values are strings.** DCH stores imported properties as strings, so pass `"3"`, not `3`, and
  convert numbers in your code (`int(row["test_cases"])`). In Cypher use `toInteger()`/`toFloat()`.
- An empty result is not an error. Check the parameter spelling and the labels (they may be prefixed,
  for example `myproject_Requirement`).
- With the [sample data](../../sample-data/) loaded, create the four functions listed in
  [sample-data/README.md](../../sample-data/README.md#suggested-functions) to get exactly what the
  mock mode shows.
