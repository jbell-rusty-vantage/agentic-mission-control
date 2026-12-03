---
type: Guide
title: "The handoff page of the build"
description: "Which issue of Mission Control's build closed last, which is next, and what waits for John. Written at each issue's close (specification 02, A9 step 8)."
tags: [mission-control, build, handoff]
---
# The handoff page of the build

What a later session must know when an issue closes: which issue closed, which is next, and what waits for
John (specification 02, A9 step 8; R-02-54). The working notes stay in the ledger, `.ledger/<side>/build/`;
this page is what lasts. Start a session at [BUILD](BUILD.md).

## MCB-12 · Execute and record a sealed workflow

On December 2, the owner approved retained F0 seal `B6FFB1VN` as rendered. The delegated agent
started run `aeb78583-6a1e-5345-9055-fb1d73d533d4` through the API. Three seconds later,
`show_run` returned `ended`, `completed` and `accepted: true`. Both units used the scripted
Deep Agents 0.7.43 adapter. The two blob readbacks matched their accepted hashes, and each
PostgreSQL session held 19 consecutive entries from `session_started` through `session_ended`.
[Retained approval, run, outputs and session records](../evidence/proofs/MCB-12-f0.json)

| Accepted output | Bytes | SHA-256 |
| --- | ---: | --- |
| `scan.sdks` | 51 | `66a659cfbdb441640d4a20ba36f330838f3391a9993eaeed2d260c1aa4e61dcc` |
| `summarize.summary` | 22 | `b09fdc97922ff820ec367f723a948cddbd9c07ce116ee8cfcc4c93058e7c0939` |

