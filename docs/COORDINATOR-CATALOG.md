# Provision a scoped Mission Control catalog caller

Use the schema 1.1.5 runtime checkout and its pinned environment. Keep the installer, publisher credentials and receipts outside both coordinator homes.

The common agent skills and MCP servers (Tavily, Firecrawl, agent-browser, Knowledge Services) are the versioned component seed. For how a capability choice is stored and materializes, the seed and how to apply it again, and what happens when a newer version appears, see [CATALOG-SEED](CATALOG-SEED.md).

## Seed the live research catalog

Verify the installation, API origin, tenant UUID, and schema 1.1.5 before publishing. Store the vendors' keys as the tenant's secrets (`missionctl access secret put --name tavily_api_key --hosts mcp.tavily.com`, the value on standard input; likewise `firecrawl_api_key`). The API resolves an MCP server's header from the store at each probe, and the work process once in each session activity (spec 10, 7.5). Use the installer's scoped publisher profile granting the 14 families in [the live catalog](../deployments/live-research/items). The publisher reads its API origin from that profile.

From a trusted operator process with the same tenant and vendor environment, capture a fresh authenticated tool inventory. This lists schemas without invoking either research tool. Set `$publisherProfile` to the publisher profile file and `$evidence` to an existing operator receipt directory.

```powershell
$inventory = Join-Path $evidence 'vendor-inventory.json'
# tools/dev/probe_live_catalog.py read keys from the environment and is retired (MCB-28): catalog_put probes the server through the store.
if ($LASTEXITCODE) { throw 'Vendor inventory verification failed' }
foreach ($pass in 'first', 'repeat') {
    uv run --no-sync python tools/dev/seed_live_catalog.py --profile $publisherProfile --vendor-inventory $inventory | Set-Content -Encoding utf8 (Join-Path $evidence "seed-$pass.json")
    if ($LASTEXITCODE) { throw "Seed $pass failed; inspect its receipt" }
}
```

Each invocation uses authenticated `catalog_put` and starts a new process for `catalog_show`. On a new target, expect 14 created, then 14 reused with identical refs and hashes. Both readbacks must report 14 active, runnable, admitted items. The two MCP pins must match the fresh inventory and the selected tools must be `tavily_search` and `firecrawl_scrape`. A conflicting immutable version or changed vendor definitions produces a nonzero exit. Review the reported ref and hash before publishing a new version. The installation supplies the pinned Deep Agents provider at startup.

## Prepare the disposable installation

Use a fresh independent clone for schema 1.1.5. Run `./dev setup`, `./dev docs --snapshot` and `./dev disposable up`. The installer creates a separate Compose project and reports the database schema and service ports. It accepts an empty database and can be repeated at the installed version. Preserve historical evidence installations in their own clones and volumes. `./dev disposable status` identifies this clone's project.

Use the disposable runner's isolated profile home for subsequent operator commands. Under Windows this is `deployments/local/.generated/profile` in the new clone. Set `USERPROFILE` and `HOME` in the operator command environment to that absolute directory. The verified, installed coordinator or publisher profile path is printed by the mint command. Its file contains a bearer and belongs outside all caller workspaces.

## Provision the fixture and callers

Start the local source servers and scripted model gateway from the integrated MCB-25 fixture in another terminal. Keep them running for seed, approval and worker execution.

```powershell
.\dev.ps1 sdk-fixture serve
```

From the checkout owning the disposable stack, supply the installer-created owner profile file and a new directory for the operator evidence. The provisioner reads the API origin from that checkout's generated local environment and verifies that the profile uses the same origin.

```powershell
uv run --no-sync python tools/dev/provision_catalog_fixture.py --owner-profile $ownerProfile --out $provisionEvidence
$callerProfiles = Get-Content (Join-Path $provisionEvidence 'scoped-profiles.json') -Raw | ConvertFrom-Json
$agentProfile = $callerProfiles.primary.profile_file
```

The provisioner mints three coordinator profiles, a retrieval-only profile, a publisher for the private same-title schema and an agent for the unadmitted proposal. It puts the admitted SDK research and gateway items, revokes the obsolete skill, publishes the public and private siblings and submits the proposal through their respective principals. It repeats all 27 puts, verifies identical refs and hashes, and checks the owner generation stayed fixed. Each coordinator verifies its allowed sources, same-title visibility, model inventory and stage fit under its authenticated scope. The retrieval-only caller verifies its operation listing and eligible source inventory.

Use `scoped-profiles.json` to locate each profile, `seed.json` to compare the two seed passes, and `scope-proof.json` to inspect fit, exact source visibility and stamps. Keep the operator receipts outside the caller workspace. They contain profile paths, refs and results. The profile files themselves contain credentials.

