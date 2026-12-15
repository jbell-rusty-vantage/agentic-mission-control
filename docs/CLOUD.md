# Mission Control in an isolated AI Engineer backend

Claude Code and Codex run the same [shared launcher](https://github.com/jbell-rusty-vantage/belllabs-design/blob/main/platform/environment/AI-ENGINEER-CLOUD.md). Use four clean, independent Git clones under a common parent, a local Docker engine, Compose v2, uv and the other prerequisites from that guide. Run the following from the common parent. Use [hosted inspection](AI-ENGINEER-CLOUD.md) separately.

```sh
./belllabs-design/belllabs doctor
./belllabs-design/belllabs install
./belllabs-design/belllabs up ai-engineer
./belllabs-design/belllabs status
./belllabs-design/belllabs verify
./belllabs-design/belllabs evidence
./belllabs-design/belllabs mission
```

The last command submits the quota example for **human review**. For your own workflow use `mission --manifest /absolute/mission.yaml --inputs /absolute/inputs.json`. The inputs file is optional. Never put credentials in the manifest or inputs. A new submission returns the run and approval IDs plus the sealed hashes. Preserve the exact bytes and inputs for recovery. Repeat the same command to reopen the original seal. The command reports the current approval state and never starts a run.

Read the plan with `launch_plan` and the approval with `launch_approval`. A person needs the complete plan, effective grants, budget, configuration hash, plan hash and renderer version. If the plan is truncated, stale, changed, or no approved channel exists for the person, leave the run pending. Follow the [stage graph launch procedure](STAGE-GRAPH-RUNS.md) for the person-only decision and separate start. An agent must never open the reviewer's profile to act for a person. The default owner route of `./dev send` approves and starts. Use the shared `mission` command for a hold.

## What starts

The launcher calls `uv run --no-sync python -X utf8 -m tools.dev.cloud ACTION --state ABS` from this clone. Keep the default private state directory `.belllabs` outside Git. Retain it with the same four checkouts for the life of this task.

1. `prepare` pairs the state with `deployments/local/.generated`, creates a unique Compose project, runs the local stack installer with database target `stack` and loads the compiler seed `seed_f0` alongside the shipped catalog. The synthetic identities are `cloud-reviewer` and `cloud-author`. The author can compose, submit, inspect and start an approved launch. Its catalog grants are limited to `transfer_profile:standard`, `provider:deep_agents` and `model:default`.
2. The MC runtime uses its own PostgreSQL 16 database with MC contract **2.2.1** (the Frontier Labs schema; the overnight cloud qualification of 15 December ran on 2.1.8 and has to be repeated). AI Engineer aggregate **0.15.0** separately pins MC **2.1.0** and KS **2.7.0**. KS uses the aggregate. The runtime never migrates or uses that older MC component. This split is confined to the disposable lab. A hosted change requires the normal release and owner gates.
3. MC signs with an installation-local Ed25519 key. Only public keys and issuer metadata go into `mc/issuer.json`. KS publishes its readiness and expected bindings. `bind` independently derives the tenant, installation, profile and offer hashes, verifies the signed native `knowledge.describe` response against the worker descriptor in [cloud_knowledge.py](../tools/dev/cloud_knowledge.py), then checks the separate signed workflow descriptor. The worker digest and installer manifest cover different bytes.
4. The API, scheduler and worker load `MC_KNOWLEDGE_WORKFLOW_FILE` for the scoped author and the two free offers `quota_source@1` and `quota_lookup@1`. Temporal retries the same operation while it is pending. No wake callback is required. Optional `up ai-engineer --native-profile candidate` on a separate task adds a worker candidate binding and a distinct publisher terminal admission binding. It grants neither approval nor permission to publish a user's report. The quota test exercises neither effect.
5. `status` checks all four host roles, the five Compose services, the sandbox exit health check, signed custody bucket access, the MC release and Temporal 1.31.0. It checks the configured bindings and process identities. `verify` additionally exercises the signed requests and actual run. Exit health alone does not prove a browser or vendor mission.

## What verification proves

Only the embedded [quota workflow](../tools/dev/cloud_launch.py) can enter the synthetic test approval path. The client changes a route to a paid one and expects refusal. It composes and submits the original over HTTP, retries the same submit ID and checks the plan hash, complete sections, one knowledge stage and absence of budget and hooks. It exercises refusal of a premature start, agent approval and a changed plan before the disposable launch test's synthetic person answers the exact seal. This decision cannot authorize a different submission. A retry after approval resumes the same run.

The scheduler and worker retrieve the May 2 quota as known on May 4. MC checks that the scoped author cannot open the approving person's output. The synthetic reviewer reopens revision 1, checks the bytes, hash, settlement, operation and receipt and writes `mc/verified.json`. KS must independently read the captured editions, verify the quoted span and recover exactly one completion receipt for this run with matching digest and zero cost. Accept the combined launcher result only after both checks pass. The test also expects wrong tenant and stale catalog credentials to fail. It makes no live inference or paid request.

## Optional tenant credentials and live authoring

Only a person with authority over this private development task should perform this procedure. Use **new clean clones and a separate private state directory**. Supply selected credentials through the runtime's protected task environment. Never copy a private environment file, store credentials in a setup snapshot or pass values on the command line. Scope real secrets to a trusted environment with access controls appropriate for the person profile and the database. The development seed and synthetic identities are unsuitable for production.

```sh
export BELLLABS_STATE="$PWD/.belllabs-live"
./belllabs-design/belllabs up ai-engineer --profile live
./belllabs-design/belllabs status --profile live
./belllabs-design/belllabs secrets --profile live --name openai_api_key
```

Repeat `--name` only for approved destinations. The launcher sends selected values on a private pipe. MC checks the [tenant mapping](../deployments/local/secrets.toml) before import and reads back active names and hosts. A repeat leaves an active secret unchanged. A changed host set or inactive secret requires operator review. Use the secret management API for an explicitly authorized rotation. Revoke or rotate at the supplier before discarding the installation.

| Protected input | Tenant name | Only approved hosts |
| --- | --- | --- |
| `SECOND_OPENAI_API_KEY` | `openai_api_key` | `api.openai.com` |
| `SECOND_ANTHROPIC_API_KEY` | `anthropic_api_key` | `api.anthropic.com` |
| `TAVILY_API_KEY` | `tavily_api_key` | `mcp.tavily.com`, `api.tavily.com` |
| `FIRECRAWL_API_KEY` | `firecrawl_api_key` | `mcp.firecrawl.dev`, `api.firecrawl.dev` |

Provider clients ignore ambient proxy settings by default. When the operator requires a trusted development proxy, set `MC_EGRESS_PROXY=env`, `HTTPS_PROXY` to an HTTP(S) proxy origin without credentials and optionally `SSL_CERT_FILE` to an absolute trusted PEM bundle **before** live startup and each resume. Only approved HTTPS origins on port 443 can use this option. Loopback stays direct, redirects are disabled and TLS verification stays on. The proxy must itself be trusted to handle the selected data. A refusal from the proxy is a connectivity failure. The loopback tests exercise the installed SDK and MCP transports up to a refused CONNECT.

Import does not admit a model, expand the quota author, authorize a payment or run a workflow. `verify` refuses the live profile. `mission --profile live` still uses the restricted author. For a separately approved vendor submission the authorized operator must first inspect and admit the exact catalog items. Follow [the component seed procedure](CATALOG-SEED.md) with the owner profile at `$BELLLABS_STATE/mc/home/.missionctl/belllabs-local.json`, a private new receipt outside Git and actual authorization. Whole-seed provisioning admits **all** those pinned items. When authority covers only a subset use `catalog_put`, `catalog_show` and `catalog_admit` on that subset, checking the exact hashes in `deployments/component-seed/pins.json`. Leave superseded items unchanged.

The following example assumes explicit grants for the named model and standard transfer only. Run from the MC checkout in a private operator shell. Add an item only if independently authorized. The operator supplies a matching reviewed manifest and a defined cost ceiling. This author has no knowledge binding or approval right.

```sh
(
  export HOME="$BELLLABS_STATE/mc/home" USERPROFILE="$BELLLABS_STATE/mc/home"
  export DEV_LEDGER_DIR="$BELLLABS_STATE/mc"
  ./dev agent vendor-author --operation workflow_compose --operation launch_submit \
    --operation launch_plan --operation launch_approval \
    --catalog-item transfer_profile:standard --catalog-item provider:deep_agents \
    --catalog-item model:gpt-6-1-terra &&
  ./dev send /absolute/reviewed.yaml --profile belllabs-local-vendor-author --no-approve
)
```

This stops before the decision. Inspect the sealed plan and spend controls with the person before any start. Keep the installation's private files inaccessible to external agents. A hosted approval ceremony requires its own operator channel.

## Recovery and evidence

- The MC allocator reserves both KS ports even before the KS host starts. On `PORT_COLLISION`, check the task pairing. Never edit an installed port map. On `ISSUER_CHANGED`, `ISSUER_KEY_MISSING` or `PRIVATE_FILE_REQUIRED`, keep the task private and inspect its custody. Status checks the actual signing pair against the pinned public document without issuing a credential. Never regenerate one side to satisfy the check.
- The exit image uses public Python and uv images. For this disposable build only, MC tries an empty Docker CLI configuration to avoid using an interactive registry helper. It checks the same local endpoint, Compose, Buildx and engine identity first. If the platform needs its configured endpoint or plugins, MC retains the original client. A changed engine ID stops the build. Never copy a registry login into the build context.
- For `COMPOSE_UP_FAILED`, `EXIT_BUILD_OR_START_FAILED` or `STACK_SERVICE_TIMEOUT`, check local Docker, available memory, image access and port ownership. `STACK_INSTALL_REFUSED` requires checking the component version and installer. Preserve the original state and retry the shared startup when safe. Do not copy raw service errors into chat.

- For `DOCKER_ADDRESS_POOLS_EXHAUSTED` retain the current project and volumes. On a **new** checkout the operator can set `BELLLABS_TASK_SUBNET` to a reviewed, unused private IPv4 /27 before the shared build's first `up`. Check Docker, host, LAN and VPN routes first. The launcher checks Docker overlap. The aggregate takes the lower /28 and MC takes the upper /28 via a [Compose override](../deployments/local/compose.cloud-subnet.yaml). Never set `DEV_MC_CLOUD_SUBNET` directly. MC verifies the rendered and actual networks and refuses changes. Without this option Docker allocates addresses normally.

Run `./belllabs-design/belllabs down` from the common parent when done. Include `--profile live` for that profile. It stops only the task's services and keeps volumes. Repeating it is safe. MC starts each POSIX lab role in a new session and uses SIGTERM to request shutdown. On Windows it uses a private per-role, per-launch stop file. Both let Uvicorn drain before the containers stop. A missing identity or timeout raises a refusal. Inspect the original role and its private log instead of killing a process by port.

Use `up ai-engineer` again with the same options and roots to resume, renew the 30-minute scoped author and recheck bindings. The lab sets `DEV_MC_RESTART_POLICY=no` so a daemon restart cannot resume it implicitly. Startup checks loopback ports, expected images, mount destinations, network and volumes against the private project. Resume requires the recorded container and image IDs. An interrupted installer records partial resources when possible. Retry the same startup to complete that inventory without replacing existing containers. If interruption prevented an ownership record, stop and ask the operator to reconcile the resources. Never edit the record to adopt them.

Preserve the original files, container identities and profiles. If other grants expire, ask the authorized operator to renew them. Never edit pinned files to extend an expiry or change a role.

- `FRESH_CLONE_REQUIRED`, `INSTALLATION_CHANGED` or a foreign resource means stop and compare the task, project and checkout identities. Keep the original resources intact.
- `BIND_REQUIRED`, `KS_*_DRIFT` or `KNOWLEDGE_BINDING_CHANGED` means check the aggregate release, independent descriptor pin, exact offers and issuer, then repeat the shared startup. Do not copy a returned digest into the expected pin.
- A timeout after submission means retry the same command. Inspect `run_show` and `run_units` for a failed attempt. A failed terminal run requires investigation. Preserve the seal and custody data.
- Keep process logs, environment files, Docker inspect output, credentials and full user outputs private. Export only the shared evidence command's allowlisted proof. Avoid direct stack lifecycle commands, `--fresh`, volume removal and project cleanup.

For focused offline regression checks in the prepared MC checkout run `uv run --no-sync pytest -q tests/checks/test_cloud.py tests/checks/test_cloud_proxy.py tests/checks/test_cloud_resources.py tests/checks/test_cloud_stop.py`. The shared `verify` command is the cross-repository integration test. Agent entry points are [Codex](../.agents/skills/mc-cloud/SKILL.md) and [Claude Code](../.claude/skills/mc-cloud/SKILL.md).
