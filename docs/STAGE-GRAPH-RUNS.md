# Launch a stage graph through Mission Control

For a four-repository cloud session follow [the MC cloud runbook](CLOUD.md) for setup, the fixed quota walk and delegated submission. Keep the task's private profile separate from any workstation profile.

Submit the workflow to the Mission Control API. The API seals the checked manifest, inputs, catalog lock and effective stage configurations. A person approves the displayed launch. Starting that run hands its graph to the Temporal scheduler. The work process opens Deep Agents sessions for agent stages and runs registered compute activities for operators and effects. Callers can disconnect after start and reopen the same run by ID.

## Follow a live graph

Open [the mission record guide](MISSION-RECORD.md) to trace an input back to its producer, check a Knowledge Services registration or rebuild a transcript after a worker restart. The guide also explains when cancelled map members stop blocking readers and when the run itself can end.

## Run the receipt example

Use a local installation with the API, ingress, scheduler and work processes, PostgreSQL, Temporal and object custody. The operator needs the installation's catalog publisher and person profiles. The worker needs an installation-owned binding for the approved effect target. The receipt driver provisions the fixture's model and effect catalog items, mints a scoped author and hosts the two loopback suppliers. It reads the original manifest from the specification atlas. Its scripted supplier runs behind the installed Deep Agents adapter.

In a development checkout use `.\dev.ps1 setup` to install the locked development environment. Use `.\dev.ps1 up` for that checkout's local stack and `.\dev.ps1 status` to inspect the selected ports and owning tree. An existing disposable installation has its own profile, database and process settings. Run the fixture from the checkout that owns it.

For a dedicated fixture installation, put this object in the JSON file pointed to by the work process's `MC_EFFECT_TARGETS_FILE`. When other targets use the file, add this one key to its existing object. Restart the work process with the full installation configuration. Keep the file path and other bindings available across restarts.

```json
{"fixture-publish": "http://127.0.0.1:18942/publish"}
```

From the checkout root in PowerShell, run the two arms. Ports 18941 and 18942 must be available. The author and person profiles must address the same local installation.

```powershell
$env:DEV_SPECS_DIR = 'D:/dev/BellLabs/.worktrees/MCB-23-record/interviews/specs'
$env:PYTHONPATH = (Get-Location).Path
$proof = Join-Path $env:TEMP 'mc-receipt-runs'
& ./.venv/Scripts/python.exe tools/fixtures/graph/graph_effect_receipt.py --out $proof --arm confirmed
& ./.venv/Scripts/python.exe tools/fixtures/graph/graph_effect_receipt.py --out $proof --arm inconclusive
```

Each run directory contains the checked manifest and lock, the launch plan, the receiver observation and the target's SQLite record. In the confirmed arm, one POST commits, its reply is lost, a GET recovers the observation under the original key and the receiver calls `open_reference`. In the inconclusive arm, the effect waits for reconciliation and the receiver stays at attempt zero. To independently reopen a retained run, pass `--out $proof --verify <timestamp/arm directory>` to the same driver.

## Compose a manifest

| Concern | What to author | What to inspect |
| --- | --- | --- |
| Activation | Use `after`, `join`, route and failure dispositions for control dependencies. Use an explicit input binding for each value a receiver consumes. | Predecessor dispositions, enabling position and attempt count. An audit can gate a reader without contributing any context. |
| Transfer | Bind a named input with `from`, `from_any` or `collect`. Declare selection, requiredness and placement where the contract needs them. | Source revision and hash, receiver address/attempt, sealed binding, materialization and actual open. |
| Agent submission | Declare each output's form and bounds, with its schema or admitted contract profile. The session uses `submit_output` for the declared name. A file submission identifies a file in that session's workspace. A collection schema describes a row. | Submission outcome, validation or repair, accepted head and typed facts. A workspace write alone does not release a dependency. |
| Reduction | Use `kind: operator`, a versioned `operator` reference, named typed inputs, params and declared outputs. | The output revision's ordered input digests and actual value. Compute should record zero model sessions. |
| Iteration | Bind body outputs through `carry` and `exports`. Put the stopping expression in `until` and specify the session policy and cap. | Concrete iteration addresses, prior revision, feedback, selected iteration and export. |
| Signed review | Put the selected output in the checkpoint's `packet`. For a required root export, list the checkpoint in the export's `after`. | Exact revision and packet hash in the signed decision and terminal result. A skipped checkpoint leaves a guarded export unaccepted. |
| Receipt | Admit an effect with `transport: http_idempotent`, installation target, `result: receipt` and `status_probe: true`. Declare its receipt output and bind it in the reader with `placement: reference`. | Target count, key, input hash, operation ID, destination and receiver's reference open. |

