# Capability choices: how they are stored, how they materialize, and the component seed

This page answers three questions for anyone choosing agent skills and MCP servers for a workflow. Where does a choice live? What becomes of it inside a Deep Agents sandbox? How do the common components get into a catalog, and how do they get there again? It ends with what happens today when a newer version of a chosen skill appears. Paths are relative to this repository. Line numbers are those of main at 971b6190.

## 1. Storage: a choice is a pinned catalog row

**One row per exact version.** Every skill, MCP server, profile, hook and model version is one row of `catalog_item` (`packages/mission-control-db-contract/tables/catalog_item.sql`), keyed by tenant, kind, item and version. The row holds:

- `ref` (`kind:item@version`) and `hash`. The hash is the SHA-256 of the canonical `{body, ref}` document (`read_item_file`, `src/mission_control/domain/catalog/catalog_items.py`).
- `state`: `active`, `retired` or `revoked`.
- `admitted` and `runnable`.
- An MCP server's `tool_definitions` and `definitions_hash`.
- `footprint`, `publisher_id` and timestamps.

**Versions never change.** `put_catalog_item` (`functions/put_catalog_item.sql`) inserts with `ON CONFLICT DO NOTHING`. The same ref with the same hash answers `created: false`. The same ref with different bytes is refused with `ITEM_VERSION_EXISTS`. Any change is a new version.

**Tenant and visibility.** Every function checks `current_tenant()`. A caller sees an item only when `catalog_item_granted` (`functions/catalog_item_granted.sql`) passes: the principal is live, and either its `catalog_items` list is null (the owner) or the list names `kind:item`. A scoped agent's put is refused as `ITEM_NOT_FOUND` outside its grant.

**Admission.** `ItemStore.put` (`src/mission_control/application/catalog/items.py`, about line 192) stores `admitted = true` when the last actor is a person, and `false` when it is an agent. `catalog_import` follows the same rule (`CatalogImport`, `application/catalog/importing.py`): a person's import is admitted and an agent's is not. `catalog_admit` (`functions/admit_catalog_item.sql`) can be called only by a person. It sets `admitted` and writes an `item_admitted` audit row. Search, compose and runs use only active, admitted items.

**Remote MCP definitions.** An MCP server item names a URL. Its `headers` map a header to a secret *name*, for example `Authorization: firecrawl_api_key`. A put either carries `tool_definitions` or the API probes the server's `tools/list` (`ItemStore._probe_tool_definitions`). The probe resolves the header from the tenant secret store. `catalog_approve_tools` re-pins what the server serves now, and only the owner can call it.

**Moving names.** `kind:item@latest` is resolved by `resolve_catalog_ref` → `resolve_latest_of` (`internal/resolve_catalog_ref.sql`). That picks the newest version by `version_key`, preferring active and admitted rows. Verified on 2026-12-14: `skill:knowledge-research@latest` resolved to `@1.2.0` (hash `sha256:888d3ed…`), not the vendored `@1`.

**Imports.** `catalog_import source=<name>` reads a source configured in the API's sources file (`MC_IMPORT_SOURCES_FILE`, read once at start; `adapters/local/import_sources.py`). The `knowledge-skill-catalog/v2` reader takes `manifest.json` and each skill folder. `plan_skills` (`domain/catalog/import_plan.py`) turns each skill into `skill:<id>@<version>` with body `{files, source: {collection}}`. It then puts each one under its own request id. `./dev up` writes that file when a Knowledge Services checkout sits beside the repository (`write_import_sources`, `tools/dev/stack.py`, about line 266).

**Shipped and development seeds.** `SeedLoader` (`application/catalog/seed.py`) loads `application/workflow/seed_items` and, outside production, `MC_SEED_DIR` at API start. The component seed below is not loaded that way. It goes through the catalog API.

## 2. Materialization: from a stage's refs to a running session

Take a stage that names `agent_profile`, `harness_profile` and `environment.capabilities` (`skill:`, `mcp_server:`, `plugin:`).

