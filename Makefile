# Mission Control developer entrypoints.
#
# Every target is independent; composition targets at the bottom chain them.
# `make help` lists everything. Variables can be overridden per call, e.g.
#   make server PORT=8100 RELOAD=1
#   make infra-logs SERVICE=temporal
#
# Recipes run under `sh` (Git for Windows provides one), so the same Makefile works from
# PowerShell, Git Bash, WSL and the Cursor cloud image.

.DEFAULT_GOAL := help
SHELL := sh

# --- Tooling ---------------------------------------------------------------------------
UV        ?= uv
RUN       ?= $(UV) run --no-sync
COMPOSE   ?= docker compose
COMPOSE_TEMPORAL_ONLY ?= docker compose -f docker-compose.temporal.yml
COMPOSE_APPLICATION   ?= docker compose -f deployments/docker/compose.yml
# The one console entrypoint per process role (`mission-control api | worker | preflight`), in
# its module form so it runs before the environment is re-synced after a pull.
MISSION_CONTROL ?= $(RUN) python -m mission_control.bootstrap.cli

# --- Application processes --------------------------------------------------------------
HOST        ?= 127.0.0.1
PORT        ?= 8000
RELOAD      ?= 0
AGENT_PORT  ?= 2024
MCP_PORT    ?= 8010
MCP_PATH    ?= /mcp

# --- Infrastructure (host-side ports; see docker-compose.yml) ---------------------------
MC_LOCAL_DB_PORT ?= 55432
REDIS_PORT                ?= 16379
TEMPORAL_UI_PORT          ?= 8080
SERVICE                   ?=

# --- Tests -------------------------------------------------------------------------------

# `mission-control api` serves the uvicorn factory on the API loop factory itself (W1 D3: a
# SelectorEventLoop on Windows for psycopg async, uvicorn's auto loop elsewhere).
API_FLAGS := --host $(HOST) --port $(PORT)
ifeq ($(RELOAD),1)
API_FLAGS += --reload
endif

.PHONY: help \
	install install-all lock lock-check lock-upgrade outdated tree hooks doctor \
	infra-up infra-down infra-restart infra-ps infra-logs infra-pull infra-config \
	db-up redis-up temporal-up temporal-only-up temporal-only-down temporal-ui temporal \
	psql psql-temporal redis-cli \
	preflight server worker agent-server mcp-server health openapi socketio-smoke missionctl \
	local-infra image \
	fmt fmt-check lint lint-fix typecheck typecheck-fast typecheck-watch typecheck-daemon \
	deps-check audit links precommit skills-references skills-manifest skills-check \
	manifest-schemas \
	manifest-schemas-check seeds-validate check ci \
	lane-qualify \
	clean up dev down stop status

# ========================================================================================
help: ## Show this help
	@$(RUN) python scripts/dev/make_help.py $(MAKEFILE_LIST)

# ========================================================================================
##@ Environment

install: ## Sync runtime + dev + dbcontract + biotech (needed by the unit suite)
	$(UV) sync --group dbcontract --group biotech

install-all: ## Sync every dependency group (biotech, dbcontract, notebooks)
	$(UV) sync --all-groups

lock: ## Re-resolve uv.lock without upgrading pinned versions
	$(UV) lock

lock-check: ## Fail if uv.lock is out of date with pyproject.toml
	$(UV) lock --check

lock-upgrade: ## Upgrade every dependency within its constraints, then sync
	$(UV) lock --upgrade
	$(UV) sync --all-groups

outdated: ## List installed packages with newer releases
	$(UV) pip list --outdated

tree: ## Show the resolved dependency tree (depth 1)
	$(UV) tree --depth 1

hooks: ## Install the git pre-commit hook (prek, a Rust pre-commit runner)
	$(RUN) prek install

doctor: ## Print tool versions and check the local toolchain
	@echo "uv:      $$($(UV) --version)"
	@echo "python:  $$($(RUN) python --version)"
	@echo "ruff:    $$($(RUN) ruff --version)"
	@echo "mypy:    $$($(RUN) mypy --version)"
	@echo "ty:      $$($(RUN) ty --version)"
	@echo "pytest:  $$($(RUN) pytest --version 2>&1 | tail -1)"
	@echo "make:    $$(make --version | head -1)"
	@echo "docker:  $$(docker --version)"
	@echo "compose: $$($(COMPOSE) version)"

