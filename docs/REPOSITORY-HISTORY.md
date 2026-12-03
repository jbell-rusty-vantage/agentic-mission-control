---
type: Operator Runbook
title: Repository history starts at the 2026-11-06 clean-slate baseline
description: "Mission Control moved to the jbell-rusty-vantage GitHub account as a clean slate on 2026-11-06: one root commit whose tree equals the last pre-move main. Commit IDs cited in older docs are not in this repository; how to read them, what the baseline is, and the one-branch rule going forward."
tags: [mission-control, git, github, history, operations]
---
# Repository history

**Mission Control's Git history starts at the clean-slate baseline of 2026-11-06.** The owner moved the repository from the
`Overton77` GitHub account to `jbell-rusty-vantage` and chose a fresh start over carrying the old history: start-up mode, forward
only, no rollbacks to earlier commits.

## The baseline

- The root commit, *Mission Control: fresh start on jbell-rusty-vantage*, has no parent. Its file tree is byte-identical to the
  last pre-move `main`, `ee34bb55` (2026-11-06). Nothing in the source changed at the move; only history was dropped.
- The repository is [`jbell-rusty-vantage/agentic-mission-control`](https://github.com/jbell-rusty-vantage/agentic-mission-control), which is public.
  Only `main` is published. There are no other branches, tags, recovery refs or stashes on the new remote.
- The old `Overton77/mission-control` repository is legacy and no longer the source of truth. Do not push to it or open PRs
  there.

## Sibling repositories (as of 2026-11-07)

The other BellLabs repositories moved the same way (clean slate, `main` only). Links to `Overton77/...` in older documents
point at the legacy account; use these homes instead.

| Checkout (BellLabs workspace) | GitHub home |
| --- | --- |
| `platform/agent-knowledge-services` | [`jbell-rusty-vantage/agent-knowledge-services`](https://github.com/jbell-rusty-vantage/agent-knowledge-services) |
| `platform/agentic-sdlc` | [`jbell-rusty-vantage/agentic-sdlc`](https://github.com/jbell-rusty-vantage/agentic-sdlc) (upstream of `.sdlc/` and the `sdlc-docs` skill) |
| `aiengineer/agent-engineer-db-contract` | [`jbell-rusty-vantage/agent-engineer-db-contract`](https://github.com/jbell-rusty-vantage/agent-engineer-db-contract) |
| `aiengineer/ai-engineer-service` | [`jbell-rusty-vantage/ai-engineer-services`](https://github.com/jbell-rusty-vantage/ai-engineer-services) |
| `aiengineer/ai-engineer-industry-cloud-automated-research` (being renamed) | [`jbell-rusty-vantage/ai-engineer-cloud-agent-knowledge-repo`](https://github.com/jbell-rusty-vantage/ai-engineer-cloud-agent-knowledge-repo) |
| `biotech/biotech-knowledge-services` | [`jbell-rusty-vantage/biotech-knowledge-services`](https://github.com/jbell-rusty-vantage/biotech-knowledge-services) |
| `biotech/biotech-postgres-db-contract` | [`jbell-rusty-vantage/biotech-postgres-db-contract`](https://github.com/jbell-rusty-vantage/biotech-postgres-db-contract) |

The hosted-lane fixture repository is `jbell-rusty-vantage/mission-control-fixtures`.
Workspace status and the move recipe: [worktree routing](../../../docs/navigation/WORKTREES.md#github-move-and-clean-slate-2026-11-06).

## Commit IDs in older documents

Specs, ledgers, handoffs, ADRs and evidence files written before the move cite commit IDs (for example `ecdba045`, `0d2cc6b5`,
`ee34bb55`). **Those commits do not exist in this repository.** `git show`, `git log` and `git blame` cannot resolve them, and
`git blame` attributes every line to the baseline.

- Read an old ID as a *dated label*: "the state of Mission Control at that point", not something to check out or diff against.
- The claim it supports stands or falls on the current code and tests, not on the old commit. Re-verify against live source
  before you rely on it.
- Do not rewrite old documents just to remove the IDs. They remain provenance.
- Cite the baseline or later commits in new documents.

The owner keeps a private, local-only archive of the full pre-move history (a Git bundle outside tracked source). Cloud
sessions and other clones do not have it. Do not plan work that depends on it. Ask the owner only if a pre-move commit is
genuinely needed.

## Going forward

- One branch: work lands on `main`. Short-lived branches are fine locally; publish only `main` unless the owner asks otherwise.
- Commit author is `John Overton Bell <286395280+jbell-rusty-vantage@users.noreply.github.com>`, set in the repository's local
  Git config on the owner's machine. Cloud sessions use their own configured identity.
- The secret-scan baseline at the move was clean: gitleaks 8.30.1 over the full old history and over the baseline tree found only
  test fixtures, digests and keys (for example an `AKIA` key id of sixteen letters, `sk-ant-api03-AAAA…`, `tvly-FIXTURE…`). Keep it that way:
  fixtures use obviously fake values, and real credentials never enter tracked files
  ([data planes and credentials](../../../docs/navigation/DATA-PLANES-AND-CREDENTIALS.md)).
- Windows clones may need `git config core.longpaths true`. Some archived spec and fixture paths exceed 260 characters.

## The old code retired (2026-12-02)

At the owner's word on 2026-12-02 ("I want the old code deleted"), the code of the earlier programs that no process, test or
tool of the rebuild reaches was deleted in one commit after `adf15ea2`: 1,636 files and 550 entries of
`tools/quality/waiting.toml`. Among them are the old API, worker and CLI (`bootstrap/api.py`, `bootstrap/worker.py`,
`interfaces/cli/main.py`), the provider lanes other than Deep Agents, the old Deep Agents adapter (`adapters/deep_agents/`),
the old manifest and program code, `integrations/`, `experiments/`, `scripts/`, `agent_server/`, `envkits/`, `infra/`, the
old skills, deployments other than `deployments/local/`, the old test support and most of `docs/`. Fifteen runtime
dependencies and the `biotech` dependency group they alone used went with them.

A specification's section 17 still names today's files. To read one, take it from the parent of the deletion:
`git show adf15ea2:<path>`, or list a folder with `git ls-tree -r --name-only adf15ea2 -- <folder>`.

The 449 old files a directive governed while it had no enforcer (SD-1, SD-37, SD-39, SD-52, SD-124, SD-125,
SD-149) followed the same evening, at John's ruling that a deletion is not a touch (02's build questions, entry 57),
with four more unused dependencies (`fastapi`, `fastmcp`, `mcp`, `referencing`). Read them back from the same parent,
`adf15ea2`. What waits now is only the 51 files the new code still imports, and the agent tooling and data files the
list holds by name.
