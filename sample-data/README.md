# Sample data: requirements, test cases, test steps

Three small CSV files about a fictional **EV wallbox** (a home charger). They are linked by ID columns,
and they hide a few findings, so every sample has something real to find. Upload them to DCH, connect
them, and the samples' default questions work against your own graph.

| File | Rows | Key | Links to |
|---|---|---|---|
| [`requirements.csv`](requirements.csv) | 24 | `requirement_id` | |
| [`test_cases.csv`](test_cases.csv) | 27 | `test_case_id` | `requirement_id` → requirements |
| [`test_steps.csv`](test_steps.csv) | 64 | `step_id` | `test_case_id` → test cases |

```
Requirement ◀──VERIFIES── TestCase ──HAS_STEP──▶ TestStep
```

## Columns

**requirements.csv**: `requirement_id`, `title`, `description`, `category` (Safety, Electrical,
Connectivity, Security, …), `priority` (MUST 14 · SHOULD 9 · COULD 1), `status` (APPROVED 22 · DRAFT 2),
`source` (standard or stakeholder), `owner_team`

**test_cases.csv**: `test_case_id`, `requirement_id`, `title`, `test_level` (Component, Integration,
System, Field), `method` (AUTOMATED, MANUAL), `environment`, `status` (PASSED 22 · FAILED 3 · BLOCKED 1 ·
NOT_RUN 1), `last_executed` (empty if never run), `owner_team`

**test_steps.csv**: `step_id`, `test_case_id`, `step_number`, `action`, `expected_result`,
`actual_result`, `status` (PASSED, FAILED, BLOCKED, SKIPPED, NOT_RUN)

## Load them into DCH

The menu names depend on your DCH version. The steps are always the same:

1. **Upload** the three files as a file data source.
2. **Map each file to a target entity**: `Requirement`, `TestCase` and `TestStep`, with the business
   keys `requirement_id`, `test_case_id` and `step_id`. Every column becomes a property.
3. **Connect** them through the ID columns:
   - `test_cases.requirement_id` → `Requirement.requirement_id`, as `TestCase -[VERIFIES]-> Requirement`
   - `test_steps.test_case_id` → `TestCase.test_case_id`, as `TestCase -[HAS_STEP]-> TestStep`
4. **Ingest**, then check in the graph explorer: 24 + 27 + 64 nodes, 27 `VERIFIES` and 64 `HAS_STEP`
   relationships.

Two things to check afterwards, because every Cypher query depends on them:

- **Labels may be prefixed** by the import (for example `wallbox_Requirement`), and the relationship
  direction or name may differ. Run `python tools/discover.py` or look in the graph explorer, then adapt
  the queries below.
- **All values are strings**: `step_number` is `"2"`, not `2`. Sort with `toInteger()`, and pass
  parameters as strings.

## Suggested functions

Create these four functions in DCH. With them, samples 02, 05 and 06 show on your stack what the offline
mock shows. Publish each one so it runs with `version=0`.

**`requirement-coverage`**: every requirement with its number of test cases and a coverage status. No
parameters.

```cypher
MATCH (r:Requirement)
OPTIONAL MATCH (t:TestCase)-[:VERIFIES]->(r)
WITH r, collect(t.status) AS statuses
RETURN r.requirement_id AS requirement_id, r.title AS title,
  r.priority AS priority, size(statuses) AS test_cases,
  CASE WHEN size(statuses) = 0 THEN 'UNCOVERED'
       WHEN 'FAILED' IN statuses THEN 'FAILING'
       WHEN all(s IN statuses WHERE s = 'PASSED') THEN 'VERIFIED'
       ELSE 'NOT_VERIFIED' END AS coverage_status
ORDER BY requirement_id
```

**`uncovered-requirements`**: requirements without any test case. Parameter `priority`: MUST, SHOULD,
COULD or ALL.

```cypher
MATCH (r:Requirement)
WHERE NOT (:TestCase)-[:VERIFIES]->(r)
  AND ($priority = 'ALL' OR r.priority = $priority)
RETURN r.requirement_id AS requirement_id, r.title AS title, r.priority AS priority,
  r.category AS category, r.owner_team AS owner_team
ORDER BY requirement_id
```

**`tests-for-requirement`**: the test cases and steps of one requirement. Parameter `requirement_id`,
for example `REQ-001`.

```cypher
MATCH (t:TestCase)-[:VERIFIES]->(r:Requirement {requirement_id: $requirement_id})
OPTIONAL MATCH (t)-[:HAS_STEP]->(s:TestStep)
RETURN t.test_case_id AS test_case_id, t.title AS title, t.status AS status,
  s.step_number AS step, s.action AS action, s.expected_result AS expected,
  s.actual_result AS actual, s.status AS step_status
ORDER BY test_case_id, toInteger(step)
```

**`failed-test-steps`**: every failed or blocked step with its test case and requirement. No
parameters.

```cypher
MATCH (r:Requirement)<-[:VERIFIES]-(t:TestCase)-[:HAS_STEP]->(s:TestStep)
WHERE s.status IN ['FAILED', 'BLOCKED']
RETURN r.requirement_id AS requirement_id, r.priority AS priority, t.test_case_id AS test_case_id,
  t.title AS test_case, s.step_id AS step_id, s.status AS step_status,
  s.expected_result AS expected_result, s.actual_result AS actual_result
```

For an agent, give it these functions as tools (or let it query the graph) and an instruction such as
*"You answer questions about requirements, their test cases and test steps. Always name the IDs."*

## The answer key

Use this to check an agent, a function or an analysis:

| Finding | Records |
|---|---|
| **Not covered** (no test case): 6 of 24 | REQ-005 (MUST), REQ-012, REQ-017 (MUST), REQ-020, REQ-023 (MUST), REQ-024 |
| **Failing**: 3 | REQ-001 via TC-001 (contactor opened after 128 ms, limit 100 ms) · REQ-004 via TC-005 (derating started only at 74 °C) · REQ-010 via TC-013 (10 A applied after 8.2 s, limit 5 s) |
| **Covered but not verified**: 2 | REQ-013 via TC-017 (BLOCKED: session simulator licence expired) · REQ-015 via TC-019 (NOT_RUN) |
| **Verified** (all tests passed) | 13 of 24 requirements, 8 of the 14 MUST requirements |

In total, 18 of 24 requirements (75 %) have at least one test case, but only 13 (54 %) are verified.