The target receives an `Idempotency-Key` header and a JSON body containing `key`, `input_hash`, `target`, `run_id`, `address` and `inputs`. Its status probe is a GET to the same endpoint with a `key` query parameter and the same header. Both successful responses return `state: confirmed`, the matching key and input hash, and, for a receipt-producing target, nonempty `operation_id` and `destination` strings. Persist the target result before acknowledging the POST so recovery can retrieve the original observation.

For how long sessions are compacted and a plan to compare strategies, see [CONTEXT-COMPACTION](CONTEXT-COMPACTION.md). For large parallel runs and distributed reasoning, see [DISTRIBUTED-AGENTIC-REASONING](DISTRIBUTED-AGENTIC-REASONING.md). For watching and steering stage sessions from a client, see [CLIENT-SURFACES](CLIENT-SURFACES.md).

## Give a stage a file, inline context or both

Declare the file once and choose where each receiving agent gets it. This fragment uses a model
with native image inputs. A downstream binding can also use `from: producer.output` to select
an accepted file revision. A stage without a binding receives neither copy through this route.

```yaml
workflow:
  transfer: {profile: "transfer_profile:standard@1"}
  inputs:
    - {name: chart, form: file, media_type: image/png, max_bytes: 32768}
  stages:
    - key: review
      kind: agent
      instruction: Describe the chart and cite its file path.
      inputs:
        - {name: figure, from: inputs.chart, placement: both}
```

Supply `{"inputs":{"chart":{"base64":"..."}}}` in the launch request with standard padded base64
for the actual bytes. The author supplies the media type in the manifest. The service checks
`max_bytes` after decoding and seals the byte hash. It never opens a caller's local path or
fetches a URL. A typed `text/*` file also accepts a UTF-8 string. Existing untyped inputs
keep their string and JSON behavior.

| Placement | Opening message | Installed file |
| --- | --- | --- |
| `file` | Names the path | `/inputs/figure/chart` |
| `inline` | Includes text or a media block | None |
| `both` | Includes content and names the path | `/inputs/figure/chart` |
| `reference` | Grants an `open_reference` handle | None |

Use `needs: {opened: true}` with `both` when submission must follow a recorded file read.
The opening message alone cannot satisfy that requirement. Delivery receipts identify the
stage, plan, source hash, media type, placement and file path. Transcript text shows each
media block's digest and size. The model message and graph checkpoint retain the actual block.

The transfer profile's inline limit and the stage's `context.budget.inputs_inline` apply
to `inline` and `both`. Each opening also allows at most 5 MiB of binary media in total.
The catalog item and SDK route determine which blocks the adapter can send.

- UTF-8 text, JSON and XML use text blocks. PNG, JPEG, WebP, GIF and PDF require
  `features.image_inputs: native` on hosted models.
