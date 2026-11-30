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

## Last closed: MCB-2, the ground (OVE-245), 2026-11-29

The first issue of build step 1. The commit before it is tagged `step-0` (`ca804aa`), in the clone only.

- `./dev setup` installs every tool at its pin (`uv sync --all-groups --locked`) and the Git hooks
  `pre-commit`, `commit-msg` and `post-commit` (`prek install`).
- `./dev check` runs every enforcer of `tools/quality/` and the runner of their planted violations,
  `tests/enforcers/test_enforcers_fire.py`. The `pre-commit` hook runs it. It refuses in a clone whose hooks
  are not installed, unless the variable `CI` is set.
- `tools/quality/waiting.toml` lists every path of today's code at `step-0` with the step by whose gate it
  must be gone: 4,758 files in 1,075 entries. Off it: the files MCB-2 changed or moved (`dev`, `dev.ps1`,
  `.pre-commit-config.yaml`, `pyproject.toml`, `AGENTS.md`, `docs/BUILD.md`, today's `./dev` and `planes`)
  and `tools/hooks/`, the two passes in their home (02's build question 10). `config/planes.toml`, which
  `planes` reads, waits with step 1: added in `c844421` past the hook, by John's ruling (question 6). The
  Waiting enforcer holds the list with `waiting.grown`, `waiting.stale` and, at a gate, `waiting.due`.
  **It only shrinks**: a commit that moves, deletes or refactors a waiting file removes its entry, or narrows
  its folder, in that same commit.
- `./dev accept <key>` walks `tests/acceptance/test_<key>.py` and writes `evidence/acceptance/<key>.json`;
  `tests/acceptance/built.toml` lists the criteria that are built. 02's AC-8 is the first.
- Today's `./dev` lives in `tools/dev/`: `status`, `doctor`, `trace`, `planes list|show` and `db` are kept;
  `planes check` (17.3), `test` and `check --full` are gone. A new rule plugs in as one file `tools/quality/<enforcer>.py` on
  `tools/quality/_enforcer.py`, with one folder `tests/enforcers/<enforcer>/<rule>/` for each rule.

## Next

**MCB-1** (the canon corrected), in the specifications' workspace and not in this repository: blocked by
nothing, claimed by no one. Then MCB-4 (the canon in the repository) and MCB-5 (schema version 1.0.0 and the
local stack), which stand on MCB-1 and MCB-2; then MCB-3. The order and why are on the issues' page of the
specifications' workspace, `interviews/specs/issues/README.md`. The ledger's handoff for the next session is
`.ledger/claude/build/handoffs/2026-11-29-2115-next-MCB-1-then-MCB-5-start-here.md`.

What each takes over from MCB-2: MCB-5 adds the stack check and the versions of PostgreSQL, Temporal and
the contract to `./dev accept` (02's build questions, entry 1), and moves `config/planes.toml` to
`tools/dev/planes.toml` with its local planes pointed at the new compose file (entry 6, answered by John);
MCB-6 adds every other enforcer, puts
`./dev check commits` at the `commit-msg` stage, replaces the ruff, `ty` and `detect-private-key` hooks,
gives CI its three jobs and deletes the `Makefile`.

## For John

1. **The hooks 02's 17.3 puts to you**, unchanged until you rule: `deptry`, `uv-lock`, and the file hooks
   (files over 2,560 KB, merge-conflict markers, TOML, YAML and JSON syntax, end of file, trailing white
   space). No rule of 02 runs them.
2. **Answered: the tag `step-0`**, pushed on your go on 2026-11-29.
3. **02's build questions**, eleven readings MCB-2 made where 02 falls short (entry 6 answered by you): `mc/02-code-organization-and-build-protocol/BUILD-QUESTIONS.md`
   in the specifications' workspace.
4. **The dev-time skills and editor rules** (`.agents/`, `.claude/`, `.cursor/`, `skills-lock.json`,
   `.mcp.json`) wait with step 14, the last build step, until you rule (02, 17.3).
5. **1,960 files that no section 17 places** wait with step 2 and owner `none`; the gate of step 2 (MCB-14)
   rules on each, placed or deleted.
6. **Linear's OVE-245** holds the issue as it now reads, with its completion (synced). The Linear MCP server was
   not connected in the closing session, so the completion is not posted as a comment and the issue is not
   moved to Done: yours, or the next session's with the server connected.
