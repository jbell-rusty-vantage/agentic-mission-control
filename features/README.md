---
type: Guide
title: "Feature maps: where a feature lives, and how to drive it"
description: "The index of Mission Control's feature maps, and how to operate Mission Control from ./dev: the local stack and its seed, driving a workflow run, its evidence, an agent's credential over MCP, a vendor run, the exit codes, and what is not mapped yet."
tags: [mission-control, feature-map, dev, runners, stack]
questions:
  - How do I drive a workflow run end to end and read its outputs?
  - How do I send, watch and record a run with ./dev?
  - How do I keep the evidence of a run, its transcript and receipt?
  - Where does a feature live?
  - What do the exit codes of the runners mean?
  - Which ports and services does the local stack use, and is it running?
  - How does an outside agent connect over MCP, and with which credential?
  - How do I run a workflow on a paid vendor model?
  - Why does my run wait on a person?
  - How do I call Mission Control from the command line with missionctl, and where are its commands and flags?
---
# Feature maps

Start with the [operation index](operations.md) to find an operation by domain, service or SQL dependency.
Its rows come from the same domain bindings as the published registry. Each links to the contract and
the [code map](../docs/CODE-MAP.md). Follow the spine below for the order of a typical workflow.
Use [environment](../docs/ENVIRONMENT.md) to identify a stack and [vocabulary](../docs/VOCABULARY.md)
to distinguish a pending approval, a command receipt, a terminal run and an accepted result.

A feature map follows one feature the way a user meets it, part by part, and names for each part its
operation, its module, the tables it writes, the acceptance file that walks it and the command that
drives it. A map is written by `./dev docs` from its source `features/<map>.toml`, the Operation
registry, `.sdlc/modules.json` and the contract package's SQL (`tools/dev/feature_maps.py`). Never edit
a generated map by hand. Edit the journey TOML or the operation bindings and run `./dev docs`. `./dev check` fails while a map is stale
(`shells.generated`) or names an operation, a `./dev` command, a `missionctl` command or a path that no
longer exists (`features`).

| Map | What it maps |
| --- | --- |
| [spine.md](spine.md) | One workflow checked, launched, run and read back: the spine of steps 1 and 2 |

For a module rather than a feature, read the [code map](../docs/CODE-MAP.md): every module, its paths,
its tests and the command that verifies it.

## The local stack

This is a separate development stack. Before working with real data, [identify the registered stack and data binding](../docs/OPERATING.md). Do not start, stop or reseed a shared stack for this walk.

`./dev up` starts, from `deployments/local/compose.yaml`, PostgreSQL (`127.0.0.1:55432`), Temporal
(`127.0.0.1:7233`, with its own store) and object storage (`127.0.0.1:8333`). It runs the installer
(latest local schema, the first tenant, the owner's `missionctl` profile), then the four processes: api
`127.0.0.1:8700` (the HTTP API and `POST /mcp`), ingress `:8701`, scheduler `:8702` and work `:8703`. A
port that is taken on a first run is replaced by the next free one, written into
`deployments/local/.generated/local.env`, which holds every setting. Each process answers
`GET /healthz` with 200 when ready; its log is `deployments/local/.generated/logs/<process>.log`.

`./dev status` says whether each process answers, which seed api and work read, and which working
tree holds the stack. A machine has one stack: `./dev up` takes its claim (`stack-claim.md` in the
ledger) and refuses while another tree holds it; `./dev down` stops it, keeps its volumes and gives the
claim back; `./dev up --fresh` removes the volumes and the generated files and starts over.

The seed is the catalog of models, schemas and checks that api and work read. `./dev up --seed DIR`
starts both on a fixture's seed, whose scripted model costs nothing; `./dev restart api` or `work`
without `--set MC_SEED_DIR=...` returns that process to the release's shipped seed (unless your shell
sets `MC_SEED_DIR`, which every process started from it inherits). A manifest run on
the wrong seed is refused at `workflow_compose` (a name its catalog lacks), or its stage stops on a fault
(`SCRIPT_INVALID`, a scripted model with no script for the stage) and waits on a person: `./dev
watch` shows `wait_detail: fault`, `./dev record RUN_ID --kind fault` says which. Start again with
`./dev up --seed` on the manifest's own seed.