1. **Layering.** `LAYER_ORDER` (`domain/engine/compiler/layer_rules.py:40`) runs built-in → instruction part → agent profile → harness profile → workflow profile → … → stage. `combine` (:123) has three rules:
   - single values: the nearest layer wins;
   - lists add up, and a nearer layer may drop entries;
   - authority settings may only narrow (`ENVIRONMENT_WIDENED`).

   `capabilities` is an authority setting, so a stage can narrow what its profile gives but never widen it (`CapabilitiesSetting`, `domain/agents/agent_fragments.py`). Only `skill:`, `mcp_server:` and `plugin:` refs are accepted. `plugin` is `KIND_NOT_AUTHORED not_built`.
2. **Lock.** `resolve_names` (`names_and_lock.py:173`) resolves every name once against the catalog. It writes a `LockEntry(written, exact, hash, tool_definitions, footprint)` for each (:216). The compose reply returns the lock hash. The launch approval binds it.
3. **Effective configuration.** `build_agent_config` (`domain/agents/agent_configuration.py:535`) reads only locked items (`LockedItems`, :381). `_capabilities` (:406) yields:
   - `ConfigSkill(ref, hash, name, files)`, carrying every file of the skill body;
   - `ConfigMcpServer(url, headers, tools, definitions, definitions_hash)`. The definitions are the *pinned* ones from the lock.

   Hooks (`_hooks`, :450), the sub-agent roster (`_roster`, :472), harness `features` and `stage_sandbox` are added. Instruction parts and the stage instruction become `standing_text` (:321), the system prompt.
4. **Skills become files.** On the first turn, `drive._input` (`adapters/providers/deep_agents/drive.py:72`) writes each file of each skill to `/skills/<name>/<path>` in the sandbox. It refuses any input that targets `/skills/`. `materialize` (`materializer.py:75`) checks each skill's name, its `SKILL.md` and its paths, then builds `create_deep_agent(..., skills=["/skills/"])` (:180). That lets Deep Agents' SkillsMiddleware read them through the sandbox backend.
5. **MCP servers become tools, called from the worker.** `mcp_tools` (`adapters/providers/deep_agents/mcp_tools.py:64`) does three things:
   - recomputes the definitions hash and requires it to equal the sealed one;
   - requires the item's `tools` to be a subset of its definitions;
   - builds one LangChain `StructuredTool` per tool, named `mcp__<server>__<tool>`, with the pinned `input_schema`.

   `McpServerClient.call` (`adapters/mcp/mcp_server_client.py:146`) makes the call from the **worker** over Streamable HTTP, never from the sandbox. At session start, `prepare_session` (`application/engine/session_activities.py:251`) calls `check_session_definitions` (`session_definitions.py:19`). That probes the live server and refuses `REMOTE_DEFINITIONS_CHANGED` when a pinned tool was added, removed or changed. Only the tools the item lists are compared.
6. **Secrets.** `secret_names` (`domain/agents/secret_names.py:9`) collects the model's `key` and every MCP header value. `SessionActivities.keys` (:143) resolves them from the tenant store once per activity and records them for redaction. The MCP client adds `Authorization: Bearer <value>` in the worker. **The value never enters the sandbox.** At check time, `SandboxRules._keys` (`domain/sandbox/sandbox_checks.py`) refuses a header secret that is missing or whose hosts do not cover the server's host (`SECRET_NOT_GRANTABLE`). Sandbox-side keys are a different mechanism: a `grants.secrets` entry, added by the exit proxy (`add_headers`, `domain/sandbox/exit_rules.py:128`).
7. **Network, recipe and environment.** `stage_sandbox` (`domain/sandbox/sandbox_configuration.py:90`) gives the sandbox `network` (default `locked`), the recipe (image and setup commands), `sandbox_env`, and `grants.hosts` and `grants.secrets`. A recipe and `sandbox_env` come only from a harness profile.

   Docker (`adapters/sandbox/docker_sandbox.py`) builds the recipe once (`_build`, :298) and starts the sandbox (`start`, :334):
   - a locked sandbox gets `--network none`;
   - a networked one reaches only the exit proxy, which refuses any host not in `grants.hosts` (`judge_name`, `exit_rules.py:70`).

   `hosts_of` (:159) is the union of granted hosts and the MCP server hosts. The launch plan shows these as the hosts the run may reach (`seal_preparation.py:317-318`).