# ========================================================================================
##@ Infrastructure (Docker Compose: PostgreSQL + pgvector, Redis, Temporal, Temporal UI)

infra-up: ## Start all compose services detached and wait until healthy
	$(COMPOSE) up -d --wait

infra-down: ## Stop and remove compose containers (volumes are kept)
	$(COMPOSE) down

infra-restart: ## Restart compose services (or one with SERVICE=name)
	$(COMPOSE) restart $(SERVICE)

infra-ps: ## Show compose service status
	$(COMPOSE) ps --all

infra-logs: ## Follow compose logs (all, or SERVICE=name)
	$(COMPOSE) logs -f --tail=200 $(SERVICE)

infra-pull: ## Pull the pinned images
	$(COMPOSE) pull

infra-config: ## Validate the compose files
	$(COMPOSE) config --quiet
	$(COMPOSE_TEMPORAL_ONLY) config --quiet
	$(COMPOSE_APPLICATION) config --quiet
	@echo "compose configuration is valid"

db-up: ## Start only the application PostgreSQL
	$(COMPOSE) up -d application-postgres

redis-up: ## Start only Redis
	$(COMPOSE) up -d redis

temporal-up: ## Start the Temporal stack (server, schema job, namespace job, UI)
	$(COMPOSE) up -d temporal temporal-create-namespace temporal-ui

temporal-only-up: ## Start the isolated Temporal-only stack (docker-compose.temporal.yml)
	$(COMPOSE_TEMPORAL_ONLY) up -d

temporal-only-down: ## Stop the isolated Temporal-only stack
	$(COMPOSE_TEMPORAL_ONLY) down

temporal-ui: ## Print the Temporal UI URL
	@echo "Temporal UI: http://127.0.0.1:$(TEMPORAL_UI_PORT)   gRPC: 127.0.0.1:7233"

temporal: ## Run the Temporal CLI inside the admin-tools container, e.g. make temporal ARGS="workflow list"
	$(COMPOSE) --profile tools run --rm temporal-admin-tools temporal $(ARGS)

psql: ## Open psql on the application database (belllabs)
	$(COMPOSE) exec application-postgres psql -U belllabs -d belllabs

psql-temporal: ## Open psql on the Temporal persistence database
	$(COMPOSE) exec temporal-postgres psql -U temporal

redis-cli: ## Open redis-cli on the compose Redis
	$(COMPOSE) exec redis redis-cli

# ========================================================================================
##@ Application processes

preflight: ## Read-only validation of the configured Mission Control installation (mission-control preflight; ARGS="..." passes through)
	$(MISSION_CONTROL) preflight $(ARGS)

server: ## Start the scoped Mission Control API (mission-control api; RELOAD=1 for autoreload)
	$(MISSION_CONTROL) api $(API_FLAGS)

worker: ## Start the installation-bound Temporal worker (mission-control worker)
	$(MISSION_CONTROL) worker

agent-server: ## Start the bounded Agent Server (langgraph dev)
	$(RUN) langgraph dev --config agent_server/langgraph.json --host $(HOST) --port $(AGENT_PORT) --no-browser

mcp-server: ## Start the Coordinator FastMCP server (Streamable HTTP) for Cursor/dashboard testing
	$(RUN) python -m mission_control.interfaces.mcp --host $(HOST) --port $(MCP_PORT) --path $(MCP_PATH) $(ARGS)

health: ## Probe the API liveness and readiness endpoints
	curl -fsS http://$(HOST):$(PORT)/health/live && echo
	curl -fsS http://$(HOST):$(PORT)/health/ready && echo

openapi: ## Download the OpenAPI document to .scratch/openapi.json
	@mkdir -p .scratch
	curl -fsS http://$(HOST):$(PORT)/openapi.json -o .scratch/openapi.json
	@echo "wrote .scratch/openapi.json"

socketio-smoke: ## Run the Socket.IO smoke client against the API
	$(RUN) python scripts/socketio_smoke.py

missionctl: ## Run the authenticated CLI, e.g. make missionctl ARGS="run inspect RUN_ID"
	$(RUN) missionctl $(ARGS)

# ========================================================================================
##@ Today's local PostgreSQL 17 and the application images (the local stack is ./dev up's)