Knowledge Services' skills come into the catalog through `catalog_import` (`missionctl catalog import
--source knowledge_services [--dry-run]`), which reads only the sources this installation names in
its sources file, `MC_IMPORT_SOURCES_FILE`: `./dev up` writes `deployments/local/.generated/import-sources.toml`
and the setting when a Knowledge Services checkout, with its skills manifest, sits beside the tree,
and leaves a setting that is already there (point it at another folder by editing either). A caller names a
source, never a path. Each skill is put as `skill:<id>@<version>`, with `source: {collection:
knowledge-services}`, under a request id of its own. What an agent imports is not admitted: a person
admits each version with `catalog_admit` (`missionctl catalog admit --ref skill:<id>@<version>`), and
only then do `catalog_find --collection knowledge-services` and a compose that names it see it.

A build clone that must not touch that one stack uses `./dev disposable up|status|proof|down`
instead, from a fresh independent clone: `up` gives the clone its own Compose project, profile and
ports (`deployments/local/.generated/disposable-project`) and refuses a tree that already has stack
files; `status` lists its containers; `proof` runs the worker-kill recovery walk
`tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py::test_ac_2_resume_after_model`
on the scripted model; `down` stops it and keeps its volumes. Run `down` even after a failed proof.

## Drive one workflow run at no cost

The scripted model replaces the vendor model (SD-164), so this costs nothing; CI's acceptance job
drives these commands on every release candidate and every night (`.github/workflows/ci.yml`):

```text
./dev up --seed tests/tables/compiler/fixtures/seed_f0
./dev status
./dev send tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"
./dev watch RUN_ID
./dev record RUN_ID --kind output_submitted
./dev evidence RUN_ID
./dev down
```

`./dev send` prints the run's id. It checks the manifest, submits it, answers the approval yes with the
owner's profile (a person's act via the API), and starts the run. `./dev evidence` writes
`.generated/runs/RUN_ID/`: each output reopened through `run_entry` by its address and re-hashed (SHA-256,
`sha256:<hex>`, and its byte count) against the hash and size its entry records, `transcript.md` and `receipt.json` (units, outputs, recorded usage, and the
cost when a priced receipt is given). The folder outlives the stack, and
`./dev evidence --check .generated/runs/RUN_ID` re-hashes it with no stack.
The checker compares recorded byte counts when present, flags missing or unlisted files and refuses
malformed output rows. A match shows agreement with that local receipt. It does not authenticate the
receipt, judge content or prove admission to Knowledge Services. The six-stage fixture is
`tests/tables/compiler/fixtures/manifests/f1.yaml` on the seed `tests/tables/compiler/fixtures/seed_f1`,
with the inputs `--input topic="agent SDKs" --input scope='{"deep": true, "depth": 3, "vendors":
["acme", "globex"]}'`.

## A run on a vendor model

Only Deep Agents is built. Its model factory builds `kind: scripted` (refused by a production
installation) and `kind: vendor` with `vendor: openai` or `vendor: anthropic`; any other is refused
`MODEL_KIND_NOT_BUILT`. For a vendor run, copy a fixture's seed and give its `<seed>/model/default@1.yaml` the
body `{kind: vendor, vendor: openai, model: <an OpenAI model name>, key: openai_api_key}`. The key is a
secret of the tenant's store, never an environment variable (spec 10, 7.5): store it once with
`missionctl access secret put --name openai_api_key --hosts api.openai.com --json`, the value on standard input
(or `--value-file PATH`), never on a command line. The work process resolves it once in each session
activity, and the check refuses a model whose key the store cannot give. Then `./dev up --seed <that folder>` and `./dev send` as
above. A paid run needs the owner's ceiling, and its transcript beside its receipt (`docs/BUILD.md`,
"Paid fixture transcripts"):
`./dev evidence RUN_ID --out DIR --receipt RECEIPT.json --objective "what it proves"`.

## Without `./dev`: missionctl, the API and MCP