8. **Features, hooks and the kernel.** A harness profile's `features` map to middleware (`features.py:15`): `todo_list`, `model_call_limit` and `tool_call_limit`. Filesystem, sub-agent, summarization and skills middleware are always built by the pinned provider. Hooks become `CatalogHooksMiddleware`. Human-in-the-loop is the kernel's tool approval, driven by a workflow profile's `gated_tool_classes`.

## 3. The component seed

`deployments/component-seed` is the re-ingestible set of the common agent components. `tools/fixtures/graph/component_seed.py` owns it.

| Part | Where | Pinned by |
| --- | --- | --- |
| Seed version and history, what is not an item | `pins.json` `seed` | `SEED_VERSION` (3.2.0, 2026-12-14) |
| Upstream skills: all 6 Tavily, Firecrawl's 13 core and 4 research workflows, Vercel agent-browser, KS research and verification as vendored on 2026-12-09 | `skills/<source>/<skill>` and `LICENSE` | `pins.json` `sources` (repository, commit, licence) and each row's URL and item hash |
| Knowledge Services: all 11 skills of its skill catalog, exactly as `catalog_import source=knowledge_services` makes them (`skill:<id>@<manifest version>`, collection `knowledge-services`) | `import/knowledge_services/` (`manifest.json` and skill folders) | `pins.json` `imports` (commit 05ce570, skill catalog v2, knowledge-db-contract 2.6.0) |
| MCP servers `mcp_server:tavily@2` (5 tools) and `mcp_server:firecrawl@2` (8 tools given to a session, 38 pinned) | `items/mcp_server`, `served/*.json` (recorded `tools/list`, 2026-12-08) | item hash and definitions hash |
| Models (Claude Opus, Sonnet and Haiku 5.5; GPT-6.2 Astra and Sol; GPT-6.1 Terra), the two sandbox recipes, hook, instruction part, deep-research agent profiles, the Terra subagent profile (GH-200), human-in-the-loop workflow profile | `items/<kind>/` | item hash, and the recipe's image digest and download hashes |
| Deep Agents and LangChain middlewares | `pins.json` `provider_components` | `provider:deep_agents@0.7.43` (they are the provider's, not items) |

`.gitattributes` keeps the folder byte-exact, because an item's hash is computed from its bytes.

**Apply it** from the repository root, with the root on the import path and the repository environment. Use an owner `missionctl` profile (a person), the stack's own `server`, and a new receipt file:

```powershell
$env:PYTHONPATH = "$PWD/src;$PWD"
uv run --no-sync python -B tools/fixtures/graph/component_seed.py check
uv run --no-sync python -B tools/fixtures/graph/component_seed.py provision `
  --owner-profile <home>/.missionctl/<installation>.json `
  --out evidence/seed/component-seed-<installation>-<date>.json `
  --authorized-by "<person, date, where they said so>"
```

`provision` takes these steps:

1. It runs `check`: every body through the catalog's own validator, and every hash equal to `pins.json`.
2. For each import source, it asks `catalog_import ... dry_run=true`. When the installation's source offers exactly the pinned bytes, it imports through `catalog_import`. Otherwise it puts the identical documents with `catalog_put`, and the receipt says why. Either way the rows are the same. A later `catalog_import` on a configured installation answers `unchanged`.
3. It puts every other item with `catalog_put`. An MCP server is put with its recorded `tool_definitions`, so applying the seed never calls a vendor.
4. It reads each item back with `catalog_show`. It calls `catalog_admit` for any item that is not admitted, for example one an agent put earlier. It requires the hash, `active`, `admitted` and `runnable`.
5. It writes the receipt: seed version, API, caller, `authorized_by`, and per item the route, `created` and flags.

A repeat answers `created: false` for every item, under the same per-item request ids. Nothing is retired unless `--retire-superseded` or `--retire-stand-ins` is given. Retiring is one-way.

In the [isolated cloud backend](CLOUD.md) use the live profile's explicit tenant importer. For a conventional local installation, store each MCP server's secret before use with `./dev secrets push tavily_api_key firecrawl_api_key`. The values come from `.env` by `deployments/local/secrets.toml`. For a stack whose profile lives in an isolated home, set `USERPROFILE` and `HOME` to that home and pass `--profile`.

**Change it.** Bump `SEED_VERSION` and add a history row in `SEED_RECORD`. Run `vendor --<source> <checkout at pin>` for an upstream skill source, `vendor-import --knowledge_services <checkout at pin>` for an import source, or `vendor` alone after editing `items/`. Then run `check`. A changed item is a new item version, never an edited one.

**What the seed cannot hold as an item** (`pins.json` `seed.not_items`):

- **Middlewares and hooks of Deep Agents.** They are the provider release's own, switched on by a harness profile's `features`.
- **Plugins.** These are `KIND_NOT_AUTHORED not_built`.
- **Stdio MCP servers** such as Playwright MCP or a local firecrawl-mcp. An `mcp_server` is a remote HTTP URL called from the worker. Browser interaction is therefore the agent-browser skill plus the research recipe's CLI.
- **Exa.** There is no key in `.env` or the secrets map, and no recorded probe.
- **Skill CLIs in the sandbox.** The Firecrawl skills tell the agent to run the `firecrawl` CLI or `npx firecrawl-cli`. No recipe installs it. `sandbox-default` is locked. `sandbox-research` is networked, but no seed item grants a host, so the exit refuses `api.firecrawl.dev`, npm and every page agent-browser would open until a workflow or profile adds `grants.hosts` (and `grants.secrets` for the Firecrawl key). The MCP tools work without that, because they run in the worker.

Receipts: `evidence/seed/`. The first application to the retained local stack (8704, tenant 885bc40b) is `component-seed-belllabs-local-2026-12-14.json`, authorized by John on 2026-12-14.

## 4. "A newer version of a chosen skill": what exists and what is missing

**Decided.**

- FV-D19 says bringing in the latest version of something already in the catalog is a required case.
- FV-D114 permits the newest version of an outside skill, plugin or MCP server.
- FV-D115 (directive SD-99, sharpened by SD-146) settles following. A workflow may declare per item that it *follows* the newest version. Each recurrence then resolves the newest admitted version into its own lock and records it. A version that widens what the item may do (a new key, a new network host, a new tool with an effect) waits for a person, who is shown the difference. Anything not followed moves only by a person's edit, a new check and a new approval.

All of these are in `belllabs-design/platform/mission-control/interviews/sessions/FV-S1/ANSWERS.md` and the card `shared/interviews/features/mc/mc.catalog-selection.md`.

**Built today.**

- A manifest may name `kind:item@latest`. Compose resolves it once to the newest admitted version and locks the exact ref and hash. Approval binds that lock. A newer version later changes nothing until someone composes again, gets a new lock hash and has the new plan approved.
- `workflow.follows: [{item: <kind:item@latest>, min_age_hours}]` is validated (`FOLLOW_INVALID`: `not_moving`, `kind`, `twice`, `not_used`; `agent_checks.py`). The launch plan states it (`follows_lines`, `agent_configuration.py:333`; default 24 hours).
- `catalog_item.footprint` exists and is carried into the lock.
- A pinned MCP server whose served tools changed is refused at session start (`REMOTE_DEFINITIONS_CHANGED`). `catalog_approve_tools` is the person's re-pin.

**Missing.**

- Nothing tells a person or agent that a newer version exists. `catalog_find`, `catalog_describe` and compose give no "newer admitted version" notice. Compose with `@latest` gives no warning naming the version it chose.
- No recurrence re-resolution of followed items.
- No footprint computation or comparison, so no "widens" test.
- No decision or HITL request that offers the upgrade with its difference and records the answer.
- No publisher policy.
- For a followed MCP server, changed definitions are refused rather than taken as its newest version.

The upgrade prompt would sit at compose, or at a recurrence, as a typed request to the person. It would carry the old and new ref, hash, and footprint difference, and the answer would lead to a new lock and approval. This is documented only, not built.
