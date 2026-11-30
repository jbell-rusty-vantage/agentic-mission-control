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

## Last closed: MCB-5, schema version 1.0.0 and the local stack (OVE-248), 2026-11-30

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

**MCB-3** (the registry, the processes, the installer), which stands on MCB-4 and MCB-5, and **MCB-4** (the
canon in the repository) if it is not closed. What MCB-3 takes over from MCB-5:

- The installer `bootstrap/install.py` makes the call that `./dev up` makes today (`install_schema` in
  `tools/dev/stack.py`), with the version the release serves (01, A8), and `./dev up` starts the four processes
  after it (their start and restart are written: `tools/dev/stack.py`, found by command line).
- 01's 7.7 names in `adapters/postgres/scope.py` (`Scope`, `LoginPool`, `call_function`, `run_read`,
  `call_installation_function`): until then the generated wrappers are excluded from ty and mypy
  (`pyproject.toml`); MCB-3 removes both exclusions (02's build questions, entry 20).
- AC-4's walk, on this stack.
- `local.env` does not yet hold `MC_SEED_DIR`, `MC_PROVIDER_TABLE_DIR` or `MC_HOLD_DIR` (step 2; entry 15).

And for MCB-6: today's `docker-compose.yml` and `docker-compose.temporal.yml` wait with the `Makefile` and now
mount `deployments/local/temporal/`; the gate that deletes them must leave that folder (entry 23).

## For John

1. **The build questions MCB-5 wrote**, a reading each, to confirm or refuse: 01 entry 1; 02 entries 12 to 26;
   03 1 to 8; 04 1 to 15; 05 1 to 16; 06 7 to 15; 07 1 to 18 (each specification's `BUILD-QUESTIONS.md` in the
   specifications' workspace). Among them: the order of `schema.sql` changed in two places to install at all
   (02, 12); Temporal's schema applied by a one-shot admin-tools container beside the four services (02, 14).
2. **1.0.0 was cut three times** inside MCB-5 (`93a9804`, `82e146d`, `386df02`): the reviews of rounds 1 and 2
   found faults in its SQL, and since no installation whose rows must be kept holds it, it was cut again by the
   same path each time rather than as 1.0.1 and 1.0.2. The last cut is the one in `versions/1.0.0/`.
3. **The running `biotech-*` containers** are this repository's `docker-compose.yml`, not another project's;
   they were not touched.
4. **The hooks 02's 17.3 puts to you**, the dev-time skills (step 14), the 1,960 unplaced files (step 2), from
   MCB-2's close, unchanged.
5. **Linear**: OVE-248 holds MCB-5's completion as a comment and is Done.