`missionctl <domain> <verb...> --<field> VALUE`, with a manifest's path last, as the map's last column
shows. The command is the operation name's words: `workflow_publish` is `missionctl workflow publish`.
The longest run of leading words that names a command wins, so `missionctl run output body` is
`run_output_body`. A reply prints as its operation's rendered text: a headline, the facts to act on,
`next:` with the exact next commands, and the request id (MCP sends the same text as
`content[0].text`, with operation-form `next` lines). `--json` prints the envelope instead. Every
command also takes `--json`, `--profile <installation>`, `--server` and `--request-id`. Each
operation's command, MCP tool, fields, refusals and worked examples, by domain:
[docs/operations/](../docs/operations/README.md) (written by `./dev docs` from the specs). `missionctl --help` lists every operation with its required flags, and
`missionctl <domain> <verb...> --help` each of its flags; both are generated from the registry's snapshot `.generated/registry.json`,
which `./dev docs` writes (the same list is `skills/mission-control/entries.json`). A field whose value
is an object takes JSON: `missionctl launch submit --workflow-id W --lock-hash L --inputs '{"topic":
"agent SDKs"}' MANIFEST` (PowerShell 7 passes the same single-quoted text unchanged). [Approval](../docs/operations/launch.md#launch_approve) is person-only through the API or confirmation page. Check the approval ID, configuration and plan hashes and renderer version. An agent cannot approve via MCP. Ordinary send can approve and start a run. With `--no-approve` it submits and stops at pending approval without approving or starting.

`missionctl` and `./dev` read the profile `<home>/.missionctl/<installation>.json` that `./dev up`
writes, the owner's (a person); `--profile <installation>-<name>` picks another. For an agent of its own,
`./dev agent NAME` mints a delegated agent credential and writes its profile. Over MCP, the API
process serves `POST /mcp` (Streamable HTTP, one JSON-RPC message a request) with a profile's token as
its bearer token; its tool list holds the operations the caller's kind may call, and never `launch_approve`.
`./dev agent NAME --tool-profile composer|watcher|operator` scopes the agent to one role's tools
(`PROFILES` in `src/mission_control/application/domains.py`: composer finds parts, writes, composes and
submits a workflow; watcher reads runs; operator starts, watches and steers them), expanded to operation
names on its principal row; with no `--catalog-item` it sees its tenant's catalog. Its tools/list holds
those tools alone, each with a title, a description with its refusals, a note and the limits on every
field, and annotations. Grants are immutable: a scoped credential lives 30 minutes, re-mint it with the
same name and profile; another profile needs another name. `./dev check surfaces` holds each profile to
30 tools and 6,000 tokens.

The operation walk proves those pages on the stack: every example of every operation is sent through
`missionctl` and through `POST /mcp` (an operation on neither through the API), each held to its
expected reply or refusal code on both, and the two texts held to being the same, `next` syntax apart.
On a stack `./dev up --seed tests/tables/compiler/fixtures/seed_f0` started (no model cost):
`uv run --no-sync pytest tests/acceptance/operation_walks.py -k part_a -q -s` walks every example that
needs no run; `-k part_b` launches the scripted F0 manifest, approves it as the owner, starts it and
walks the run's reads and control. It prints one row per example (`OPERATION_WALK_REPORT=FILE` writes
them as JSON). The calls are built by the functions that write the pages, so a page shows what the walk
sends; the walk's own values (`WALK_VALUES` in `tests/acceptance/support/example_calls.py`) say where it
sends something else, and why.

Mission Control's own rows are read through its operations (`run_show`, `run_units`, `run_entries`,
`run_entry`, `launch_approval`), not through `./dev db`: its tables are scoped to a tenant, and the stack's
admin login holds no grant on them.

## Exit codes of the runners

| Exit | `./dev` (every command) | For `send`, `watch`, `record`, `evidence` |
| --- | --- | --- |
| 0 | done | `watch`: the run ended completed and accepted |
| 1 | a check failed; for `up`, `down`, `restart` and `agent`, what failed (the stack not up, another tree's claim), named on its line | a refusal; a run that ended otherwise or still runs at `--timeout`; evidence whose bytes disagree |
| 2 | usage, or a check that could not run | usage, such as an `--input` without `=` |
| 3 | the environment is not ready (`./dev setup` has not run, no Docker for `./dev up`) | the stack does not answer, no profile, or no registry snapshot |
| 4 | refused by policy (`./dev db`) | not used |

`missionctl` keeps its own, from the kind of a refusal's code (the registry's `codes`): 0 a reply, 1 a
refusal to mend (`fixable`), 3 one a person must act on (`needs_person`, such as `UNAUTHENTICATED`,
`APPROVAL_REQUIRED`, `BODY_LOST`), 4 a passing outage (`SERVICE_UNAVAILABLE`, `STORE_UNAVAILABLE`,
`WORLD_UNAVAILABLE`), 5 `INTERNAL_ERROR`.

## Outside the core map

| What | Why |
| --- | --- |
| Draft validation and component discovery | [Compose and fit](../docs/operations/workflow.md) check a supplied definition or stage. [Catalog discovery](../docs/operations/catalog.md) finds components. These operations alone do not author a workflow from a goal. |
| Knowledge Services | [Stage bindings and receipts](../docs/STAGE-GRAPH-RUNS.md) and the [integration boundary](spine.md#knowledge) |
| Stopping a run | [control_stop](../docs/operations/control.md#control_stop) lets a person request a durable stop via API or CLI. Check the eventual outcome separately. |
| Schema-workspace materialization, the LangGraph Agent Server, the Selection Workspace, lanes | Deleted in the refactor (02, 17.3): not in this repository. Read the old code with `git show` ([repository history](../docs/REPOSITORY-HISTORY.md)) |
| Data planes (`./dev planes`, `./dev db`) | Build tooling, not a feature of the product: `tools/dev/planes.toml` |
| The build protocol (`./dev check`, `accept`, `gate`, `cut`) | In [BUILD](../docs/BUILD.md) and `./dev --help` |

## When a map is made

A step's feature maps and runners are made when its parts near full function, by the last issue before
that step's gate, and never before the part works ([BUILD](../docs/BUILD.md#feature-maps)).
