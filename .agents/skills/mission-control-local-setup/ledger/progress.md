# Progress ledger (machine-local, gitignored)

## 2026-10-11  workspace and resource-tooling planning review

**Changed:** Planning draft and eleven YAML examples in `.scratch/mission-workspace-enhancement-2026-10-11/`; no setup/runtime configuration changed. Setup audit snapshot `2026-10-11T221125Z.json` retained locally.

**Verified:** passed: setup audit completed, YAML parsing (11), mission/v2 structural parsing (2), offline CLI compilation (2), draft local links. failed: none in these document checks. blocked: live readiness cannot be certified from local infrastructure or offline compilation. unrun: runtime suites, migrations, deployment, provider qualification, paid embeddings and stress tests.

**Residue:** Draft records low available RAM in an advisory sample, unwired catalog custody, hosted-lane evidence drift, and missing v2 fields in offline effective-environment output. No existing recommendation is marked closed.

**Next:** Review the standalone plan and freeze workspace, taxonomy, search and resource contracts before implementation.

## 2026-10-07  tooling refresh and skill creation

**Changed:**
- uv 0.7.5 -> 0.12.23 (rename-then-install; `~/.local/bin/uv-0.7.5.exe` kept). `uv.lock` revision 5. `.python-version` 3.12.
- `pyproject.toml`: direct deps declared (pydantic, pydantic-core, starlette, pyyaml, typing-extensions); `notebooks` group split; dev adds ty, deptry, prek, pytest-xdist/timeout/cov, hypothesis; ruff ~30 families with reasons, `force-exclude`; mypy tightened; ty/deptry/coverage/pytest sections.
- Makefile rewritten (~70 targets); `scripts/dev/{make_help,wait_for_services,env_check,clean_caches}.py`.
- `.pre-commit-config.yaml` (prek), hook installed; `docs/DEVELOPMENT.md`; README/AGENTS/docs index links; local `.vscode/`.
- Ruff mechanical fixes across ~140 py files; 11 annotation fixes for mypy. Reverted the lint-only reformat of `.agents/**` (coordinator skill is digested into seed bundles).
- This skill created at `.agents/skills/mission-control-local-setup/`.

**Verified:**
- passed: `ruff check .`, `ruff format --check .`, `mypy` (346 files, ~70 s), `ty check` (9 warnings, exit 0), `deptry src`, `prek run --all-files` (13 hooks), `uv lock --check`, docs links (0 broken), `pytest tests/architecture` (10), `make help` from PowerShell and Git Bash, `make infra-config`.
- failed: `pytest tests/unit` 1 of 1128 — `test_catalog_seed_bundles::test_committed_bundles_match_their_repository_sources` (pre-existing seed drift; sources match HEAD, seeds tree untracked WIP).
- blocked: db-contract tests (25) without `MCDB_TEST_ADMIN_DSN_A/B`; integration/acceptance/qualification suites not run (need compose stack / DSNs).
- unrun: `make infra-up` (owner did not ask for containers), `make audit` (network).
- snapshot: `ledger/snapshots/2026-10-07T194950Z.json` (compose: no containers; caches 92 MiB; 7 stale dirs; worktree M 232 / D 88 / ?? 72).

**Residue:** `make lint` fails on three untracked `docs/tools/*.py` files (agents_docs_index, okf_frontmatter, okf_search) that another session added at 15:42 while this work ran; not touched here, owner of that work should run `make fmt` then fix the rest. Seed drift decision; `.env` baseline (65 example names absent); stale dirs `.venv-wsl .uv-cache .tmp-*`; editor settings only apply when `mission-control` is a workspace folder.

**Next:** pick recommendation 1 (mypy ladder) or 14 (disposable PG17 helper) depending on whether the owner wants type strictness or unblocked qualification first.