The default fixture root is `tests/acceptance/data/08_agent_configuration` in the current checkout. Use `--fixture-root` for an integrated fixture located elsewhere. The fixture YAML supplies the service URLs. When running the local fixture services at different addresses on a fresh installation, pass their full loopback endpoints using `--reader-url`, `--corrections-url`, `--metrics-url`, `--search-url` (each ending in `/mcp`) and `--gateway-url` (ending in `/v1`). Publish endpoint overrides before any other seed places those immutable versions. Configure the worker and approval checks for the same service addresses. Use `--name-prefix` to give another caller group its own principal names.

Scoped credentials issued this way last 30 minutes. Using a new name creates an independent identity. Repeating a name with different grants is refused. The publisher may put, list and show only the granted families. Agent puts create proposals. The issuer binds each delegated agent to the person it acts for and resolves catalog rights using the actual agent principal.

## Install the authoring skill and connect

Run `./dev docs` to generate the registry snapshot and skill references, then run the following in the checkout. Supply a new, dedicated Codex home as the final argument.

```powershell
uv run --no-sync python tools/dev/coordinator_skill.py --require-discovery --check --install $callerHome
```

From the isolated caller environment, set `CODEX_HOME` to that home. Supply the short-lived bearer in `MC_COORDINATOR_BEARER` through the harness secret environment and set `MC_API_URL` to the disposable API origin. Register the MCP connection.

```powershell
codex mcp add mission-control --url "$env:MC_API_URL/mcp" --bearer-token-env-var MC_COORDINATOR_BEARER
```

Give the caller the brief and the published skill. The owner handles normal launch authorization and record reopening separately. Scoped `launch_submit` replies omit owner-history comparisons. The owner can inspect the complete sealed plan. The grant above covers discovery, validation, checking and submission.

## Reproduce the transport and authorization proof

Set `DEV_POSTGRES_URL` to a disposable PostgreSQL 16 cluster's superuser connection. Run `uv run --no-sync python tools/dev/catalog_mcp_proof.py`. The proof binds the catalog, workflow, launch and system handlers using the same registry specs as the API. It creates and drops its own random database, starts two loopback HTTP endpoints, and prints the scoped MCP listing, component pins, fit, checked lock and pending submission. The database contract controls both listing and direct lookup. It verifies that a private same-title item cannot change visible counts, ranking, stamp or fit. The suite tests direct API approval and retriever submission refusals. Its submit uses the existing F0 workflow and ends at normal approval. The separate mission acceptance requires a fresh Codex caller and the two accepted research reports.

## Run one fresh Codex coordinator

The following PowerShell commands use Docker Desktop with Linux containers and the configured Codex account. The caller image installs the official pinned Codex CLI and Debian CA certificates for HTTPS. Run the build once. Each invocation consumes the configured account's normal model allowance and has a 20-minute default timeout. There is no automatic retry.

Supply the short-lived agent profile from provisioning, a plain-text brief and a new operator evidence directory. Capture your normal Codex account authentication path before changing the operator profile home. The file paths below are examples.

```powershell
$accountAuth = Join-Path $env:USERPROFILE '.codex/auth.json'
docker build -t mc-codex-fixture:0.172.0 tools/dev/catalog_caller_image
uv run --no-sync python tools/dev/fresh_catalog_caller.py run --codex-auth $accountAuth --profile $agentProfile --brief-file $briefFile --out $evidenceDir
```

The harness installs the published skill into a temporary home using the registry-checked installer. The container receives the installed skill and the account authentication file through read-only mounts. Its workspace is empty and read-only. The operator injects the scoped Mission Control bearer by environment variable. The model receives the brief, the installed authoring instructions and compiler manifest schema. Keep seed answers, target refs, prewritten workflows, worker scripts, private sibling data and prior caller traces outside the brief.

The host records the actual client MCP requests and upstream replies in `coordinator-mcp.jsonl`. `events.jsonl` records the Codex event stream, `client.log` records stderr, and `spawn.json` identifies the brief, model and skill hashes. Keep these operator-side artifacts with the workflow receipt. A successful run writes `submission.json` after observing the scoped tool listing, orientation, nonempty search, description, fitting provider, passed check and pending submission of the same workflow, manifest and lock. A failed call retains its trace. Verify a saved trace without launching Codex or contacting a service.

```powershell
uv run --no-sync python tools/dev/fresh_catalog_caller.py verify (Join-Path $evidenceDir 'coordinator-mcp.jsonl')
```

For the alternate run, provision another scoped principal and use a new brief or different eligible source families, plus a new evidence directory. Each pending submission still requires the normal owner approval and worker execution. Use the separately provisioned sibling publisher for same-title privacy checks and keep its credential outside both caller containers.

