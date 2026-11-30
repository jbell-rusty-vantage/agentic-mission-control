# Developer tooling

How the Python toolchain is set up, what each tool is for, and the `make` targets that
drive it. Operational semantics (installation identity, roles, `mission-db`) stay in the
[operator guide](MISSION_CONTROL_LOCAL_API.md); this page is about the developer loop.

## Quick start

```powershell
make install          # uv sync (runtime + dev + dbcontract + biotech groups)
make hooks            # install the git pre-commit hook (prek)
make infra-up         # docker compose up -d, then wait until healthy
make check            # lint + format check + ty + deptry + architecture + unit + Biotech + lane conformance + skills manifests
```

`make help` lists every target with a one-line description. Variables are overridable
per call (`make infra-logs SERVICE=temporal`). Mission Control starts with `./dev up` (the local stack, the installer and 01's four processes; `./dev restart <process>` starts one again), each process answers `GET /healthz`, and the owner's credential is the `missionctl` profile the installer writes (`mission-control install --mint` mints a new one).

## Toolchain

| Tool | Role | Command | Speed |
| --- | --- | --- | --- |
| [uv](https://docs.astral.sh/uv/) | Environment, lockfile, script runner | `uv sync`, `uv run`, `uv lock` | — |
| [ruff](https://docs.astral.sh/ruff/) | Linter and formatter (flake8, isort, pyupgrade, black, bandit subset) | `make lint`, `make fmt` | < 1 s |
| [ty](https://docs.astral.sh/ty/) | Fast type feedback (editor, pre-commit, `--watch`) | `make typecheck-fast` | ~3 s |
| [mypy](https://mypy.readthedocs.io/) | Authoritative type gate (pydantic plugin) | `make typecheck`, `make typecheck-daemon` | ~80 s cold |
| [deptry](https://deptry.com/) | Declared-vs-imported dependency drift | `make deps-check` | ~1 s |
| [prek](https://github.com/j178/prek) | Git hooks (Rust reimplementation of pre-commit) | `make hooks`, `make precommit` | — |
| pytest + asyncio, xdist, timeout, cov; hypothesis | Tests | `make test-unit`, `make test-biotech` (integrations/biotech/tests), `make test-conformance`, `make coverage` | — |
| [uv-secure](https://pypi.org/project/uv-secure/) | Vulnerability scan of `uv.lock` | `make audit` | network |

### Why two type checkers

mypy with the pydantic plugin is the gate: it understands this codebase fully and runs in
`make ci`. ty is Astral's Rust checker; it finishes in seconds and powers the editor and
the pre-commit hook. Where ty still misreads LangGraph generics or dataclass default
factories, those rules are downgraded to warnings in `pyproject.toml` (`[tool.ty.rules]`)
so the fast loop stays green without hiding the signal. Re-tighten them as ty matures.

### Lint policy

Rule families and the reasons for each ignore are documented inline in
`[tool.ruff.lint]`. Prefer fixing over `# noqa`; when an exception is intentional, the
comment must say why (`# noqa: DTZ001 - naive input is the behaviour under test`).
`ruff format` is the only formatter; nothing else rewrites code.

### Dependency groups

| Group | Installed by | Contents |
| --- | --- | --- |
| (runtime) | `uv sync` | the application |
| `dev` | `uv sync` (default group) | ruff, mypy, ty, deptry, prek, pytest and plugins, hypothesis |
| `dbcontract` | `make install` | `mission-db` installer package |
| `biotech` | `make install` | Neo4j/GraphQL domain adapters; the unit suite imports them, plain `uv sync` stays independent |
| `notebooks` | `uv sync --group notebooks` | Jupyter, ipykernel, polars |

`uv run` syncs the environment to the default groups before running, which removes
optional groups you added by hand. The Makefile therefore uses `uv run --no-sync` and
`make test` adds `--group biotech` explicitly.

## Daily loop

1. Editor: Cursor/VS Code with the recommended extensions (`.vscode/extensions.json`,
   local only) gives ruff-on-save and ty diagnostics inline.
2. Before commit: the prek hook runs ruff (fix + format), ty, deptry, `uv lock` and the
   standard hygiene hooks. `make precommit` runs the same against every file.
3. Before pushing or handing off: `make ci` (adds mypy, lock check and the docs link
   checker). `make test` and the integration/acceptance targets need the compose stack.

## Infrastructure map

| Component | Make target | Host endpoint |
| --- | --- | --- |
| Application PostgreSQL 16 + pgvector | `make db-up`, `make psql` | `127.0.0.1:55432` (`belllabs/belllabs`) |
| PostgreSQL 17 + pgvector (local stack; opt-in, TLS on) | `make local-infra` | `127.0.0.1:55434` (`belllabs/belllabs`) |
| Temporal 1.31 server | `make temporal-up`, `make temporal ARGS="..."` | `127.0.0.1:7233` |
| Temporal UI | `make temporal-ui` | `http://127.0.0.1:8080` |
| Temporal-only stack | `make temporal-only-up` | same ports; never alongside the main stack |
| Mission Control API (`mission_control.bootstrap.api_process`) | `./dev up`, `./dev restart api` | `MC_API_BIND` (`http://127.0.0.1:8700` locally), `GET /healthz` |
| Scheduler, work and Signal ingress processes | `./dev up`, `./dev restart <process>` | their health checks only (`GET /healthz`) |
| Agent Server (`langgraph dev`) | `make agent-server` | `http://127.0.0.1:2024` |
| MCP server (streamable HTTP, generated from the registry; 01, 7.4) | served by the API process (`./dev up`) | `/mcp` on `MC_API_BIND` |

`make dev` runs `./dev up`: the local stack of `deployments/local/compose.yaml`, the installer
and the four processes, each waited on at `GET /healthz` (02, 7.4); `./dev down` stops it.
`make infra-down` removes containers but keeps volumes; there is deliberately no target
that deletes volumes.

### Process entrypoints

The four processes of 01's 7.8 are started as `python -X utf8 -m
mission_control.bootstrap.<process>_process` (`api`, `scheduler`, `work`, `ingress`) with
`deployments/local/.generated/local.env` in their environment: `./dev up` runs the installer,
`mission-control install` (`mission_control.bootstrap.install`, the one console script), then
starts them and waits on each `GET /healthz`; `./dev restart <process>` starts one again.
`missionctl` (`mission_control.interfaces.cli`) reads the profile the installer writes.

### Local production-shaped stack (deleted)

The `make local-install`, `local-up`, `local-eval`, `local-down` and `local-container-env` targets,
and their scripts `scripts/dev/local_installation.py`, `local_stack.py` and
`wait_for_services.py`, were deleted in the build (the scripts by MCB-5, the targets with them and
by MCB-3). The local stack is `./dev up` (01, 7.8; 02, 7.4),
which runs the same four processes a deployment runs. `make local-infra` still starts the opt-in
PostgreSQL 17 alone.

### Temporal SDK 1.34 (FT-G7, 2026-10-07)

`temporalio[opentelemetry]>=1.34,<2` (locked 1.34.0; was 1.30.0). What changed for this repo:

- **Breaking (1.31):** payload size warnings moved from the data converter to
  `Client.connect(payload_limits=PayloadLimitsConfig(payloads_warn_size=..., memo_warn_size=...))`.
  Every client is created by `adapters/temporal/client.py` (`connect_temporal`), which sets
  512 KiB / 2 KiB; nothing configures limits on a `DataConverter`.
- **Target selection:** the local `make temporal-up` server is the default even when
  `TEMPORAL_CLOUD_API_KEY` is in `.env`. `TEMPORAL_TARGET=cloud` connects with `api_key=`
  and `tls=True` to `TEMPORAL_ADDRESS` / `TEMPORAL_NAMESPACE` (a deployment naming another
  frontend is refused).
- **Worker Deployment versioning:** today's worker (`bootstrap/worker.py`, waiting for its owners;
  01's scheduler and work processes poll nothing until build step 2) polled as
  `WorkerDeploymentVersion(TEMPORAL_DEPLOYMENT_NAME="mission-control", build_id=<package version or TEMPORAL_BUILD_ID>)`
  with default behavior `AUTO_UPGRADE`, and promotes its version to current on start
  (`TEMPORAL_PROMOTE_ON_START=false` leaves promotion to the CLI;
  `TEMPORAL_WORKER_VERSIONING=false` runs unversioned workers). A roll is: start the new
  worker, it becomes current, stop the old one; running executions move on their next task,
  which is why every command-structure change stays behind `workflow.patched` and the replay
  suite (`tests/integration/temporal/test_replay_histories.py`, histories captured on 1.30)
  must pass. `tests/integration/temporal/test_worker_versioning.py` proves the drain against
  the local server.
- **Search Attributes:** `make temporal-up` now runs `make temporal-search-attributes`, which
  registers (idempotently) and lists the BellLabs core plus `mc_mission_id`, `mc_lane`,
  `mc_phase` (Keyword) and `mc_run_id`, `ForkedFromRunId` (KeywordList). The postgres12
  visibility store has 10 Keyword / 3 KeywordList / 3 Int columns per namespace; the core
  uses 7 Keyword + 2 Int, so these two identifiers are KeywordLists (equality filters work
  unchanged) and no Keyword column is left free.
- **Not adopted:** `workflow.uuid7()` (no workflow hand-rolls a UUIDv7; the helper in
  `contracts/identities.py` runs outside workflows), Workflow Streams,
  `signal_with_start_workflow`, `OpenTelemetryPlugin`, Workflow Pause and the Deep Agents
  Temporal plugin (the 1.33 `deepagents.retire-result-cache` patch is irrelevant here).
  Whether a self-hosted server's Update limits match Temporal Cloud's is UNVERIFIED.
- **Rollback:** pin `temporalio[opentelemetry]==1.30.0` in `pyproject.toml`, `uv lock`, and
  restore `Client.connect(address, namespace=...)` without `payload_limits` in
  `adapters/temporal/client.py` (1.30 has no such argument); set
  `TEMPORAL_WORKER_VERSIONING=false` before rolling back so workers stop polling as a
  deployment version. Registered Search Attributes can stay.

### Database component targets

`make db-inspect`, `db-plan`, `db-verify`, `db-runtime-plan`, `db-seed-plan` and
`db-snapshot` wrap read-only `mission-db` commands for `APP=biotech` (default) or
`APP=ai-engineer`. `make db-apply` writes to a live target and refuses to run without
`PLAN_DIGEST=...` and `CONFIRM_TARGET=<project_ref>:<installation_id>`; it still requires
owner authorization as described in the operator guide.

### Fast-track targets

`make skills-check` (part of `make check`) fails when a coordinator bundle's generated
`references/guide-*.md` differs from the guide, an imported skill copy differs from its record, or a
`skills/*/manifest.json` digest drifted from the files on disk. After editing a guide page run
`make skills-references`, bump the bundle's version, then `make skills-manifest`, which rewrites the
digests. `make seeds-validate` fails when a seed
Capability Pin does not parse or a tools/list digest drifted. `make lane-qualify PROFILE=cursor_local`
(or `cursor_cloud`) runs the offline Cursor lane suites; `LIVE=1` adds the paid drill and needs
`CURSOR_API_KEY` and a finite `MC_PAID_BUDGET_USD` (see
[lane qualification](qualification/lanes/README.md)). Tests marked `common_db` need a disposable
PostgreSQL 17 with pgvector through `MISSION_CONTROL_TEST_ADMIN_DSN` (the compose
`application-postgres` is PostgreSQL 16 and cannot install release 1.1.0; the opt-in
`application-postgres-17` of `make local-infra` can). The owner mission
procedure is in the [owner fixture runbook](specs/archive/fast-track-2026-10/OWNER-FIXTURE-RUNBOOK.md).

## Helper scripts (`scripts/dev/`)

| Script | Purpose |
| --- | --- |
| `make_help.py` | renders `make help` from `##` comments |
| `clean_caches.py` | removes tool caches and coverage output, never `.venv` or volumes |

The scripts are stdlib-only so they run identically from PowerShell, Git Bash, WSL
and the Cursor cloud image.

## Canonical workspace resource owner

In BellLabs, run Mission Control from `platform/agentic-mission-control`. Capability locators
remain `workspace://.agents/...` and `workspace://.tools/...`; their owner is the
physical `BellLabs/biotech` directory when `MISSION_CONTROL_APPLICATION` selects a profile
whose `[installation] capability_workspace_root` names it (both checked-in profiles do,
`../../biotech`); with neither that nor `MISSION_CONTROL_WORKSPACE_ROOT` (`.env` applies) a
locator that needs the owner fails with `InstallationDefaultUnavailable` (OC-R4). Set
`MISSION_CONTROL_WORKSPACE_ROOT` before starting an installed deployment to select a different
resource owner. This root is
separate from `MISSION_CONTROL_HOME` (operator configuration and deployment assets).
No platform navigation aliases are required; pinned capability bytes/digests remain authoritative.
