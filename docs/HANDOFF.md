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

## Last closed: MCB-3, the registry, the surfaces, the four processes and the installer (OVE-246), 2026-11-30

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

**MCB-3** (the registry, the processes, the installer), which stands on MCB-4 and MCB-5. **MCB-8** (the compiler's
pure modules) may start now that MCB-4 is closed. What MCB-5 left for MCB-3 is in its section above. What MCB-4 leaves:

- `src/mission_control/domain/surface/` exists, with `feature_keys.py` as its first file (generated; never by hand).
- MCB-3's first registry snapshot `.generated/registry.json` (00's build questions, entry 6: tracked or not) makes
  `canon.name` read the operations, and MCB-3 removes the stand-in row of `tools/quality/stand-ins.toml` with it.
- **MCB-6**: `./dev docs` runs the three generators (`machines.write_tables`, `cards.write_feature_keys`,
  `retired.write_retired_names`) and `./dev why --page docs/provenance.md`, takes `--root`, and walks AC-1 and AC-4;
  `commits.trailers` replaces `trace.py check`; the search's index and its cases; `shells.generated`.

## For John

1. **Answered on 2026-11-30**: MCB-4's build questions (00 entries 2 to 21, and 03 entry 9, 04 entry 16, 06 entry
   16, 07 entry 19: the builders' readings stand), 00's entry 1 (FV-D187: the canon gains the names; `canon.name`
   wired in), the retrieval bench (its baseline re-recorded at the head, `d5cc37b`; MCB-6's search cases replace it),
   and the owed queue (cleared into the ledger, `.ledger/claude/build/owed-cleared-2026-11-30/`, not drained).
2. **CI** was red from MCB-5's close (the stack job called deleted `make` targets) and MCB-4's (`search.py` lost its
   executable bit); both mended at `aba001f`, and CI is green again.
3. **Other orders of authority** still stand in hand-written guides and a dev-time skill (entry 17); 02's deletions and
   your ruling on the skills remove them.
4. From MCB-5's close, unchanged: its build questions, the three cuts of 1.0.0, the `biotech-*` containers, the hooks
   of 02's 17.3, the dev-time skills, the unplaced files.
5. **Linear**: OVE-247 holds MCB-4's completion as a comment and is Done.