## Compare two independent callers

Use the same brief file, published skill revision and scoped principal for both fresh homes. The catalog stamp includes principal identity. Keep the catalog stable until both callers finish. The CLI caller uses the installed missionctl from the local virtual environment through a restricted command terminal. It can run `catalog orient`, `catalog find`, `catalog describe`, `workflow fit` and `workflow compose`, and passes each manifest on stdin. Its temporary profile home contains the agent credential. The terminal supplies the subprocess with an allowlisted environment and records argv, stdin, stdout, stderr and exit status. The MCP caller submits one checked contract for person approval.

```powershell
uv run --no-sync python tools/dev/fresh_catalog_caller.py run --two-stage --surface cli --profile $agentProfile --brief-file $briefFile --out $cliEvidence
uv run --no-sync python tools/dev/fresh_catalog_caller.py run --two-stage --surface mcp --profile $agentProfile --brief-file $briefFile --out $mcpEvidence
uv run --no-sync python tools/dev/fresh_catalog_caller.py compare "$mcpEvidence/coordinator-mcp.jsonl" "$cliEvidence/missionctl.jsonl"
```

The comparison checks same-stamp ordered candidate pages, immutable hashes, bounded descriptions across worker and workflow components, both stage fits and each passing check. It prints both manifests and the MCP submission for review. Use distinct output directories and keep all receipts outside the caller homes.

To revalidate those independently authored manifests after a catalog correction, run the operator replay against the new stamp. It repeats discovery through each original surface, verifies both stage fits and locks, and checks the known private sibling with the same title on both surfaces. The replay uses the saved manifests and makes zero model calls or submissions.

```powershell
uv run --no-sync python tools/dev/fresh_catalog_caller_replay.py --profile $agentProfile --mcp "$mcpEvidence/coordinator-mcp.jsonl" --cli "$cliEvidence/missionctl.jsonl" --out $replayEvidence --private-ref $privateRef --shared-title $sharedTitle
```

## Approve, run and reopen the live mission

For a paid run, keep the agreed maximum and stage configuration hashes beside the pending submission. Reopen both configurations from custody and verify the worker model, skills, allowed tools, output contracts and source transfer. From the runtime checkout, use the owner profile for the installation that received the submission. Inspect the sealed plan with `missionctl launch plan --run-id RUN --profile PROFILE --json`. Once the person has decided to approve that plan, this example posts their decision through the owner client to `/v1/acts/launch_approve`. Set the three environment variables from the owner profile name and the coordinator's submission receipt.

```powershell
@'
import os
from tools.dev.runs import open_client

client = open_client(os.environ["MC_OWNER_PROFILE"])
try:
    approval = client.call("launch_approval", {"approval_id": os.environ["MC_APPROVAL_ID"]})
    plan = client.call("launch_plan", {"run_id": os.environ["MC_RUN_ID"]})
    fields = ("run_id", "configuration_hash", "plan_hash", "renderer_version")
    if client.profile.kind != "owner" or approval["state"] != "pending" or any(approval[k] != plan[k] for k in fields):
        raise SystemExit("Check the owner, pending approval and sealed plan")
    decision = {k: approval[k] for k in ("approval_id", *fields[1:])}
    print(client.call("launch_approve", {**decision, "answer": "yes"})["state"])
finally:
    client.http.close()
'@ | uv run --no-sync python -
```

Start the work process with the retained installation's environment and the budget guard below. The seal document contains the submitted `run_id` and a `stages` object keyed by the two stage addresses. Each entry names its sealed `configuration_hash` and its single allowed `tool` (`tavily_search` or `firecrawl_scrape`). Check the available vendor balances first. Keep the budget file private and reuse it on every restart or retry of this fixture.

```powershell
uv run --no-sync python tools/dev/live_research_worker.py prepare --seal $seal --budget $budget
uv run --no-sync python tools/dev/live_research_worker.py work --budget $budget
```

The guard is local to the work process. Drain ordinary work pollers from this installation's release queue and verify that every active work poller uses this budget before starting the mission. Keep the guard in place while the run can resume.

Use `missionctl launch start --run-id RUN --profile PROFILE --json` after the person approval. Run `.\dev.ps1 watch RUN --profile PROFILE` and `.\dev.ps1 evidence RUN --profile PROFILE --out EVIDENCE` to reopen output bytes and export the journal transcript. Match each final citation to the named source transfer and a successful page read. Reconcile the budget file's model usage with recorded tokens, and report Tavily and Firecrawl credits separately. The guard reserves the maximum before each request and retains the reservation if the outcome is unknown.
