---
type: Recommendation
title: "Production architecture and structure for Mission Control: current state and the target to refactor toward"
description: "Current-state analysis of Mission Control's surfaces (HTTP API, missionctl, MCP, Socket.IO, agent skill), process roles (API, Temporal worker, Agent Server, Signal Ingress), composition and deployment state, followed by the recommended production topology (four process roles, one composition root per role, every client through the API), the repository restructuring that makes local operation identical in shape to production, and the refactor work packages. Clean switch: no aliases, no compatibility entrypoints, no old names."
date: 2026-11-06
status: proposed (owner review)
tags: [mission-control, architecture, deployment, interfaces, refactor, deep-agents]
---

# Production architecture and structure (2026-11-06)

Owner question: a final production-shaped architecture for Mission Control, framed as discovery,
spawn, lifecycle (callbacks, inspections, interventions, forks) and results, delivered through API,
MCP, CLI and agent skill, then a refactor so the repository matches it. Owner rule for the refactor
(2026-11-06): **switch fully; no old names, no aliases, no compatibility entrypoints.** Environment
names follow the naming program decided the same day
(now recorded in [docs/ENVIRONMENT.md](../../ENVIRONMENT.md) and `config/env.registry.yaml`), not a
new scheme.

Relation to the nearest goal (Deep Agents workflow and agent configuration, Sprint OC W1): this
work does not advance W1 directly. It closes the "deployment architecture to resolve" gap of the
[cloud roadmap](../provider-consolidation-2026-10/sprint-oc/CLOUD-ENVIRONMENTS-AND-DEEP-AGENTS-DEPLOYMENT-2026-10-31.md)
section 4, removes the second service composition that could drift from the API, and makes the
local stack the same shape as the production stack so later W1 evidence transfers. Everything in
section 2 is read from live source on 2026-11-06; nothing below is deployed by this document.

## 1. Direct answers

