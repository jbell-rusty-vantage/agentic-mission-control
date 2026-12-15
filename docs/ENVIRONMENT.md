# Environment and release inspection

## Which installation am I looking at?

| Question | Inspect | What it establishes |
| --- | --- | --- |
| Is this a prepared checkout? | `./dev status` and Git status | Local branch, tracking counts, hooks and selected stack settings. The main worktree supplies generated settings if this is a linked worktree. Health probes only run for a configured stack. Missing settings leave `up` false. |
| Which release does this source declare? | [release.py](../src/mission_control/release.py) and [startup](../src/mission_control/application/edge/startup.py) | This tree declares `dev`. Startup compares integer triples in the range 2.1.0 inclusive to 3.0.0 exclusive. Passing this check alone cannot establish exact compatibility. |
| What does an authorized server report? | [system_status](operations/system.md#system_status) via `missionctl system status --json` with the intended profile | This contacts a server. Check release, oldest client, registry hash, production flag, per-service probes and database contract version. [Status reader](../src/mission_control/application/edge/show_status.py) uses two-second limits. A null version is unobserved. The example reply is illustrative. |
| May it use this database? | [Operating boundaries](OPERATING.md#boundaries-and-invariants-rule--what-enforces-it) and the BellLabs register | Require the right store, scoped binding and exact release evidence. Stop on disagreement or missing evidence. Neither a package pin nor the startup range authorizes attaching MC 2.2.1 to the canonical aggregate with MC 2.1.0. |

The research stack, development stack and staged Knowledge Services executor have separate configurations.
Identify the data owner before connecting. A server's MC reading does not establish the KS SQL release.
For an offline walk use `./dev up --help`, `./dev send --help`, `./dev watch --help` and `./dev down --help`.
These exact calls use [shared argument definitions](../tools/dev/runner_arguments.py) before loading the
runtime. Actual startup invokes an installer. Sending with `--no-approve` still submits.

## Process settings

[Schema](../src/mission_control/application/edge/settings_schema.py) defines the readers, forms and
presence checks. [Process settings](../src/mission_control/bootstrap/process_settings.py) selects only
that reader's nonempty values. [Stack setup](../tools/dev/stack.py) writes
`deployments/local/.generated/local.env`. Keep it private. A deployed process uses its own environment.
The installer receives administrative credentials. Each runtime login has its own URL.
Optional below means the initial presence check allows absence. A feature or a later startup check
can still require it.

| Setting | Readers | Presence | Purpose |
| --- | --- | --- | --- |
| `MC_INSTALLATION` | api, scheduler, work, ingress, exit, install | required | Installation identity |
| `MC_DATABASE_URL_API` | api, install | required | Postgres login endpoint for this role |
| `MC_DATABASE_URL_DECIDER` | scheduler, install | required | Postgres login endpoint for this role |
| `MC_DATABASE_URL_DISPATCHER` | scheduler, install | required | Postgres login endpoint for this role |
| `MC_DATABASE_URL_VIEWS` | scheduler, install | required | Postgres login endpoint for this role |
| `MC_DATABASE_URL_DRAINER` | scheduler, install | required | Postgres login endpoint for this role |
| `MC_DATABASE_URL_UNIT` | work, install | required | Postgres login endpoint for this role |
| `MC_DATABASE_URL_INGRESS` | ingress, install | required | Postgres login endpoint for this role |
| `MC_DATABASE_URL_EXIT` | exit, install | required | Postgres login endpoint for this role |
| `MC_DATABASE_URL_ADMIN` | install | required | Postgres login endpoint for this role |
| `MC_TEMPORAL_ADDRESS` | api, scheduler, work | required | Workflow service endpoint |
| `MC_TEMPORAL_NAMESPACE` | api, scheduler, work | required | Workflow isolation boundary |
| `MC_API_BIND` | api | required | API and MCP listener |
| `MC_INGRESS_BIND` | ingress | required | Signal and callback listener |
| `MC_SCHEDULER_HEALTH_BIND` | scheduler | required | Scheduler readiness listener |
| `MC_WORK_HEALTH_BIND` | work | required | Worker readiness listener |
| `MC_AGENT_SLOTS` | work | required | Concurrent agent capacity |
| `MC_HOLD_DIR` | work | optional | Local hold files |
| `MC_API_URL` | api, install | required | Client-facing API address |
| `MC_PAGES_ORIGIN` | api | optional | Browser page origin |
| `MC_PAGE_KEY_FILE` | api | optional | Confirmation page signing material |
| `MC_ISSUER` | api, install | optional | Identity issuer, defaults from installation |
| `MC_ISSUER_JWKS` | api, install | required | Public verification keys |
| `MC_ISSUER_KEY_FILE` | install | required | Private signing material |
| `MC_INSTALLATION_FILE` | api, install | required | Installation seed document |
| `MC_PRODUCTION` | api, scheduler, work, ingress, exit | optional | Production restrictions, including scripted-model refusal |
| `MC_EGRESS_PROXY` | api, work | optional | Opt-in development provider transport |
| `MC_OBJECT_STORAGE_URL` | api, scheduler, work | required | Object service endpoint |
| `MC_SEED_DIR` | api | optional | Catalog seed override |
| `MC_KNOWLEDGE_BINDING_FILE` | work | optional | Worker binding to KS |
| `MC_KNOWLEDGE_WORKFLOW_FILE` | api, scheduler, work | optional | Workflow routes and credentials for KS stages |
| `MC_KNOWLEDGE_WAKE_FILE` | ingress | optional | Signed KS callback verification |
| `MC_EXPORT_BINDINGS_FILE` | api, work | optional | Permitted destinations for export |
| `MC_EFFECT_TARGETS_FILE` | work | optional | Worker effect destinations |
| `MC_NOTEBOOK_BINDING_FILE` | api, work | optional | Workspace takeover binding |
| `MC_PROVIDER_TABLE_DIR` | api, work | required | Provider capability declarations |
| `MC_IMPORT_SOURCES_FILE` | api | optional | Allowlisted catalog sources |
| `MC_SCHEMA_WORKSPACE_DIR` | api | optional | Contract checkout for stage schema cuts |
| `MC_OBJECT_STORAGE_REGION` | api, scheduler, work | required | Object service region |
| `MC_OBJECT_STORAGE_BUCKET` | api, scheduler, work | required | Body custody bucket |
| `MC_OBJECT_STORAGE_ACCESS_KEY_FILE` | api, scheduler, work | required | Object service credentials |
| `MC_SANDBOX_PROVIDER` | api, work | optional | Default sandbox implementation |
| `MC_SANDBOX_DOCKER_HOST` | work | optional | Sandbox daemon endpoint |
| `MC_EXIT_BIND` | exit | optional | Exit proxy listener |
| `MC_EXIT_HEALTH_BIND` | exit | optional | Exit health listener |
| `MC_EXIT_AUTHORITY_FILE` | exit | required | Exit signing authority |
| `MC_SECRETS_KEY_FILE` | api, work, exit | optional | Secret store key material |
| `MC_OWN_HOSTS` | api, work, exit | optional | Installation hosts to protect |
| `MC_EXIT_CACHE_SECONDS` | exit | optional | Exit cache lifetime |
| `MC_EXIT_FIXTURE_HOSTS` | exit | optional | Development host mappings |
| `MC_EXIT_FIXTURE_AUTHORITY_FILE` | work, exit | optional | Fixture trust material |
| `MC_SANDBOX_SUBNETS` | work | optional | Sandbox networks |
| `MC_SANDBOX_EXIT_CONTAINER` | work | optional | Exit container identity |
| `MC_SANDBOX_EXIT_URL` | work | optional | Proxy address for sandboxes |
| `MC_EXIT_AUTHORITY_CERT_FILE` | work | optional | Exit trust certificate |
| `MC_LANGSMITH_ENDPOINT` | work | optional | LangSmith service location |

[Development provider proxy](../src/mission_control/adapters/local/provider_proxy.py) additionally needs
`HTTPS_PROXY` with explicit development mode and proxy opt-in. `SSL_CERT_FILE` may supply an absolute
certificate path. Provider credentials belong in the tenant store. Do not put them into manifests,
terminal arguments or prompts. Production [exit startup](../src/mission_control/bootstrap/exit_process.py)
requires protected hosts and rejects fixture settings.

## Tool settings outside the process schema

- [Search](../tools/search/search.py) can include specifications via `DEV_SPECS_DIR`. The issue and
  provenance tools need that directory. [Canon pull](../tools/canon/pull.py) uses `DEV_CANON_DIR`.
  Review uses `DEV_AGENT`. [Hook ledger lookup](../tools/hooks/commit_owed.py) honors `DEV_LEDGER_DIR`.
  [Reviewer dispatch](../tools/hooks/second_pass.py) reads `DEV_SECOND_PASS`, `DEV_SECOND_PASS_CHILD`,
  `DEV_SECOND_PASS_BACKEND`, `CLAUDE_PROJECT_DIR`, `CLAUDECODE` or `CODEX_THREAD_ID` across the hook chain.
  Keep installed hooks. [Setup](../tools/dev/dev_setup.py) treats `CI` specially.
- Local tooling uses `COMPOSE_PROJECT_NAME`, `DEV_CLAIM_WAIT_SECONDS` and generated
  `MC_LOCAL_POSTGRES_PORT`, `MC_LOCAL_TEMPORAL_PORT`, `MC_LOCAL_OBJECT_STORAGE_PORT`.
  [Cloud stack](../tools/dev/cloud_stack.py) checks `DOCKER_HOST`, `DOCKER_CONFIG` and supports
  `DEV_MC_CLOUD_SUBNET`. [Catalog proof](../tools/dev/catalog_mcp_proof.py) needs `DEV_POSTGRES_URL`.
- [AI Engineer cloud inspection](../tools/dev/aieng_cloud.py) uses `AIENG_MC_INSTALLATION`,
  `TEMPORAL_CLOUD_NAMESPACE`, `TEMPORAL_CLOUD_ADDRESS` and `TEMPORAL_CLOUD_API_KEY` for history.
  Artifact access needs `AIENG_DB_PUBLISHABLE_KEY` and `AIENG_STORAGE_ACCESS_TOKEN`.
  See [plane registry](../tools/dev/planes.toml) for target-specific credential names.
  No cloud, database or service credentials are required for local help.
