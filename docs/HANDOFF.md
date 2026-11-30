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

## Last closed: MCB-4, the canon in the repository (OVE-247), 2026-11-30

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
- **The Canon enforcer** (`tools/quality/canon.py`) runs **`canon.source`** (00's A2) in `./dev check`, the hook and CI.
- **`canon.name`** (00's A1, `tools/canon/names.py`) **is built and not in the enforcer**: its first run refuses eight
  members of 1.0.0's CHECK lists that no closed set of the canon holds (`entry`: `null`, `entry`;
  `launch_policy_rule`: `permit`; `lock`: `draft_check`, `unattended_start`; `provider_checkpoint`: `msgpack`,
  `bytearray`, `null`). By John's rulings it waits, with its enforcer, planted violation, cases and stand-in row, in
  the ledger (`.ledger/claude/build/MCB-4/parked/`, its README says how), and MCB-4 closes without it. The names are
  asked of the interviewer in the build questions of 00 (entry 1), 03, 04, 06 and 07.
- **`./dev why <id>`** (`tools/canon/why.py`, 00's A4) prints the row an id names from `DEV_SPECS_DIR` and the session
  files: every form of 00's 5.6, its refusals, at most 6,000 characters with a cut line; `--page <path>` checks a
  page's ids. `docs/tools/trace.py` keeps only `check` (the commit-msg hook, CI) until MCB-6.
- **`./dev search <words>`** (`tools/search/search.py`, moved from `docs/tools/okf_search.py`) ranks the documents and
  one entry for each row of `canon/`'s nine family files, with its `Decided by:` line.
- **`docs/provenance.md`** says what an agent is given and never reads; the root `AGENTS.md` carries 00's three
  sentences under "Provenance".
- **Evidence**: `./dev accept 00-canon-and-provenance`: AC-2 and AC-3 pass. AC-1 and AC-4 are written whole and wait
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
- MCB-3's first registry snapshot `.generated/registry.json`: 00's build questions, entry 6 (tracked or not), and the
  parked stand-in row of `canon.name` (entry 5), which the snapshot makes unneeded.
- **Wiring in `canon.name`** falls to the session that pulls the canon once the interviewer has answered entry 1:
  pull, then copy the four parked parts into the repository and commit them after the pull, as the parked README says.
- **MCB-6**: `./dev docs` runs the three generators (`machines.write_tables`, `cards.write_feature_keys`,
  `retired.write_retired_names`) and `./dev why --page docs/provenance.md`, takes `--root`, and walks AC-1 and AC-4;
  `commits.trailers` replaces `trace.py check`; the search's index and its cases; `shells.generated`.

## For John

1. **The build questions MCB-4 wrote**, a reading each, to confirm or refuse: 00 entries 1 to 21 (a new file,
   `00-canon-and-provenance/BUILD-QUESTIONS.md`), and 03 entry 9, 04 entry 16, 06 entry 16, 07 entry 19 (the eight
   names). Entry 1 waits for the interviewer; until it is answered `canon.name` is parked.
2. **The retrieval bench** (`docs/tools/bench_retrieval.py --gate`) fails three more cases since the glossary's virtual
   documents left the search, and the canon's rows rank above documents (entry 13): its baseline, or MCB-6's search
   cases in its place, is yours to rule.
3. **Other orders of authority** still stand in hand-written guides and a dev-time skill (entry 17); 02's deletions and
   your ruling on the skills remove them.
4. From MCB-5's close, unchanged: its build questions, the three cuts of 1.0.0, the `biotech-*` containers, the hooks
   of 02's 17.3, the dev-time skills, the unplaced files.
5. **The owed queue** (`.ledger/owed/agentic-mission-control/`) holds the first pass's entries for MCB-4's commits:
   MCB-4 spent nothing, so the paid second pass did not run on them; the documents were brought up to date by hand and
   by the reviews. Drain it (`python tools/hooks/second_pass.py --drain`) or clear it, as you rule.
6. **Linear**: OVE-247 holds MCB-4's completion as a comment and is Done.
