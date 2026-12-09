# Retrieval and contracts, run 2 — 2026-12-09

For John. This is the second report of the day; the first is
[2026-12-09-retrieval-workflow-search](../2026-12-09-retrieval-workflow-search/README.md).

One run, 43 steps, all through the API at `http://127.0.0.1:8700`, on `aieng-local`. That
database is now at AI Engineer release **0.13.1** with Mission Control schema **2.0.1**. Nothing
was submitted or started.

| File | For |
|---|---|
| this README | you |
| [agent-results.json](agent-results.json) | agents: every step's digest, what changed from the run before, the fixes and the files they live in |
| [run/](run/) | each step's request and whole reply (`NN-*.json`), and `summary.json` |
| [before-2.0.0/](before-2.0.0/) | the same run on schema 2.0.0, an hour earlier, for comparison |

Rerun it yourself: `python -m tools.fixtures.graph.retrieval_contract_run --out <folder>`, from
the repository root with the root on `PYTHONPATH`.

## What was fixed

| Problem | Now | Code |
|---|---|---|
| Filtering by an MCP server showed 3 tools as 1 row | `mcp_server` or `provider` filters return the rows themselves: 3 Tavily tools (step 9); Deep Agents capabilities, not one folded row (step 10) | `application/catalog/navigation.py` |
| "site" did not find "website" | new lowest tier `inside a word`: "site" finds `tavily_crawl` and `tavily_map` after the 2 full-text matches (step 7: 2 → 4) | `catalog_find.sql`, schema 2.0.1 |
| A call to a missing workflow also blamed its bindings | one refusal, `NAME_NOT_FOUND` at line 32 (step 27) | `compiler/graph_passes.py` |
| `count_support` over objects passed check, would fail when run | refused at compile: `OPERATOR_INVALID` at line 69, `evidence_key` names a list of objects, the operator needs string IDs (step 29) | `compiler/operator_rules.py` (every operator param that names a row field) |

The 2.0.1 change was approved by you before it was made, and followed DATABASE.md:
- Mission Control 2.0.1 was cut and proven from empty, then repeated with no change.
- The upgrade was proven from each of its 64 earlier versions, 2.0.0 included.
- AI Engineer release 0.13.1 pins it (`agent-engineer-db-contract` `e800944`).
- It was installed on `aieng-local` in place: only Mission Control and the release stamp changed,
  a repeat changed nothing, and `./dev release status` reads at-accepted.
- `aieng-db` (remote) was not touched.

Trade-off: `inside a word` widens totals. "placement file" went from 9 to 21, because "file" sits
inside "profile". The 9 full-text matches still come first, and every inside-a-word row says so
in `basis`.

## Compose, the authoring command

`compose` (an act; a person or an agent may call it; API, MCP and CLI) is what you asked for:
compose and validate without launching.
- It runs `validate` and, when that passes, `check` against the catalog.
- Every finding carries its manifest line.
- It always answers `launched: false`, with `next` saying what to fix or how to launch.

Launching is unchanged and needs you: `submit`, then your `approve`, then `start`. Only a person
can `publish_workflow`, and only for a configuration a person approved. Runbook:
`docs/STAGE-GRAPH-RUNS.md`, "Compose without launching".

## The run

- **Searchable (`orient`)**: 268 rows, the pattern vocabulary in 8 groups.
- **Exact (steps 2–5)**: a skill ref, a workflow ref, an agent profile title and an operator
  title, each first.
- **Full text (6–18)**:
  - tools for "crawl a site";
  - skills for "verify claims citations";
  - workflow patterns `join all`, `loop until carry`, `map item tolerate_failures`,
    `route exclusive`, `placement file`;
  - an example by its topic;
  - a miss and a stop-word query return 0.
- **Describe (19–21)**: a workflow (outline then manifest), a map stage's syntax, an operator's
  schemas.
- **Validate and compose (22–43)**:

| Manifest | Outcome | Lock |
|---|---|---|
| the deep-research fixture (last report) | passed | 27 entries, `sha256:efa3936a…`, the same as before |
| broken on purpose | refused at `validate`: unknown key `instrucion` (rename to `instruction`), export without `form` (allowed values listed), binding to an output that does not exist (nearest offered); each with its line | none |
| missing callee | refused: `NAME_NOT_FOUND`, line 32 | none |
| operator field type | refused: `OPERATOR_INVALID`, line 69 | none |
| the 7 seed workflows | all passed | 5–34 entries each; identical hashes to the before run |

## Human in the loop

Documented as asked, order not decided: [`docs/HUMAN-IN-THE-LOOP.md`](../../../docs/HUMAN-IN-THE-LOOP.md).
It covers both mechanisms:
- **Tool-call approval** (not built): the design, what exists, what is missing.
- **The review node in a workflow** (built): the `checkpoint` stage with signed review.

It also covers launch approval.

## Still open

- `NAME_NOT_FOUND` does not suggest the nearest name (`research-reveiw` → `research-review`).
- `FORECAST_UNAVAILABLE` on every compose: no forecast composer exists yet.
- Not run this time: a full `./dev check` and `./dev accept` 03/08 (memory). Tables (1331),
  `./dev check sql` and `./dev check surfaces` passed after every change.
- Commits on `main`, not pushed: Mission Control `8387a43b`, `22ae6243` and this report;
  agent-engineer-db-contract `e800944`.