The assigned 04, 05, 06 and 07 walks passed on Python 3.13.18 in a disposable installation.
The three independent reviews closed all findings. When the retained scheduler resumed, it also
completed the previously approved MCB-11 F1 waiting on its queue. F1 ended accepted with four
accepted units and two skipped. MCB-13 owns release qualification. [Source issue](https://github.com/jbell-rusty-vantage/ai-eng-mc-ks-specifications/blob/main/interviews/specs/issues/05-engine/MCB-12-the-run-tick-unit-workflow-adapter-and-recorder.md) · [OVE-255](https://linear.app/overtonbell/issue/OVE-255)

## MCB-11 - Seal, approve and start a checked workflow

On December 2 the build agent checked and submitted the six-stage F1 SDK survey against the
qualified fixture table. The owner approved the exact configuration and plan hashes with renderer
version 1. The agent started run `7a988ddb-e761-550c-a46a-c18a2d392cc5`.
The API returned `active`, the approval row was `used`, and Temporal held one execution at
`mc/belllabs-local/ai-engineer/run/7a988ddb-e761-550c-a46a-c18a2d392cc5`.
All ten assigned 04 criteria passed locally, along with all eight assigned 03 criteria. The F0
walk also verified person launch and recovery after an interrupted Temporal start.
The pending and active readbacks are in the MCB-11 Codex ledger. The release table has zero
qualified cells. MCB-12 owns the run workflow body and MCB-13 owns release qualification.

## MCB-10 · Check a workflow selection

The API registers `validate`, `check` and `fit`. Missionctl and MCP use the generated contracts.
Local `missionctl validate <file> --json` reads a draft with the API stopped. A check compiles the
manifest against the selected seed catalog and provider table, uploads immutable refusal details,
then records the result and any passing lock in Mission Control's PostgreSQL database. The owner's
credential supplies the tenant and principal. Repeating a check with the same workflow, manifest
and world returns the recorded result.

With the local stack running, the following walk calls the installed CLI twice, reads the PostgreSQL
rows and refusal detail, prints the replies, and restarts the API on the ordinary release table.

```powershell
.venv/Scripts/python.exe -m pytest -q -s tests/acceptance/test_03_manifest_and_compiler.py::test_f1_check_through_missionctl
```

F1 selects Deep Agents for an SDK survey. The passing reply reports ten entries and
`FORECAST_UNAVAILABLE`. The failing version changes the audit stage's report binding to
`merge.repor`. It returns `BINDING_UNCOVERED` and a replacement edit to `merge.report`.
The qualified provider cells used by this walk belong to the test folder. The release cells
remain documented or unread. Launch and result retrieval belong to later issues.

The real-stack acceptance commands are `./dev accept 03-manifest-and-compiler` and
`./dev accept 07-record`. Under FV-D190 a partial-stage fit returns the compiler's original
`OUTPUT_MISSING` open item and zero provider lines. Responses that exceed their bounds report omissions. Each check
result records its full findings and lock independently of the size of its reply.

The workflow-check implementation landed in `f94949b13078c4878cbb6b68db6ca3aaea83a132`.
Its first Linux acceptance run caught a restart race. The local stack now waits for the old
process to exit and checks the bind address before launching its replacement. This lets the
walk distinguish the fixture API from the release API during both configuration changes.

## MCB-9 landed (OVE-252), 2026-12-01

MCB-9 landed as `144a9665adde5ec689a84dace595ab78e97abd38`. Its three push CI jobs passed in run 46795425870.
The first Scheduler proof uses 03's two compiled GraphIR files.
Eleven distinct tick cases cover F0, the false condition in F0, and both F1 outcomes. F1 ends
completed on each path, with acceptance false when the deep scan is rejected.

The twelve issue tables passed 363 cases. The ordinary canon pull staged the pin and closed sets from
specifications commit `5d5d437` (FV-D188 and FV-D189). All three parts of the normal check passed,
with 865 tests passed and three pre-existing compiler skips. Three rounds of independent build
reviews and the reports are in the Codex ledger under `build/MCB-9/`. Spec 07 question 22 records
the three published sets for fact types and open and close bodies.

05 build question 18 records a closed run with 262,140 bytes of mandatory observations. Its required
Complete gives a 262,215-byte envelope, with zero admissible units. The current implementation
keeps the observations together and decides the run's end immediately. John approved the exception
for mandatory completion with zero admissions. Every terminal step returns `more=false`, including
fail-fast with a listed attempt still pending. Ordinary admissions were verified at exactly
262,144 bytes with and without additional ready work.

The 04 and 05 machine tables follow 00 A5. MCB-10 should compose the compiler with
`release_registries()` to install the join check. MCB-12 migrates the old StageGraph service and
workflow callers and removes the historical interface with its last user, per 02 section 7.1.
MCB-11 owns launch SQL parity. MCB-12 and MCB-13 own the recorder and read interfaces.

John brought SD-173 forward for MCB-9 and MCB-10, superseding the earlier scheduling hold.
Execution state belongs in Mission Control's database. The integrated enforcer rejects a domain-schema
write, an alternate database, and a durable execution-state file. The MCB-6 owner's deferred-path
comparison reports zero violations on this change. The local Codex hooks and MCB-6 edits remain in
their owner's checkout. The generated map includes the seven issue modules and Compiler's registry.
Paid calls were zero. Exact pushed-commit CI and closure are recorded in the issue and build ledger.

## Last closed: MCB-8, the compiler's pure modules (OVE-251), 2026-11-30

**A manifest's bytes go into `Compiler.compile` with a `CompileWorld` and come out as a `GraphIR` and a lock, or as
refusals, open items and warnings in the one refusal shape**, with no server, no database and no clock. Built in a Git
worktree (`wt/MCB-8`) beside MCB-3 and landed on `main` by a fast-forward after a rebase.

- **The Expression evaluator** (03's 7.1, A7) in `domain/engine/expressions/`, over `cel-expr-python==0.1.4` (the only
  importer, `[drivers].cel` of `tools/quality/imports.toml`): `compile` with its three bounds counted on its own parse of
  CEL (the library gives no tree), the boolean result, `checked` bytes of RFC 8785 JSON with the pin as a constant;
  `eval` gives `None` only for CEL's missing fact and raises `ExpressionFault` for any other fault; `functions()`;
  `CEL_RESERVED`. The watcher grammar's bounds come from it.
- **The compiler** (7.2 to 7.6, A1 to A8, A11, A12) in `domain/engine/compiler/`: the manifest's types and YAML 1.2
  parse; one base schema (`manifest_schema()`); the four registries (`registry/compiler_registries.py`; the registry
  of codes the same in any order of registration); the Contract resolver (`contracts/`); the thirteen passes in both
  modes with containers, fragments, layers and whole-ness; `validate`, `needs`, `compile_fragment`, `check_forecast`,
  `check_stage_cells`, `judge_cell` (03's five arguments, `stage_where` optional), `resolve_pointer` and `apply_edit`
  (the one resolver); `domain/engine/canonical_json.py` (A8's form, read both ways).
- **`SeedCatalog`** (`application/authoring/seed_catalog.py`, section 2's rules 1 to 6) and **the seed directory that
  ships**, `application/authoring/seed_items/` (`SHIPPED_SEED_DIR`; its transfer limits are F0's until 13 gives them).
- **Stand-ins**: `SeedCatalog` (step 3), `AGENT_FRAGMENT` (3), `AGENT_STANDARD_OUTPUTS` (4).
- **Tests** (all in `./dev check`): the compiler's table (F0; F1 to a `GraphIR` and a lock of ten entries; the five
  refusals of 5.10 compared whole; one case per in-process line of 18.3, each edit applied and compiled again; 3
  pending for 21's slot form and 17's `links`), the evaluator's and the resolver's tables of 18.4, and
  `tests/checks/test_compiler_same_bytes.py` (18.6). The independent scripts that computed the lock hashes and chose the
  hash seeds are in the ledger, `.ledger/claude/build/MCB-8/scripts/`.
- **`./dev check`** starts its pytest run without the repository variables Git exports to a hook (`652a265`): in a
  linked worktree they once made the planted runner write the worktree's index and set `core.bare` (02's build
  questions, entry 27).
- **No criterion of 03's acceptance closes here**: every one walks the stack (MCB-10, MCB-11).
- **Readings and conflicts** are 03's build questions from entry 10 (the research workspace).

**For MCB-10** (also written into its issue file): the World reader (`for_draft`, `for_lock`, A9's loop over
`Compiler.needs`, `WORLD_UNAVAILABLE`, the defect after eight reads, `MC_SEED_DIR` against `SHIPPED_SEED_DIR`); the draft
check (`check`, `prepare_submission`, `NoWindowComposer`, `FORECAST_UNAVAILABLE`, the `detail_ref` puts, the lock's join:
no lock when the forecast refuses); the operations `validate`, `check`, `submit`, `fit` (stand-ins `NoWindowComposer`,
`CheckRequest`, `derive_workflow_id`) and 18.5; the API's snapshot of codes from `CompilerRegistries.codes()`, the
take-over of 01's stand-in; and the deletion of today's manifest code with its callers, module by module (listed in
MCB-10's issue file). Elsewhere: `watcher_conditions.py`'s grammar waits for 16; `imports.toml`'s required tables are
MCB-6's; `TenantId` and `PrincipalId` are declared in `compile_types.py` until 01's arrive; `.sdlc/modules.json` lacks the
evaluator's entry.

## Closed before it: MCB-3, the registry, the surfaces, the four processes and the installer (OVE-246), 2026-11-30

**One registry entry gives three surfaces on four processes.** `show_status` answers the same, field for field but the
request id, through `POST /v1/reads/show_status`, the MCP tool at `/mcp` and `missionctl show_status --json`, on the four
processes `./dev up` starts after the installer.

- **The edge** (01's 7.2 to 7.6): `domain/surface/` (`edge_types`, `operation_registry` with A1's every reason, `shape`,
  `contract_hash`, `snapshot`, `changed_since`, `reads_compatible`, RFC 8785 JSON; `surface_generator` with `routes`,
  `mcp_tools`, `cli_commands`, `skill_entries`, `check_ceilings`, `tool_list_items`, `envelope`, `to_wire`;
  `local_operations`, empty until step 2); `application/edge/` (`edge_codes` holds the ten codes and every `why` and
  remedy as templates, `request_parse` with the one request-id rule, `request_verifier`, `operation_dispatcher` with
  `dispatch`, `dispatch_for_agent`, `authenticate`, `fault_refusal`, `repeat_passing`, `local_dispatch`, `show_status`,
  `startup`); `adapters/local/` (`local_issuer_keys`, Ed25519; `seed_principals`, YAML 1.2).
- **The processes** (7.8, A8): `bootstrap/api_process`, `scheduler_process`, `work_process`, `ingress_process` start through
  `bootstrap/serving.py` (one request id per start, the start-up checks, and nothing but `GET /healthz` answered until
  they pass); `bootstrap/process_settings.py` reads 01's `MC_` settings and nothing else (today's `bootstrap/settings.py`
  waits for its readers); `release.py`; `adapters/postgres/scope.py` holds 7.7 alone (the wrappers type-checked again);
  `adapters/temporal/temporal_client.py`; `adapters/storage/object_storage_probe.py`.
- **The installer** `mission-control install [--mint]` (`bootstrap/install.py`, 7.9): schema 1.0.0 under the installer
  lock, the seed file's tenant, the issuer's keys, the owner's `missionctl` profile; `./dev up` runs it before the
  processes.
- **The binders** (7.4): `interfaces/http/api_binder.py`, `interfaces/mcp/mcp_binder.py` (stateless JSON-RPC at `/mcp`),
  `interfaces/socketio/socketio_binder.py` (authenticates at connect, nothing more), `interfaces/cli/missionctl.py`. Each
  calls the dispatcher and holds no rule.
- **`.generated/registry.json`** is the first snapshot, tracked; `canon.name` reads the operations from it. It is written
  from `snapshot` by a script in the ledger until MCB-6's `./dev docs --snapshot`; `missionctl` reads it.
- **Deleted**: Redis (code, settings, pin), today's socket server, `bootstrap/cli.py`, `technical_api.py`, `realtime.py`,
  `interfaces/mcp/__main__.py`, the `token` command, `adapters/auth/operator_token.py`, `scripts/socketio_smoke.py`, and the
  canon's stand-in path for the missing snapshot.
- **Stand-ins** (`tools/quality/stand-ins.toml`): `SeedPrincipals` (step 2), `OwnerAuthority` (3), the installer's minting
  (3), `approximate_tokens` (3), the snapshot's codes being the edge's ten (2). **`directives.toml`** holds 01's 34 rows of
  16.2 (15 `unenforced` until MCB-6's enforcers).
- **Tests**: five tables (`operation_registry`, `surface_generator`, `operation_dispatcher`, `startup`, and `missionctl`, a
  sixth file 01's 18.2 does not name: 01's build questions, entry 26); `tests/acceptance/test_01_architecture.py`.
- **Evidence**: `./dev accept 01-architecture`: AC-1 to AC-13 pass; AC-14 is written and waits for `./dev docs` (MCB-6).
  `./dev accept 02-code-organization-and-build-protocol`: AC-4 closes here (with AC-5, AC-6, AC-8).
- **Readings and conflicts** are 01's build questions, entries 2 to 46 (the research workspace): among them the 7.10
  signatures the code changed, 5.8 against 9.3 on the profile, EdDSA against `Ed25519`, and the step-1 waiting entries
  below.

**Left for later issues, by name:**

- **Step 1's gate** must rule on seven step-1 waiting entries of 01 whose importers belong to later steps
  (`bootstrap/api.py`, `bootstrap/worker.py`, `adapters/temporal/client.py`, `adapters/auth/jwt.py`,
  `interfaces/cli/exits.py`, `application/guide/operations.py`, `skills/mission-control/references/operations.json`),
  and on `bootstrap/settings.py` (step 2, readers to step 6) and today's scope helpers in
  `adapters/postgres/run_control/canonical.py`, which still set `mc.tenant_id` for 25 waiting callers (entries 24, 34, 45).
- **MCB-6**: `./dev docs` writes `.generated/registry.json`, `skills/mission-control/entries.json` (AC-14), the directives
  block of `AGENTS.md` and its baseline; `./dev cut release` and the `surfaces.ceilings` enforcer call `check_ceilings` and
  `reads_compatible`; Redis in `docker-compose.yml` and `.env.example`; `.sdlc/modules.json` still says "make preflight";
  `.agents/error-solutions/python-inline-async-def.yaml` names the deleted `scripts/socketio_smoke.py`.
- **Step 2 (04)**: `SeedPrincipals` gives way to the principal table; the edge's four refusals step 1 cannot show
  (`PERSON_ONLY`, a revoked principal, an `acting_for` with no person, a `service` principal off the API) are walked there.

## Closed before it: MCB-4, the canon in the repository (OVE-247), 2026-11-30

**The canon is in `canon/`**: the ten files of the research workspace's `synthesis/canon/`, byte for byte, with
`cards.yaml` (the seventeen feature cards' front matter), `retired.yaml` (the naming conventions' section 4) and
`SOURCE.toml` (the workspace's commit `a71028e`, its date, the twelve hashes). Never edited by hand: `canon/` changes
only by a pull, as a commit of its own.

- **`./dev canon pull`** (`tools/canon/pull.py`, 00's A3), with `DEV_CANON_DIR` set to the workspace's
  `interviews/sessions/FV-S1/synthesis/canon`: copies, checks every card against 00's 5.5, writes the record, then the
  three derived files from `canon/` alone (`tests/tables/machines/directive_table_row.toml`,
  `src/mission_control/domain/surface/feature_keys.py`, `tools/quality/retired-names.toml`), stages exactly those
  and prints the commit message. It refuses a staged index, an uncommitted workspace, a card that breaks 5.5; a pull at
  the recorded commit says "nothing to pull", or writes again what a hand edit broke. `--root` names another tree.
- **The Canon enforcer** (`tools/quality/canon.py`) runs **`canon.source`** (00's A2) and **`canon.name`** (A1) in
  `./dev check`, the hook and CI.
- **`canon.name`** (00's A1, `tools/canon/names.py`) **runs in the Canon enforcer** since 2026-11-30 (`d154cf4`),
  beside `canon.source`. Its first run had refused eight members of 1.0.0's CHECK lists that no closed set of the
  canon held; by John's decision FV-D187 the canon gained five closed sets that hold them (kinds of an entry's cause,
  effects of a launch policy rule, writers of a lock, types of a provider checkpoint's body, JSON value types),
  pulled at `1f88b8d`. Its planted violation (`tests/enforcers/canon/name/`), its 28 cases and the stand-in row for
  the missing registry snapshot (`tools/quality/stand-ins.toml`, which MCB-3 removes with its first
  `.generated/registry.json`) came in with it. A canon that lacks a file now exits 2 with both rules' lines (00's
  entry 14), and AC-2 step 3 says so.
- **`./dev why <id>`** (`tools/canon/why.py`, 00's A4) prints the row an id names from `DEV_SPECS_DIR` and the session
  files: every form of 00's 5.6, its refusals, at most 6,000 characters with a cut line; `--page <path>` checks a
  page's ids. `docs/tools/trace.py` keeps only `check` (the commit-msg hook, CI) until MCB-6.
- **`./dev search <words>`** (`tools/search/search.py`, moved from `docs/tools/okf_search.py`) ranks the documents and
  one entry for each row of `canon/`'s nine family files, with its `Decided by:` line.
- **`docs/provenance.md`** says what an agent is given and never reads; the root `AGENTS.md` carries 00's three
  sentences under "Provenance".
- **Evidence**: `./dev accept 00-canon-and-provenance`: AC-2 and AC-3 pass (last at `d154cf4`, evidence `a91459f`).
  AC-1 and AC-4 are written whole and wait
  for MCB-6's `./dev docs` (which must take `--root`: 00's build questions, entry 15). The pull's refusals that no walk
  reaches are held by `tests/checks/test_canon_pull_refusals.py`, but for an uncommitted `NAMING.md` (A3 step 3's
  last part), which no test holds.

## Closed before it: MCB-5, schema version 1.0.0 and the local stack (OVE-248), 2026-11-30

**The stack installs schema version 1.0.0**, cut from the section 8 of 01 and 03 to 07: 27 tables, 46
functions (15 of them internal), 24 named reads, the two owning roles and the seven logins.

**To bring it up:** `./dev up` (a first run writes the five files of `deployments/local/.generated/`, never
committed), or `./dev up --fresh` (removes the volumes `postgres-data`, `temporal-data`,
`object-storage-data` and the five files, then a first run). It starts the four services of
`deployments/local/compose.yaml` (`postgres`, `temporal`, `temporal-store`, `object-storage`: PostgreSQL 16,
the Temporal server 1.31.0, SeaweedFS 4.55), applies Temporal's schema, makes the namespace
`mission-control` with the keyword search attributes `McRun`, `McAddress`, `McKind`, the role `mc_admin` and
its database `mission_control`, waits for a signed `HeadBucket` of the custody bucket, and installs 1.0.0 with
each login's password from `local.env`. `./dev down` stops it and keeps the volumes. About 14 seconds.

- **Ports**: 7.4's are the defaults (55432, 7233, 8333). A first run that finds one taken takes the next free one
  and writes it into `local.env` (John's ruling of 2026-11-29). On John's machine 55432 and 7233 are held by the
  stack of today's `docker-compose.yml` (project `biotech-research-ingestion-evaluation-system`), so the new
  stack, project `mission-control-local`, runs on 55433 and 7234. `--fresh` removes only its own volumes.
- **The claim** (02's build question 24): a session is its working tree. `./dev up` takes
  `<DEV_LEDGER_DIR>/stack-claim.md` and keeps it, refusing one another tree holds; `./dev down` gives it back.
  `./dev accept` takes it for its walk when it is free and gives it back after; while another tree holds it, it
  waits (every 5 s, at most 30 min, or `DEV_CLAIM_WAIT_SECONDS`) and then exits 2 naming the holder. With no ledger,
  as in CI, no claim is taken and `./dev up` says so.
- **In a Git worktree** `./dev` reads the main tree's `local.env` and starts nothing; `./dev up --fresh` and
  `./dev restart` refuse there.
- **The contract package** (`packages/mission-control-db-contract/`): `mc-db-contract generate | cut <version>
  | prove [--generated F] | check [<database>]`, and `install(connection, logins, version)` with
  `installer_lock(connection)` for MCB-3's installer. `./dev cut schema <version>` is the cut; a later
  specification's version takes `--specification <key>`. `./dev check contract` is the contract enforcer, on
  the stack's database.
- **Evidence**: `./dev accept 02-code-organization-and-build-protocol`: AC-5, AC-6 and AC-8 pass (AC-4 closes
  with MCB-3). `./dev accept` reads the stack's versions and exits 2, writing nothing, when it is down.
- **What the cut deleted** stays at the tag `step-0`: the seventeen earlier releases, the release inputs, the
  second migration chain, the old tool `mission-db` and its commands, the package's `component/`,
  `bundle-sources/`, `scripts/`, most of `runtime/` and `seeds/`, today's `scripts/dev/` stack scripts, and the
  settings check. `config/planes.toml` is `tools/dev/planes.toml`, its local plane `local-stack`.

## Next

**MCB-6** (every enforcer with its planted violation, the build protocol's commands and CI), then **MCB-7**, the gate of
step 1, which must rule on what MCB-3 left at step 1 (its section above; 01's build questions 24, 34, 45). **MCB-9** (the
pure rules of launch, the engine, the Provider table and the record) stands on what is built and may run beside MCB-6;
**MCB-10** stands on MCB-3, MCB-5, MCB-8 and MCB-9. What each closed issue leaves is in its section above. What
MCB-3 left to MCB-6 (`./dev docs` and its generators, the snapshot, `entries.json`, the directives block, the
enforcers of step 1, `.sdlc/modules.json`, Redis in `docker-compose.yml`) is built in MCB-6's working tree, above;
`REDIS_PORT` in `.env.example` is the operator's to remove.

## For John

**O-02-11.** Specify the CI-accessible install source and immutable version for Bell Labs Record
(`blr`). The sibling installation accepted a valid ordinary commit and rejected an unregistered
family through the installed hook. The range check named the invalid commit after it was planted
in disposable history. Fresh-clone AC-1 still fails at the missing locked executable. The
`commits` job and the `check` job's commit-trailer plant need that executable on the runner.

0. **MCB-6's closure blocker (02's build question 28, ruled 2026-12-01: "Keep the directives as specified and
   record any remaining closure blocker").** SD-173 (`src/mission_control/**`) and SD-39
   (`src/mission_control/interfaces/mcp/**`) stay unenforced, as 01's 16.2 gives them until build steps 2 and 5.
   `directives.touched` (02, A7 rule 6) refuses any commit that changes a path they govern while they are. MCB-6
   must change files under `src/` to pass its own enforcers on the head (build question 30: `install.py`'s driver,
   the binders' `Dispatcher`, `missionctl.py`'s 300 lines), so its change cannot be committed on `main` until one of
   those rows is enforced or waived by its owner's issue. 17.3's deletion of the 28 module guides `src/**/AGENTS.md`
   is a change under `src/` as well, and meets SD-1 (`adapters/temporal/`) and SD-52 (`application/`) beside them.
   The same holds for MCB-9 and MCB-10, whose code is under `src/`. No hook is bypassed and no base changed to pass
   it.
0a. **The retrieval bench (02's build question 49).** 17.3 keeps it and moves it to `tools/search/`, but its 84
   cases name the concept pages and module guides 17.3 deletes, so it measures nothing now. The search's check is
   new: seven known questions in `tools/search/cases/questions.yaml`. Delete the bench, or keep it as a measure?
0b. **Step 1's gate, line 2, will fail on MCB-8's three pending compiler cases** (`pytest.skip` in
   `tests/tables/compiler/test_compiler_table.py:818`, waiting on 17's `links` fragment and 21's template slot).
   A8's search 3 makes a skipped test under `tests` a hit, and AC-12's walk, which sweeps from `step-0` as 18.3
   says, fails its step 3 on them too (02's build question 48, rewritten). They pass when 17 and 21 give their
   fragments, or by your ruling; MCB-7 cannot pass line 2 until then.
0d. **A form for a connection URL that carries a password (round 1's testing-1-12).** It would match 11 strings in
   7 tracked files, among them `.env.example` and `experiments/knowledge_loop/aieng_stagegraph.py` (on the
   waiting list), which the lead did not read. Whether the experiment's value is a real credential is yours to
   look at; the pattern waits so that the head does not go red on dummy values.
0e. **What MCB-6's three rounds of review left open (A9 step 6)**: the smaller findings of clean code and testing,
   each with its line in the ledger's `claude/build/MCB-6/dispositions.md` ("Round 3" and "After round 3"). The
   larger ones were built after the rounds and need no ruling: import-linter's contracts (02's entry 50), the
   search index (49), a waiting module untyped for its callers (54), `imports.provider`'s second half (55),
   the gate brief's own step specifications, and MCB-3's leftovers (Redis out of `docker-compose.yml`; the dead
   `scripts/socketio_smoke.py` out of `.agents/error-solutions/`; the obsolete `REDIS_PORT` assignment
   removed from `.env.example`).
1. **Build questions to confirm or refuse**: 02's entries 28 to 55 (MCB-6), 01's entries 2 to 46 (MCB-3), 03's from entry 10 and 02's entry 27 (MCB-8),
   each a builder's reading or a conflict the reviews found. Among them, for step 1's gate (MCB-7): seven step-1 waiting
   entries of 01 whose importers belong to later steps, `bootstrap/settings.py` (step 2, readers to step 6), and today's
   scope helpers, which still set `mc.tenant_id` for 25 waiting callers.
2. **Answered on 2026-11-30**: MCB-4's build questions, 00's entry 1 (FV-D187), the retrieval bench, the owed queue.
3. **Other orders of authority** still stand in hand-written guides and a dev-time skill (00's entry 17).
4. From MCB-5's close, unchanged: its build questions, the three cuts of 1.0.0, the `biotech-*` containers, the hooks of
   02's 17.3, the dev-time skills, the unplaced files.
5. **Linear**: OVE-246 (MCB-3) and OVE-251 (MCB-8) hold their completions as comments and are Done.
