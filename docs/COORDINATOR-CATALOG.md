# Provision a scoped Mission Control catalog caller

Use the runtime checkout containing schema 1.1.3. Run the following commands from that checkout with its pinned environment. The installer and operator fixture stay outside the coordinator home.

## Prepare the disposable installation

Use a fresh independent clone for schema 1.1.3. Run `./dev setup`, `./dev docs --snapshot` and `./dev disposable up`. The installer creates a separate Compose project and reports the database schema and service ports. It accepts an empty database and can be repeated on 1.1.3. Preserve previous 1.1.1 or 1.1.2 installations in their own clones and volumes. `./dev disposable status` identifies this clone's project.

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

Give the caller the brief and the published skill. The owner handles normal launch authorization and record reopening separately. Scoped submit replies omit owner-history comparisons. The owner can inspect the complete sealed plan. The grant above covers discovery, validation, checking and submission.

## Reproduce the transport and authorization proof

Set `DEV_POSTGRES_URL` to a disposable PostgreSQL 16 cluster's superuser connection. Run `uv run --no-sync python tools/dev/catalog_mcp_proof.py`. The proof creates and drops its own random database, starts two loopback HTTP endpoints, and prints the scoped MCP listing, component pins, fit, checked lock and pending submission. The database contract controls both listing and direct lookup. It verifies that a private same-title item cannot change visible counts, ranking, stamp or fit. The suite tests direct API approval and retriever submission refusals. Its submit uses the existing F0 workflow and ends at normal approval. The separate mission acceptance requires a fresh Codex caller and the two accepted research reports.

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
