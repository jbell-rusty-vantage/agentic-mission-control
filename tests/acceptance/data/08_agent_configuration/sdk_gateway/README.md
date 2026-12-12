# SDK release worker fixture

From the runtime checkout, bring up the disposable stack with the repository's normal installer. The operator needs the local installation profile for seeding and personal approval. A coordinator can submit with a separate scoped profile. Keep this operator packet outside the coordinator's home.

Keep this foreground command running in a separate terminal until all three exports finish. It starts four MCP processes on loopback ports 8792–8795 and the scripted Chat Completions endpoint on 8796. Wait for the readiness message before seeding. To stop a hidden service cleanly, start it with an unused path via `serve --stop-file PATH` and create that file to stop its process tree. An interactive server can be stopped with Ctrl+C.

```powershell
.\dev.ps1 sdk-fixture serve
```

From a second terminal, run these commands. Use the submitted run ID when replacing RUN. The seed, submit, approve-start and verify commands accept an installation profile name through `--profile`.

```powershell
$module = 'tests.acceptance.sdk_gateway_walk'
$data = 'tests/acceptance/data/08_agent_configuration/sdk_gateway'
$out = '.generated/sdk-research'
.venv/Scripts/python.exe -m $module seed
.venv/Scripts/python.exe -m $module submit "$data/primary.yaml" --out $out
.venv/Scripts/python.exe -m $module approve-start RUN --out $out
.venv/Scripts/python.exe -m $module verify RUN --server release-reader --out $out
```

The seed operation puts each version through the catalog API, revokes the obsolete skill and repeats every put to check the ref, hash and generation. The receipt lists the versioned items and installed dependency versions. Send a coordinator-authored manifest using the same submit command with its path and the coordinator profile name. The operator's approve-start operation checks the sealed stage before issuing a personal approval. Each run directory holds the submitted manifest, preapproval, approved lock, start decision, record evidence, reopened worker tool reply, accepted report and transcript. Credentials stay in the installation profiles.

For the changed source, submit `alternate.yaml`, approve its own seal, and verify with `--server release-corrections`. For the indexed route, submit `held-out.yaml`, approve, and verify with `--server release-corrections --search-server release-search`. The indexed worker sends the search reply's collection to the reader. After both exports, run `compare PRIMARY_RUN ALTERNATE_RUN --out PATH` to verify the accepted files by hash and print the changed source IDs and claims. Each route uses the installed LangChain/OpenAI clients and native MCP server/client with scripted loopback data and zero external spend.

For the worker's independent streaming tests and the scripted AC-3/AC-4 acceptance walks, run:

```powershell
.venv/Scripts/python.exe -m pytest -q tests/conformance/deep_agents/test_sdk_chat_gateway.py
.venv/Scripts/python.exe -m pytest -s tests/acceptance/test_08_agent_configuration.py -k 'worker_record or remote_definition_recovery'
```

AC-3 and AC-4 use a separate MCP fixture on port 8791. AC-4 changes the served definitions, reopens the refusal, obtains an owner approval for the new definitions, rechecks and approves a new run, and verifies the recovered session's placement hash. These walks use the deterministic worker model and their own output folders under the installation's generated runs folder.

## Fresh coordinator handoff

Capture the coordinator's actual successful submit tool result in a local JSON file. The owner can inspect and approve its exact sealed plan and export the accepted artifact using the run ID in that result.

```powershell
.\dev.ps1 sdk-fixture approve-start RUN --submission coordinator-submit.json --out EVIDENCE --profile OWNER
.\dev.ps1 sdk-fixture verify RUN --out EVIDENCE --profile OWNER
```

The driver validates the run, plan and configuration against the approval API and reads the sealed lock from the disposable installation using the owner's proof connection. The gateway uses the named output in the worker's native submission schema and the mounted skill descriptions from Deep Agents. The verifier follows the accepted output address and the recorded MCP calls, so the stage and artifact can have coordinator-chosen names.

## Catalog access fixtures

At the MCB-136 access cut, use three distinct profiles on one disposable installation. The public and private schemas have the same JSON Schema title, `SDK release comparison`. Only the public schema family belongs in the coordinator's item grants. The proposed skill remains unadmitted.

```powershell
.\dev.ps1 publisher peer --catalog-item schema:private-report-shape
.\dev.ps1 agent proposer --operation catalog_put --catalog-item skill:proposed-release-reader
.\dev.ps1 sdk-fixture seed-access --profile OWNER --private-profile PEER --proposal-profile PROPOSER
```

Use the profile names the installer reports. The seed checks the admitted flags, distinct schema publishers, actor kinds and repeated puts. The coordinator receives its own restricted credential.