local-infra: ## Start only PostgreSQL 17 + pgvector for the local stack (127.0.0.1:55434) and wait until healthy
	$(COMPOSE) up -d --wait application-postgres-17

image: ## Build the application images (api and worker targets) from the uv lockfile
	$(COMPOSE_APPLICATION) build

# ========================================================================================
##@ Quality

fmt: ## Format code and apply safe lint fixes (ruff)
	$(RUN) ruff format .
	$(RUN) ruff check . --fix

fmt-check: ## Fail if formatting would change anything
	$(RUN) ruff format --check .

lint: ## Lint without modifying files
	$(RUN) ruff check .

lint-fix: ## Lint and apply safe fixes only
	$(RUN) ruff check . --fix

typecheck: ## Authoritative type gate (mypy, ~1-2 min cold, incremental afterwards)
	$(RUN) mypy

typecheck-fast: ## Fast type feedback (ty, seconds)
	$(RUN) ty check

typecheck-watch: ## Re-run ty on every file change
	$(RUN) ty check --watch

typecheck-daemon: ## Incremental mypy via the dmypy daemon (fast re-runs)
	$(RUN) dmypy run -- src/mission_control

deps-check: ## Detect undeclared, unused or transitive-only imports (deptry)
	$(RUN) deptry src

audit: ## Scan uv.lock for known vulnerabilities (uv-secure via uvx)
	$(UV)x uv-secure uv.lock

links: ## Validate relative Markdown links in docs
	$(RUN) python docs/tools/check_links.py

docs-check: ## Every offline documentation check: OKF bundle, AGENTS.md index, program ledgers, links, skill manifests
	$(RUN) python docs/tools/check_docs.py

skills-link: ## Create the machine-local .claude/skills links onto .agents/skills (Claude Code)
	$(RUN) python scripts/dev/link_claude_skills.py

precommit: ## Run every pre-commit hook against all files
	$(RUN) prek run --all-files

skills-references: ## Rewrite the coordinator bundles' references/guide-*.md from the guide (then bump the bundle version and run skills-manifest)
	$(RUN) python scripts/skills_from_guide.py --write

skills-manifest: ## Rewrite skills/*/manifest.json digests from the files on disk
	$(RUN) python scripts/skills_manifest.py --write

skills-check: ## Fail if a generated reference differs from the guide, an imported skill copy differs from its record, or a skills/*/manifest.json digest drifted from disk
	$(RUN) python scripts/skills_from_guide.py --check
	$(RUN) python scripts/skills_import.py --check
	$(RUN) python scripts/skills_manifest.py --check

manifest-schemas: ## Regenerate the Mission Manifest JSON Schemas under src/mission_control/contracts/schemas
	$(RUN) python scripts/manifest_schemas.py --write

manifest-schemas-check: ## Fail if a committed Mission Manifest JSON Schema drifted from the models
	$(RUN) python scripts/manifest_schemas.py --check

PROFILE ?= cursor_local
lane-qualify: ## Lane qualification: offline fixture, lane conformance and replay suites; LIVE=1 adds the paid, owner-run drill with a finite MC_PAID_BUDGET_USD for PROFILE=cursor_local|cursor_cloud|claude_agent_sdk|codex
	$(UV) run --no-sync --group biotech python scripts/lane_qualify.py --profile $(PROFILE) $(if $(LIVE),--live,)

seeds-validate: ## Fail if a seed Capability Pin does not parse or a tools/list digest drifted
	$(RUN) python scripts/seeds_validate.py

check: lint fmt-check typecheck-fast deps-check skills-check ## Fast local gate (the test suite was removed 2026-11-29 ahead of the rebuild)

ci: lock-check lint fmt-check typecheck deps-check links ## Full gate: everything that needs no live infrastructure

# ========================================================================================
##@ Housekeeping and composition

clean: ## Remove tool caches, coverage output and __pycache__ (never .venv or volumes)
	$(RUN) python scripts/dev/clean_caches.py

dev: ## The local stack of deployments/local/compose.yaml, installed: ./dev up (02, 7.4)
	./dev up

up: infra-up preflight server ## infra-up -> preflight -> server

down: infra-down ## Alias for infra-down

stop: infra-down ## Alias for infra-down

status: infra-ps ## Compose status plus API health (if the server is running)
	-@$(MAKE) --no-print-directory health
