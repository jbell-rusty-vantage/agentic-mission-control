# Fixture C: the check run after the fixes (FV-D268) — completed and accepted (2026-12-10)

Run `e6956bf3-08f5-5e50-8c99-7ce72b9505b6`, approved by John ("I approve everything"), 18:55:46 to
18:56:04Z, `completed`, output accepted on attempt 1. A **fresh** Claude Code subagent (Opus 5.5),
given only the coordinator skill and its own agent credential (`belllabs-local-fixture-c`), did
every step through Mission Control ([call-log.jsonl](call-log.jsonl), 48 calls; [manifest.yml](manifest.yml)).
Evidence by `./dev evidence`: [run/transcript.md](run/transcript.md), [run/receipt.json](run/receipt.json).

## What it proves

| Fixed (FV-D268) | Shown here |
|---|---|
| a list flag on `missionctl` | `find --families workflow`, repeated `--kinds` |
| `compose` over the HTTP API with `manifest` in the JSON body | passed at once (after one `/v1/reads` try, which now names `/v1/acts`) |
| a money ceiling can be used | USD 3 in the manifest; `start` allocated it under John's sponsor policy ($10, set over the API) |
| the plan names bindings and the ceiling | "receives `inputs.question` through `question`: inline"; "a money ceiling of USD 3" |
| a delegated agent reads the record of its run | `list_entries` (run and session), `open`, `read_output_*`: 41 entries read |
| Sonnet 5.5 in the seed | `model:claude-sonnet-5-5@1` |

## The run

One agent stage, Sonnet 5.5, `harness_profile:sandbox-default@1`, `mcp_server:tavily@2`. Three model
calls (50,940 input tokens, 25,164 of them cache reads; 946 output), about **$0.06–0.08**. Tools:
`tavily_search` ×1, `tavily_extract` ×2, then `submit_output`. Answer (885 B, 98 words): the
Temporal Go SDK v1.53.0 adds experimental time skipping (v2) and Nexus APIs, with the caveat that
the releases list page still showed v1.52.0. Every cited URL is one the agent's Tavily calls
returned, and each claim is in that result's body.

## Gaps it still reports (for the refactor plan)

- The launch plan names the MCP server, not its tools, nor the harness's own tools and middleware.
- A contract cannot check words or citations; only `max_bytes` was enforced.
- `list_entries` pages by a character budget and cannot filter by kind (24 of 41 entries are points).
- An inline input's opening message is recorded with `role: system`.
- Tavily's own usage and cost are not in the record.