| Question | Answer from source |
| --- | --- |
| Do the CLI and MCP call the API? | `missionctl` is a pure `httpx` client over `/v1/applications/{app}` (`interfaces/cli/main.py`); HTTPS is required except on loopback. The **operator MCP** is mounted inside the API process at `/v1/applications/{app}/mcp` and calls the same in-process services behind the same bearer gate (`interfaces/mcp/operator_server.py`, `bootstrap/api.py:1030`). The **coordinator MCP** runner (`python -m mission_control.interfaces.mcp`) is the exception: it opens its own PostgreSQL pools and composes services itself, with a static principal, no Temporal and compile-only manifests. That is a second composition, development-only, and the drift risk this recommendation removes. |
| Is the API a FastAPI REST API? | Yes. `bootstrap/api.py:create_app` (uvicorn, factory) mounts 19 routers under `/v1/applications/{application_id}`: resource paths plus `:verb` actions (`missions:compile`, `points:reconcile`), `Idempotency-Key` on mutations, asymmetric JWT with pinned JWKS and operator grants, `/health/live`, `/health/ready`, OpenAPI. Socket.IO `/missions` is added by a second entrypoint, `bootstrap/realtime:create_asgi_app`. |
| Temporal worker in deployment? | `python -m mission_control.bootstrap.worker`: one application binding per process, role `base` or `lane`, polls the root, family, maintenance, watchers, linked-run and lane queues, outbound gRPC only (Temporal Cloud needs no inbound port). It also runs the Deep Agents parent in-process, the loopback Kernel Hook callback (`127.0.0.1:47555`), the chain relay, the ingress drainer and frame retention. Today it runs in WSL2 on the owner host. In production it is a Linux container, one service per application, on always-on compute (Temporal Cloud provides no workers). |
| Deep Agents and Agent Server deployment? | Two different things. **Deep Agents parent cognition runs inside the Temporal worker** (`adapters/deep_agents/adapter.py`; LangGraph saver in the application database's `mission_control_runtime` schema). Deploying Deep Agents means deploying the worker. **The Agent Server** (`agent_server/langgraph.json`, `langgraph dev` in-memory today) hosts only the asynchronous child graphs (ADR-0006) and needs its own PostgreSQL and Redis (ADR-0017); in production that is a LangSmith Cloud deployment per application (self-hosting needs an Enterprise licence). Async children are off by default (`async_subagent_spawning_enabled=False`). |

## 2. Current state

### 2.1 What exists and is sound

- **Layering is real and enforced.** `contracts` (2.8k LOC), `domain` (62k), `application` (121k),
  `adapters` (117k), `interfaces` (14k), `bootstrap` (12k); 1061 modules, 984 test files, 69 ADRs,
  653 docs. `tests/architecture/test_package_boundaries.py` pins a framework-neutral domain, ports
  over implementations, deterministic workflow code, no application names in the kernel, and that
  lane packages alone decode sealed bindings. The core does not need restructuring.
- **The four lifecycle phases already have surfaces.**
  Discovery: `/catalog/*` (search, discover, inspect, pin, render, publish), `/lanes`, `/models`,
  `/selection/search|check`. Spawn: `missions:compile|preflight|submit|start`, `run-requests`,
  `runs/{id}/launch`; the compiled program is the Effective Run Configuration and Temporal alone
  schedules. Lifecycle: commands (queue, inject, cancel with urgency), snapshots, forks seeded at a
  cognition point, reconcile, human tasks, governed effects, coordinator inbox wait, Kernel Hook
  callback (worker loopback), Signal Ingress (edge). Results: `GET runs` (Temporal visibility),
  inspection, transcript and search, outputs and revisions, evidence, artifacts, points,
  state-as-of, closures, chains.
- **Deep Agents is the reference lane** (19k LOC) with compile, sealed binding, harness, exact
  materializer, frames, points and time travel; `qualified=True` on its describe matrix.
- **Agent skill family** `skills/mission-control` (router) plus author, catalog, observe,
  intervene and compose bundles, digest-pinned; it drives `missionctl`.
- **Deployment inputs** per application under `deployments/<app>/` (profile, models, target,
  release lock); the common SQL in `packages/mission-control-db-contract` with `mission-db`.
- **Signal Ingress** is live on Vercel from a vendored slim closure (`deployments/ingress-vercel`).

### 2.2 What is not production-shaped

| Finding | Evidence | Consequence |
| --- | --- | --- |
| Composition is spread and partly inline | `bootstrap/api.py` 1177 lines composes per-tenant services inside the lifespan and mounts routers and MCP; `composition.py` 1012; `worker.py` 892; `adapters/temporal/deployment_composition.py` about 2000 lines; 40 bootstrap modules | Hard to see what a process is; the API and the worker wire the same ports twice |
| Three ASGI entrypoints for one API | `api:create_app`, `realtime:create_asgi_app` (adds Socket.IO), `technical_api` (proof facade mounting `/control-plane/v1` and `/run-control/v1`), plus the `local_operator` and `runtime_control` option factories | Which one is production is a convention, not code |
| Two MCP compositions | Operator MCP in the API; coordinator MCP runner with its own pools; the coordinator tools (`search_capabilities`, `launch_workflow`, `get_workflow_result` ...) exist only on the latter; an optional `/mcp/coordinator` mount behind `COORDINATOR_MCP_ENABLED` | Two tool families, one dev-only; the catalog and launch facade is not reachable through the authenticated production surface |
| Settings is one flat object | about 150 fields with mixed prefixes (`BELL_LABS_*`, `MISSION_CONTROL_*`, `COORDINATOR_*`, `CAPABILITY_*`, `AGENT_SERVER_*`, `LANGGRAPH_*`); the infrastructure map found 11 names read in code that exist only in `.env.example` | Operators cannot tell which variables a given process role needs; the naming program (section 5.1) already decided the target families |
| No application containers or CI | `docker-compose.yml` is infrastructure only; `deployments/cloud_runtime/Dockerfile` builds one image whose `CMD` is the API; `deployments/worker-aws` has its own Dockerfile and ECS renderer (infrastructure created, service not deployed); no `.github/workflows` | Local and production are different shapes; nothing proves the image |
| Agent Server runs its development edition | `langgraph dev` in-memory; pinned `langgraph-api 0.12.0`; the Postgres edition is not installed; hosting and licence undecided | Async children cannot be enabled in production |
| Root and scripts clutter | `Dockerfile.schema-experiment` copies a deleted `app/`; `archive/` is empty; `experiments/` has 43 tracked files; 80+ `scripts/` including `prepare_release_1xx.py` and `release_1xx/` per database release; `sandbox-work`, `graphify-out`, `internal_hidden_docs` untracked at root | Release tooling lives beside fixture drivers and developer helpers |
| Deployment is at proposal stage | [deployment](../../knowledge/deployment.md): owner Windows host with a WSL2 worker, Temporal Cloud namespaces exist, two disposable Supabase projects, Vercel edge live; AWS and a hosted Agent Server are proposals | Correct and honest; the gap this recommendation addresses |

### 2.3 Results layered with application content

Mission Control owns run, output, evidence and transcript tables; the applications own their
content (AI Engineer PostgreSQL schemas, Biotech Neo4j) behind Knowledge Services apply contracts
(ADR-0059, [applications](../../knowledge/applications.md)). Origin identity on native writes
(OVE-204) already stamps run and mission ids into application records. A results search therefore
has two legs and no cross-database join: Mission Control answers "which runs, which outputs, which
evidence", and the application's own API answers "which content came from run X". The
recommendation keeps that boundary and adds one Mission Control read router that returns the
application pointers beside the run (section 3.4).

## 3. Recommended production architecture

### 3.1 Principle

One Python distribution. Four deployable process roles plus one edge. One composition root per
role. Every client, human or agent, enters through the API process. Temporal alone schedules.
Deep Agents parent cognition lives in the worker; the Agent Server is optional and hosts only
async children.

```text
Agent tools (Claude Code, Codex, Cursor) and dashboard
  skill -> missionctl (HTTPS) | MCP (Streamable HTTP, same host) | Socket.IO
                 |
          mc-api  (FastAPI; REST + operator MCP mount + /missions socket; stateless, N replicas)
                 |  Temporal client (outbound gRPC)        PostgreSQL (authority, per application)
          Temporal Cloud namespace per environment
                 |
          mc-worker  (one per application; roles base|lane; outbound only)
             |- Deep Agents parent in-process (LangGraph saver: mission_control_runtime)
             |- lane subprocesses (Claude, Codex, Cursor) when registered
             |- loopback hook callback, chain relay, ingress drainer, retention
             '- optional -> mc-agent-server (LangSmith Cloud deployment; async children only)
  mc-ingress (Vercel edge): signals, provider webhooks, uploads -> ingress_* rows only
  Managed: Supabase PostgreSQL per application, Redis (socket fanout), S3 or Supabase Storage (payloads, bundles)
```

### 3.2 Process roles

| Role | Entrypoint (the only one) | Hosts | Inbound | Scales |
| --- | --- | --- | --- | --- |
| `mc-api` | `mission-control api` | REST `/v1/applications/{app}/...`, operator MCP `/v1/applications/{app}/mcp` (the one MCP tool family, catalog and launch facade included), Socket.IO `/missions`, health, OpenAPI | HTTPS | Horizontally; Redis fanout for the socket; PostgreSQL stays the replay ledger |
| `mc-worker` | `mission-control worker --application <app> --role base\|lane` | Temporal workflows and activities, Deep Agents parent, lane subprocesses, loopback hook callback and ingress routes, chain relay, ingress drainer, retention schedule | None | One base worker per application; lane workers per queue |
| `mc-agent-server` | LangSmith deployment of `deployments/agent-server/langgraph.json` | Async child graphs only (ADR-0006); its own PostgreSQL and Redis (ADR-0017) | HTTPS from workers | One deployment per application; **off until async children are needed** |
| `mc-ingress` | Vercel project from `deployments/ingress-vercel` | Signal Ingress routes | HTTPS | Vercel |
| operator tools | `mission-db`, `missionctl`, `mission-control preflight` | installer, client, read-only readiness | n/a | workstation or CI |

Decisions this fixes (owner may overrule, section 6):

- **The Agent Server is optional in the first production and stays off.** The Deep Agents parent
  in the worker is the production path; synchronous subagents run in-process. When async children
  are needed, the host is a LangSmith Cloud deployment per application; never self-hosted without
  an Enterprise licence, never the business database.
- **The first compute target is one Linux host running the same compose file the developer runs**
  (`deployments/docker/compose.yml`: api plus one worker per application, against Temporal Cloud
  and Supabase). ECS Fargate is the graduation step, from the same image. This is what "closely
  resembles production" means in practice: the local stack and the first production host are the
  same containers with different environment values.
- **The MCP is one tool family mounted in the API.** The coordinator catalog and launch tools move
  onto the operator server, registered when the API composes the catalog and launch services. The
  standalone coordinator runner with its own pools is deleted. A local agent tool that needs stdio
  gets a thin stdio-to-HTTPS bridge that calls the deployed API and nothing else (ADR-0015).
- **Temporal Cloud is the scheduler in every non-test environment**; the compose Temporal server
  stays for tests and the offline stack.

### 3.3 Composition, one root per role

```text
src/mission_control/bootstrap/
  settings/            typed sections reading the MC_* families of docs/ENVIRONMENT.md:
                       db, temporal, api, socket, worker, agent_server, catalog, lanes, storage,
                       knowledge, observability; third-party names kept (LANGSMITH_*, TEMPORAL_*, AWS_*)
  deployment.py        MissionDeployment, ApplicationDeployment, TemporalDeployment (from api.py)
  compose/
    tenant.py          compose_tenant_services(...)  the per-tenant service set both roles share
    api.py             compose_api(deployment, settings) -> ApiComposition (services, MCP, socket)
    worker.py          compose_worker(deployment, application, settings) -> WorkerComposition
    catalog.py, manifests.py, selection.py, subscriptions.py, lanes.py ... (existing modules, moved)
  entrypoints/
    api.py             create_app(): FastAPI + routers + operator MCP + Socket.IO; the only ASGI app
    worker.py          run()
    preflight.py       read-only readiness
    ingress.py         the slim edge app
    cli.py             `mission-control` console script: api | worker | preflight
```

Retired, not aliased: `bootstrap/realtime.py`, `bootstrap/technical_api.py`,
`bootstrap/runtime_control.py`, `bootstrap/local_operator.py` (its admissions and payload store
become ordinary settings of the api role), `interfaces/mcp/__main__.py` and
`coordinator_http_client.py`, `interfaces/http/control_plane.py` and the `/control-plane/v1` and
`/run-control/v1` facades. Tests and fixtures that import them move to the new roots.

`Settings` becomes typed sub-models over the `MC_*` families (`MC_DB_RUNTIME_DSN`,
`MC_DB_PLANE`, `MC_API_PORT`, `MC_WORKER_ROLE`, `MC_AGENT_SERVER_*`, `MC_SOCKET_*` ...). Every
old name is removed from code, `.env.example`, the runbooks and the generators in the same
change (naming rule 8); `make env-check` fails on an unknown name. The owner's `.env` and the
Sprint OC runtime-env generator are rewritten in the same change; `config/local-env-files.yaml`
maps the `.secrets` plane files onto the `MC_*` names when running locally.

### 3.4 Surfaces by lifecycle phase (target)

| Phase | HTTP (`/v1/applications/{app}`) | MCP tool (one family) | `missionctl` | Skill bundle |
| --- | --- | --- | --- | --- |
| Discovery | `catalog/*`, `lanes`, `models`, `selection/search`, `selection/check` | `search_capabilities`, `get_capability`, `pin_capability`, `discover_mcp_servers`, `discover_agent_skills`, `inspect_external_candidate`, `mission_search`, `selection_check`, `lane_list`, `model_list` | `catalog`, `lane`, `model`, `search`, `workspace check` | `mission-control-catalog` |
| Spawn | `missions:compile\|preflight\|submit\|start`, `missions/{id}/runs`, `run-requests`, `runs/{id}/launch` | `mission_preflight`, `mission_manifest_compile\|submit`, `mission_run_start`, `validate_workflow_design`, `prepare_workflow_launch`, `launch_workflow` | `mission`, `run admit\|start` | `mission-control-author` |
| Lifecycle | `runs/{id}/commands`, `snapshots`, `forks`, `reconcile-unit`, `points:reconcile`, `human-tasks`, `coordinator-inboxes/*`, `subscriptions`; worker loopback `internal/hook-callback`; edge `ingress/*` | `mission_command_send`, `mission_run_fork`, `mission_human_task_*`, `mission_governed_*`, `coordinator_inbox_*`, `signal_emit` (ingress) | `command`, `run snapshot\|fork\|reconcile`, `wait`, `inbox`, `subscribe` | `mission-control-intervene`, `mission-control-observe`, `mc-signals` |
| Results | `runs`, `runs/{id}/inspection\|transcript\|outputs\|evidence\|artifacts\|points\|closures`, `chains`, **new** `runs/{id}/results` (outputs, fulfillment, evidence and the application content pointers stamped by origin identity) | `mission_run_inspect\|transcript\|list\|search\|outputs\|points`, `get_workflow_result`, `mission_chain_inspect`, **new** `mission_run_results` | `run inspect\|transcript\|list\|search\|outputs\|results`, `outputs`, `chain` | `mission-control-observe`, `mission-control-compose` |

The results router adds no cross-database join: it returns Mission Control facts plus
`application_refs` (application id, content kind, native id, origin run id) so the caller
continues in the application's own API.

### 3.5 Repository structure (target)

```text
platform/agentic-mission-control/
  src/mission_control/{contracts,domain,application,adapters,interfaces,bootstrap}   (layering unchanged)
  packages/mission-control-db-contract/     common SQL, releases, mission-db, release tooling (from scripts/)
  integrations/biotech/                      optional, never imported by the kernel (unchanged)
  config/           env.registry.yaml, local-env-files.yaml (naming program section 5)
  deployments/
    docker/        Dockerfile (targets: api, worker), compose.yml (api + workers), compose.infra.yml (pg, redis, temporal for tests)
    agent-server/  langgraph.json, runtime.env (from root agent_server/)
    aws/           ECS renderer and infrastructure (merged cloud_runtime + worker-aws)
    ingress-vercel/
    ai-engineer/, biotech/, cognition-profiles/, hosted-packs/, examples/
  skills/          shipped agent skill bundles (unchanged)
  scripts/dev/     developer helpers only
  tests/           unit, architecture, conformance, integration, acceptance, qualification; fixture drivers from scripts/
  experiments/     stays, excluded from the wheel and the gates
  docs/            knowledge, adr, specs, ENVIRONMENT.md
  .github/workflows/ci.yml   make ci, image build, compose smoke
```

Removed: root `agent_server/` (moved), `Dockerfile.schema-experiment`, `docker-compose.temporal.yml`
(folded into `compose.infra.yml` profiles), `archive/`, the per-release `scripts/prepare_release_*.py`
and `scripts/release_*/` (moved into the db-contract package), fixture drivers in `scripts/`
(moved under `tests/fixtures/drivers/`).

## 4. Refactor work packages

Each package lands on `main` when its proof passes (startup mode). The order keeps the API and
worker running after every package.

| WP | Change | Proof |
| --- | --- | --- |
| WP1 Settings | Typed sub-models over the `MC_*` families (naming program 5.1), no aliases; `config/env.registry.yaml`, generated `.env.example`, `docs/ENVIRONMENT.md`, `config/local-env-files.yaml`; rewrite the runbooks, the Sprint OC runtime-env generator, the agent-server runtime env and the Cursor cloud scripts; `make env-check` becomes the registry drift check | unit tests for settings; `make check`; `make env-check` |
| WP2 Composition roots | Extract `bootstrap/compose/{tenant,api,worker}.py` from `api.py`, `composition.py` and `worker.py`; `bootstrap/deployment.py` for the deployment models; retire `realtime`, `technical_api`, `runtime_control`, `local_operator`; Socket.IO mounted by `create_app` behind `MC_SOCKET_ENABLED` | integration: `test_mission_control_bootstrap_postgres`, `test_mission_socket_postgres`, `test_mission_worker_startup` rewired; an architecture test that only `bootstrap/entrypoints` imports `bootstrap/compose` |
| WP3 One MCP | Register the coordinator catalog and launch tools on the operator server when the API composes catalog, discovery and launch services; delete `interfaces/mcp/__main__.py`, `coordinator_http_client.py`, `coordinator_bootstrap.py`; add `missionctl mcp-bridge` (stdio to HTTPS) | acceptance: the tool list over the mounted server equals the documented family; wake-channel tests |
| WP4 Entrypoints and containers | `mission-control api\|worker\|preflight` console script; `deployments/docker/Dockerfile` with `api` and `worker` targets; `compose.yml` running the api plus one worker per application against configurable Temporal and PostgreSQL; `compose.infra.yml` for tests; `make dev` brings up infra plus app | compose smoke: `/health/ready` 200, the worker polls its queues, one offline manifest start settles |
| WP5 Results router | `GET runs/{id}/results` with outputs, fulfillment, evidence and `application_refs`; MCP `mission_run_results`; `missionctl run results` | unit over in-memory ports; integration on PostgreSQL with an origin-stamped fixture |
| WP6 Repository layout | Move `agent_server/` to `deployments/agent-server/`; merge `cloud_runtime` and `worker-aws` into `deployments/aws/`; move release tooling into the db-contract package and fixture drivers into `tests/fixtures/drivers/`; delete `Dockerfile.schema-experiment`, `archive/`, `docker-compose.temporal.yml` | `make ci`; `make docs-check`; `uv run pytest tests/unit/agent_server/test_canonical_deployment.py` with the new path |
| WP7 CI | `.github/workflows/ci.yml`: `make ci`, image build for both targets, compose smoke | first green run |
| WP8 Decision and docs | ADR-0070 (production topology, one composition per role, clients through the API, Agent Server optional); update `knowledge/{deployment,interfaces,operations,coordinator-surface}.md`, the `AGENTS.md` code map, the operator guide; the WSL2 runbook is replaced by the compose runbook | `make docs-check`, retrieval gate |

Out of scope, stated so it is not implied: moving the provider lane packages (Cursor, Codex,
Claude, hosted lanes, 33k LOC) stays as is; no change to domain, application or adapter
boundaries; no Agent Server Postgres edition; no AWS provisioning; no W1 qualification work.

## 5. What the owner gets after the refactor

- `make dev` starts PostgreSQL, Redis, Temporal, the API container and one worker container per
  application; the same `compose.yml` with `TEMPORAL_TARGET=cloud` and Supabase DSNs is the
  first production host.
- One ASGI application, one MCP tool family, one CLI, one skill router, all behind the same
  authenticated API.
- Every process role reads only its own `MC_*` section plus the shared ones; `.env.example` is
  generated from the registry and `make env-check` enforces it.
- The Agent Server is a documented optional role with a decided host, not a development server
  pretending to be one.

## 6. Owner decisions requested

| Id | Decision | Recommendation |
| --- | --- | --- |
| PA-D1 | Agent Server in the first production | Off; synchronous subagents in-process; LangSmith Cloud deployment per application when async children are needed |
| PA-D2 | First compute target | One Linux host running `deployments/docker/compose.yml`; Fargate from the same image later |
| PA-D3 | Coordinator MCP standalone runner | Delete; one tool family on the API mount; stdio bridge for local tools |
| PA-D4 | Provider lane packages | Leave in place in this refactor |
| PA-D5 | Environment names | `MC_*` families of the naming program, clean switch, no aliases (owner stated 2026-11-06) |
| PA-D6 | Proof facades (`technical_api`, `runtime_control`, `local_operator`) | Retire; their admissions and payload store become api-role settings |