- [OpenAI Responses file inputs](https://developers.openai.com/api/docs/guides/file-inputs)
  also support DOCX, XLSX, PPTX, DOC, XLS, PPT, ODT, RTF, Pages and Keynote in this adapter.
  For DOCX use `application/vnd.openxmlformats-officedocument.wordprocessingml.document`.
  The service passes the original bytes to the provider. Its document extraction can omit
  embedded images. Bind those images separately when they matter.
- [Anthropic PDF inputs](https://platform.claude.com/docs/en/build-with-claude/pdf-support)
  and images use native content blocks. OpenAI Chat Completions and compatible gateways
  can send WAV or MP3 when the model declares `features.audio_inputs: native`.

Unsupported inline media fails the placement check. Invalid signatures or a runtime media
limit breach stop delivery before the first model call. Choose `file` for an opaque attachment
that the agent should process with sandbox tools.

## Build tools and prepare a research workspace

Put the runtime in the stage's `environment.sandbox`. The recipe pins the base image by digest
and runs an ordered list of shell commands. Use one multiline command when steps share shell
state. The Docker builder runs as root and can reach package sources. A locked stage has no
network after startup. Keep credentials out of the recipe, pin packages and verify downloaded
content. The cache key covers the tenant and recipe, including the setup text. A URL alone
does not pin its contents. Use a new recipe for changes.

```yaml
environment:
  sandbox:
    provider: docker
    network: locked
    recipe:
      image: python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
      setup:
        - |
          set -eu
          printf '%s\n' '#!/bin/sh' 'exec python3 -m json.tool "$@"' > /usr/local/bin/check-json
          chmod 755 /usr/local/bin/check-json
        - printf '{}' | check-json
    required_tools: [python3, check-json]
    workspace_layout:
      instructions: Validate receipts using check-json. Include the source hash in each summary.
      directories: [tables]
      save_firecrawl: true
      capture: true
```

The image must provide sh, python3, tar, timeout, mkdir and chown before setup. Install extra
runtimes in setup or choose a compatible base image containing them. A failed setup step
aborts preparation. The first turn checks the named executables on PATH as the stage user
(10001), including on a cache hit. Put version checks and import tests in setup.
See [a recipe that creates source-check](../tools/fixtures/graph/research-cell.yaml).

The optional Docker layout works alongside `schema_workspace`. With a layout, the opening
message points at `/workspace/START_HERE.md`. The guide includes your instructions. It directs
the parent to verify each reader's file, size and SHA-256. Named children share the stage
sandbox and use `readers/<name>/` by convention. Use separate stages for filesystem isolation.
Place intermediate work under `summaries/` and final files under `outputs/`. Always submit
the declared output. Downstream stages receive accepted bindings, never an implicit copy of
the previous stage's disk.

With `save_firecrawl: true`, successful calls through the granted Firecrawl MCP server save
the returned text under `firecrawl/.artifacts/` and one JSON receipt under `ledger/`.
The receipt carries the requested URL without query or fragment when available, the call ID,
path, size and SHA-256. Raw responses can still contain sensitive data. The setting does
not grant a server or intercept independent shell downloads. Saving is off by default.

With a layout, capture defaults on. Authorized record readers can inspect `artifact` entries
and `workspace-manifest.json` after teardown. The index covers the guide and regular files
in the listed directories, excluding hidden paths except for the managed Firecrawl folder.
It omits inputs, installed programs, skills and process state. Capture publishes up to 256
files, 8 MiB each and 32 MiB total. Check for redaction, omissions, a partial index or an
unavailable workspace. Interrupted attempts get a best-effort inspection. A worker loss can
leave no index. Use `capture: false` to skip this evidence copy. Other output and continuation
rules still apply.

```powershell
.\dev.ps1 record $runId --kind artifact --profile $reader
.\dev.ps1 evidence $runId --workspace --out $newFolder --profile $reader
.\dev.ps1 evidence --check $newFolder
```

Use a fresh private export folder. The receipt maps original paths and entry addresses to
local files named by address digest. Missing permission or a digest mismatch stops the
workspace export. Omit `--workspace` for a transcript, review and submitted outputs alone.
For lifecycle notifications see [run subscriptions](run-subscription.md).

## Compose without launching

`workflow_compose` is the authoring command. An agent or a person sends a manifest, as multipart part
`manifest` to `POST /v1/acts/workflow_compose`, and gets one reply:
- `validate`: `workflow_validate`'s offline findings, with `locations`;
- `check`: when those pass, the compile against the catalog: every refusal and open item with its
  manifest `line` and `column`, and the lock on a pass (`check.lock`); `null` when `validate` refused;
- `launched: false`, always;
- `next`, saying what to fix or how to launch.

Nothing is sealed or started. To launch, `launch_submit`, a person's `launch_approve` of the plan, then `launch_start`.
Human-in-the-loop mechanisms: [HUMAN-IN-THE-LOOP](HUMAN-IN-THE-LOOP.md). Worked manifests to copy:
`catalog_find families=["workflow"]` and `catalog_describe` (the seed in `deployments/workflow-seed/`).

## Call the API from another application

Use bearer credentials scoped to the installation. Give each logical act an `MC-Request-Id` and reuse it when recovering that request after a lost reply. Check the response envelope for a reply or refusals. The `workflow_compose` act also returns its compile outcome in the reply.

1. As the author, POST `/v1/acts/workflow_compose` as multipart form data. Send the YAML bytes in the `manifest` part and `{}` as JSON in the `request` part. Require `outcome == "passed"` and retain the workflow ID and lock hash from `check` (`check.workflow_id`, `check.lock.hash`).
2. POST `/v1/acts/launch_submit` with the identical manifest bytes and a JSON `request` containing `workflow_id`, `lock_hash` and `inputs`. Retain `run_id`, `approval_id`, `configuration_hash` and `plan_hash`.
3. With the person profile, POST `/v1/reads/launch_plan` with `run_id`, then `/v1/reads/launch_approval` with `approval_id`. Display the plan to the approver. Compare configuration hash, plan hash and renderer version across those replies and the seal. On a pending, approved plan, submit the person's `launch_approve` act with those values, the approval ID and `answer: yes`. Installations using the passkey page complete the displayed ceremony for the act.
4. POST `/v1/acts/launch_start` with `run_id`. The installed scheduler and work process now own execution. Poll `/v1/reads/run_show` and page `/v1/reads/run_units` (the cursor is `page.next`). A hold needs its named action or reconciliation. Starting another run gives it a different identity.
5. Read `run_output` for the producing address, attempt, output and revision. Use `run_output_body` under the reader's grant, advancing `offset` to each returned `next_offset`. Verify the revision ID and hash of the concatenated bytes. Use `run_entries` and `run_entry` for the receiver's observed use. For publication, obtain the destination's own receipt.

The author, person and reader calls used by the receipt fixture are in [graph_effect_receipt.py](../tools/fixtures/graph/graph_effect_receipt.py). The console path for a manifest on an already provisioned installation is `.\dev.ps1 send <manifest> --inputs-file <inputs.json>`, followed by `.\dev.ps1 watch <run-id>` and `.\dev.ps1 evidence <run-id>`. Caller profile selection and installation details are in the [feature guide](../features/README.md).

## Run hosted models inside Deep Agents

Admit the model item, grant its family to the author and bind its exact reference in the stage's `environment.model`. Use the same admitted `provider:deep_agents@0.7.43` with distinct model items to cross vendors. For an OpenAI model using native function tools through the Responses API, set `kind: vendor`, `vendor: openai` and `api: responses` in the model item. Existing items use their original Chat Completions route. For Anthropic use `kind: vendor`, `vendor: anthropic` and the provider's model ID. Supply the corresponding governed credentials to the **work process**. The journal records the catalog model at request time and the SDK's response model when available. The workflow manifest can select a bounded harness with `model_call_limit`.

## Publish the selected report after signed review

In a workflow such as RS-1, the loop exports `reports.report` and the reducer exports `merge.claims`. Include both in the checkpoint packet. Declare the root export and its destinations in the workflow itself.

```yaml
exports:
  - name: report
    from: reports.report
    form: file
    media_type: text/markdown
    required: true
    after: [review]
    publish:
      - {to: application, as: sdk-evidence-report, when: reports.report.changed}
      - {to: knowledge, claims: merge.claims, when: reports.report.changed}
```

Set `MC_EXPORT_BINDINGS_FILE` on the API and work processes to the same installation-controlled JSON route descriptor. Replace the example tenant, endpoint and file paths with installation values. The API seals the effect and route pins in the launch plan. Grant the effect families to the sponsoring person and admit the exact effect catalog items. A caller supplying workflow YAML cannot set a destination URL or grant itself an effect.

```json
{
  "tenant": "1a3f4389-2f58-45a5-bf51-826cf419ea59",
  "application": "ai-engineer",
  "targets": {
    "application/sdk-evidence-report": {
      "effect": "effect:rs1-product@1",
      "url": "http://127.0.0.1:19693/publish",
      "bearer_file": "rs1-product.bearer"
    },
    "knowledge": {
      "effect": "effect:rs1-claims@1",
      "binding_file": "admission-binding.json"
    }
  }
}
```

Configure the work process's `MC_KNOWLEDGE_BINDING_FILE` for restricted candidate registration. The separate admission binding identifies the K1 host, content type, installation, scoped subject, signing key file, schema pin and native `evidence-report-admission/v1` contract. The content-type mirror must match the actual KS card. The RS-1 fixture uses version 2 with facet `topic=sdk`, assertions E1–E3 and their respective span references S1–S3. Candidate registration and terminal admission each have a separate key and receipt.

For a subsequent launch, compose the manifest against the original workflow ID (`workflow_compose` with `{"workflow_id": ...}`). Declare the optional workflow input `{name: last_report, form: file, from: previous.report, required: false}` and bind the planner's file input to `inputs.last_report`. Omit `last_report` from the submitted inputs. The API resolves the prior accepted revision for the authorized owner and seals its bytes and producing run. On 1.6.52 the launch also freezes the predecessor used for comparison, including its absence on the first launch.

Follow the compose, submit, approval and start steps above. After the judgment loop, the assigned person reads the exact review packet using `run_round`, opens the report revision and signs `control_review_resolve` with the packet hash, round and revision IDs. The closing transaction freezes the guarded report and its eligible destinations. The work process claims each delivery, rechecks the sponsor and route, and uses the same key after an ambiguous acknowledgement. Poll `run_show.publications` for each destination's state, revision, hash and operation key. An unchanged selection carries no delivery key.

The application endpoint accepts an authenticated POST with an `Idempotency-Key`, revision, body hash, size, base64 bytes and signed origin. Its confirmation echoes the key, canonical request hash, revision and body hash, with the destination's own operation ID. A GET with the same key recovers that receipt. An authoritative 404 with `{"state":"absent","key":"<key>"}` permits dispatch under the original key. The KS worker performs authenticated receipt lookup and `knowledge.apply`. Verify the resulting report capture and claims artifact through the KS read interface.

## Fork at a signed review and choose the line that publishes

A signed review of a checkpoint that guards an export is an exact fork source (15 §9.2 step 4; 13 §9's C/U branch gate). Contract 1.6.53 keeps it as a `review_point`: the signed act, round, packet hash, reviewed revisions, the heads and settled units at its position. To fork before the run closes, hold the checkpoint while its round is displayed:

1. The person pauses the checkpoint, not the root: `control_command` (a signed page act) with `{kind: pause, target: {run_id, address: review, attempt: 0, generation: 1}, payload: {}}`. Keep the returned `pause_ref`.
2. The person signs `control_review_resolve` as usual. Under the pause the receipt says `held: true`: the signature and its review point are recorded, the checkpoint returns to `ready` (`wait_reason: paused`, `wait_detail: held_review`) with its next round prepared, and the run neither closes nor publishes.
3. `control_fork_prepare` with `source: {run_id, address: review, attempt: 0, generation: <round>, entry: "review/review:<round>", position: <receipt position>}` and the variants. The plan's `restore_level` is `reviewed snapshot` and its frontier is only what follows the checkpoint. Submit and approve each destination as a pending run of the same workflow (`workflow_compose` with `{"workflow_id": ...}`, the budget equal to its allocation), then sign `control_fork_start` with `{plan_ref, plan_hash, destinations: [{name, run_id, configuration_hash, diff_hash}]}`. A destination inherits the parent's heads and signed review at the cutoff with no revision of its own; `run_output` on it reports `inherited: {run_id, position}`. An unchosen destination closes without publishing.
4. The parent continues after `control_command` `{kind: resume, ..., payload: {pause_ref}}`: the checkpoint opens its next round, where the person accepts again, stops or edits (`control_review_edit`, then `control_review_resolve` `edit_it_yourself`). An edit is checked against the producer's sealed contract (form, size, checks, the parent's stated facets and assertions; for a loop's projected export, the winning iteration's producer through the loop's sealed selection); only a checkpoint that declares `rejudge_edit: true` sends it back to a judge, and an output that declares facts cannot be edited without one. A forked parent publishes nothing.
5. The person signs `control_fork_choose` with `{group: <plan_ref>, destination, expected_generation}`. A destination that has already ended freezes its exports at its own terminal position in the same transaction; one still running freezes them as it closes. The export worker then delivers them; `run_show.publications` of the chosen run shows each target. A stale generation is refused `TARGET_CHANGED` (reason `stale_generation`). A fork from a review whose line has already frozen a publication is refused with `source_published`.
