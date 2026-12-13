---
type: Feature Map
title: "The spine: one workflow checked, launched, run and read back"
description: "A manifest is validated and fitted, checked into a lock, submitted into a sealed plan, approved by a person, started on Temporal, run stage by stage on Deep Agents, followed, and read back with its evidence."
tags: [mission-control, feature-map, spine]
questions:
  - Which operation, module, tables and acceptance file serve each step of a workflow run?
  - Which operation, module and tables serve submit, approve and start?
  - Where does the code of workflow_compose, launch_submit, launch_approve, launch_start, run_show, run_entries and run_entry live?
  - Which contract tables does a run write?
  - Where is the knowledge seam with Knowledge Services?
---
# The spine: one workflow checked, launched, run and read back

Written by `./dev docs` from `features/spine.toml`, the Operation registry,
`.sdlc/modules.json` and the contract package's SQL; never edited by hand. `./dev check` fails
while it is stale or names an operation, a command or a path that no longer exists.
[How the maps are made and read](README.md).

A manifest is validated and fitted, checked into a lock, submitted into a sealed plan, approved by a person, started on Temporal, run stage by stage on Deep Agents, followed, and read back with its evidence.

| # | Part | Operations | Modules (home) | Tables written | Acceptance | Drive it |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | [Start the stack and see it ready](#stack) | `system_status` | Operation dispatcher `src/mission_control/application/edge/operation_dispatcher.py`, Install `src/mission_control/bootstrap/install.py`, API process `src/mission_control/bootstrap/api_process.py`, Scheduler process `src/mission_control/bootstrap/scheduler_process.py`, Work process `src/mission_control/bootstrap/work_process.py`, Ingress process `src/mission_control/bootstrap/ingress_process.py` | principal, tenant | `tests/acceptance/test_01_architecture.py` | `./dev up --seed tests/tables/compiler/fixtures/seed_f0`<br>`./dev status`<br>`./dev agent coordinator`<br>`./dev down`<br>`missionctl system status` |
| 2 | [Validate a manifest, offline](#validate) | `workflow_validate` | Draft compiler `src/mission_control/application/workflow/draft_compiler.py`, Compiler `src/mission_control/domain/engine/compiler/compiler.py`, Expression evaluator `src/mission_control/domain/engine/expressions/expression_evaluator.py` | none | `tests/acceptance/test_03_manifest_and_compiler.py` | `missionctl workflow validate MANIFEST` |
| 3 | [Fit a stage to a provider](#fit) | `workflow_fit` | Fit `src/mission_control/application/workflow/fit.py`, Provider table `src/mission_control/domain/search/provider_table.py` | none | `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py` | `missionctl workflow fit --stage /workflow/stages/scan MANIFEST` |
| 4 | [Compose: check a draft into a lock](#check) | `workflow_compose` | Workflow composer `src/mission_control/application/workflow/workflow_composer.py`, Draft compiler `src/mission_control/application/workflow/draft_compiler.py`, World reader `src/mission_control/application/workflow/world_reader.py`, Catalog `src/mission_control/application/catalog/` | blob_use, check_result, lock | `tests/acceptance/test_03_manifest_and_compiler.py`, `tests/acceptance/test_08_agent_configuration.py` | `./dev send tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"`<br>`missionctl workflow compose MANIFEST` |
| 5 | [Submit: the sealed plan and its pending approval](#submit) | `launch_submit`, `launch_plan` | Launch gate `src/mission_control/application/launch/launch_gate.py`, Launch `src/mission_control/domain/launch/` | approval, audit_row, blob_use, effective_run_configuration, run, run_journal, run_memory_policy, workflow | `tests/acceptance/test_04_launch.py` | `./dev send tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs" --no-approve`<br>`missionctl launch submit --workflow-id WORKFLOW_ID --lock-hash LOCK_HASH MANIFEST`<br>`missionctl launch plan --run-id RUN_ID` |
| 6 | [A person approves the plan](#approve) | `launch_approve` | Launch gate `src/mission_control/application/launch/launch_gate.py` | approval, audit_row | `tests/acceptance/test_04_launch.py` | `./dev send tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"`<br>`POST /v1/acts/launch_approve` |
| 7 | [Start the run on Temporal](#start) | `launch_start` | Launch gate `src/mission_control/application/launch/launch_gate.py`, Run starter `src/mission_control/adapters/temporal/run_starter.py` | approval, audit_row, launch_decision, principal, run, run_head, run_journal, run_money_account, run_money_price, unit | `tests/acceptance/test_04_launch.py`, `tests/acceptance/test_05_engine.py` | `./dev send tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"`<br>`missionctl launch start --run-id RUN_ID` |
| 8 | [The engine runs the stages](#engine) | none | Tick `src/mission_control/application/engine/tick.py`, Scheduler `src/mission_control/domain/engine/scheduler/scheduler.py`, Run workflow `src/mission_control/adapters/temporal/runtime/workflows/run_workflow.py`, Unit services `src/mission_control/application/engine/unit_services.py`, Worker composition `src/mission_control/adapters/temporal/runtime/worker_composition.py` | accepted_head, accepted_head_history, blob_use, budget_waiter, edge_outcome, export_delivery, export_selection, fact, run, run_head, run_journal, stage_call, stage_request, subagent_exchange, subagent_session, tick_record, unit, unit_attempt | `tests/acceptance/test_05_engine.py` | `./dev watch RUN_ID` |
| 9 | [One agent session on Deep Agents](#session) | none | Agent unit `src/mission_control/adapters/temporal/runtime/workflows/agent_unit.py`, Session activities `src/mission_control/application/engine/session_activities.py`, Deep Agents `src/mission_control/adapters/providers/deep_agents/`, Provider port `src/mission_control/application/ports/provider_port.py`, Blob custody `src/mission_control/application/record/blob_custody.py` | blob, blob_use, entry, entry_batch, output_candidate, output_revision, provider_checkpoint, provider_session, record_change, submit_outcome | `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`, `tests/acceptance/test_07_record.py` | `./dev record RUN_ID --kind model_call` |
| 10 | [Follow the run](#watch) | `run_show`, `run_units` | Run reads `src/mission_control/application/engine/run_reads.py`, Run ledger `src/mission_control/application/engine/run_ledger.py` | none | `tests/acceptance/test_05_engine.py` | `./dev watch RUN_ID`<br>`missionctl run show --run-id RUN_ID`<br>`missionctl run units --run-id RUN_ID` |
| 11 | [Read the record](#record) | `run_entries`, `run_entry` | Session recorder `src/mission_control/application/record/session_recorder.py`, Entry kinds `src/mission_control/domain/record/entry_kinds.py` | none | `tests/acceptance/test_07_record.py` | `./dev record RUN_ID`<br>`./dev record RUN_ID --kind output_submitted`<br>`missionctl run entries --run-id RUN_ID`<br>`missionctl run entry --run-id RUN_ID --address ADDRESS` |
| 12 | [Keep the run's evidence](#evidence) | `run_show`, `run_units`, `run_entries`, `run_entry` | Run reads `src/mission_control/application/engine/run_reads.py`, Session recorder `src/mission_control/application/record/session_recorder.py`, Blob custody `src/mission_control/application/record/blob_custody.py` | none | `tests/acceptance/test_05_engine.py`, `tests/acceptance/test_07_record.py` | `./dev evidence RUN_ID`<br>`./dev evidence --check .generated/runs/RUN_ID`<br>`missionctl run show --run-id RUN_ID`<br>`missionctl run units --run-id RUN_ID`<br>`missionctl run entries --run-id RUN_ID`<br>`missionctl run entry --run-id RUN_ID --address ADDRESS` |
| 13 | [Read or withdraw an approval](#approvals) | `launch_approval`, `launch_revoke_approval`, `access_revoke_principal` | Launch gate `src/mission_control/application/launch/launch_gate.py`, Access `src/mission_control/application/access/` | approval, audit_row, principal, run, run_journal | `tests/acceptance/test_04_launch.py`, `tests/acceptance/test_22_people_and_grants.py` | `missionctl launch approval --approval-id APPROVAL_ID`<br>`missionctl launch revoke approval --approval-id APPROVAL_ID`<br>`missionctl access revoke principal --principal-id PRINCIPAL_ID` |
| – | [Knowledge: what a stage reads from and gives to Knowledge Services](#knowledge) | none | none | none | none | Not built in Mission Control |

## The parts

<a id="stack"></a>
### 1. Start the stack and see it ready

Postgres, Temporal and object storage from deployments/local/compose.yaml, the installer (schema 1.0.0, the first tenant, the owner's missionctl profile), then the four processes api :8700, ingress :8701, scheduler :8702 and work :8703. --seed starts api and work on a seed folder: the fixtures' seeds hold the scripted model, which costs nothing. ./dev status shows each process's health and seed; ./dev agent mints an agent's credential and missionctl profile, for MCP (POST /mcp on the API process) or the API.

- `system_status`, read · agent, person · api, cli, mcp: Report this Mission Control's release, the oldest client it serves, and which stores it can reach.

Modules: Operation dispatcher (`src/mission_control/application/edge/operation_dispatcher.py`, `src/mission_control/application/edge/edge_codes.py`, `src/mission_control/application/edge/local_dispatch.py` and 7 more; tests `tests/tables/operation_dispatcher/`, `tests/tables/startup/`, `tests/acceptance/test_01_architecture.py`); Install (`src/mission_control/bootstrap/install.py`, `src/mission_control/adapters/local/installation_seed.py`; tests `tests/acceptance/test_01_architecture.py`); API process (`src/mission_control/bootstrap/api_process.py`, `src/mission_control/bootstrap/services.py`, `src/mission_control/bootstrap/startup_steps.py` and 3 more; tests `tests/tables/startup/`, `tests/acceptance/test_01_architecture.py`); Scheduler process (`src/mission_control/bootstrap/scheduler_process.py`; tests `tests/acceptance/test_01_architecture.py`); Work process (`src/mission_control/bootstrap/work_process.py`; tests `tests/acceptance/test_01_architecture.py`); Ingress process (`src/mission_control/bootstrap/ingress_process.py`; tests `tests/acceptance/test_01_architecture.py`).

Tooling: `tools/dev/stack.py`, `deployments/local/compose.yaml`, `tests/tables/compiler/fixtures/seed_f0`.

<a id="validate"></a>
### 2. Validate a manifest, offline

The compiler's schema, reference and expression checks, run in missionctl itself with no server and no credential.

- `workflow_validate`, read · agent, person · api, cli, mcp; runs in missionctl, no server: Check a workflow manifest's schema, structure and expressions without the catalog.

Modules: Draft compiler (`src/mission_control/application/workflow/draft_compiler.py`, `src/mission_control/adapters/postgres/postgres_check_results.py`, `src/mission_control/domain/engine/compiler/authoring_requests.py` and 3 more; tests `tests/checks/test_compose_validate_bound.py`, `tests/acceptance/test_03_manifest_and_compiler.py`); Compiler (`src/mission_control/domain/engine/compiler/compiler.py`, `src/mission_control/domain/engine/compiler/input_budget.py`, `src/mission_control/domain/engine/compiler/accepted_names.py` and 26 more; tests `tests/tables/compiler/`, `tests/checks/test_compiler_same_bytes.py`); Expression evaluator (`src/mission_control/domain/engine/expressions/expression_evaluator.py`; tests `tests/tables/expression_evaluator/`).

<a id="fit"></a>
### 3. Fit a stage to a provider

One stage judged against every provider of the provider table: fits, refused (with the cells that refuse) or not runnable. Only Deep Agents is built. The stage is named by its manifest pointer, /workflow/stages/<key>, not by its key.

- `workflow_fit`, read · agent, person · api, cli, mcp: Judge one stage of a draft against every provider, with the refusals compile would give on each.

Modules: Fit (`src/mission_control/application/workflow/fit.py`, `src/mission_control/application/workflow/provider_source.py`, `src/mission_control/application/workflow/hook_routes.py` and 1 more; tests `tests/checks/test_fit_agrees_with_compile.py`, `tests/acceptance/test_03_manifest_and_compiler.py`); Provider table (`src/mission_control/domain/search/provider_table.py`, `src/mission_control/domain/search/provider_checks.py`, `src/mission_control/domain/search/table_data/`; tests `tests/tables/provider_table/`).

<a id="check"></a>
### 4. Compose: check a draft into a lock

The manifest validated, then compiled against the seed catalog and the provider table: refusals, open items, warnings, and the lock of pinned references that submit must name (the reply's check.lock).

- `workflow_compose`, act · agent, person · api, cli, mcp: Validate a manifest, then compile it against the catalog and return its lock.

Modules: Workflow composer (`src/mission_control/application/workflow/workflow_composer.py`; tests `tests/acceptance/test_03_manifest_and_compiler.py`); Draft compiler (`src/mission_control/application/workflow/draft_compiler.py`, `src/mission_control/adapters/postgres/postgres_check_results.py`, `src/mission_control/domain/engine/compiler/authoring_requests.py` and 3 more; tests `tests/checks/test_compose_validate_bound.py`, `tests/acceptance/test_03_manifest_and_compiler.py`); World reader (`src/mission_control/application/workflow/world_reader.py`, `src/mission_control/application/ports/world_port.py`; tests `tests/acceptance/test_03_manifest_and_compiler.py`); Catalog (`src/mission_control/application/catalog/`, `src/mission_control/adapters/postgres/postgres_catalog.py`, `src/mission_control/application/ports/catalog_port.py` and 3 more; tests `tests/tables/catalog/`, `tests/checks/test_catalog_import.py`, `tests/acceptance/test_08_agent_configuration.py`).

<a id="submit"></a>
### 5. Submit: the sealed plan and its pending approval

The checked manifest and its inputs sealed into a run's configuration hash and plan hash, with a pending approval for exactly those hashes. missionctl launch submit takes the inputs as JSON, --inputs '{"topic": "agent SDKs"}' (in PowerShell 7 the same single-quoted text); ./dev send takes them as --input NAME=VALUE.

- `launch_submit`, act · agent, person · api, cli, mcp: Seal a composed workflow with its inputs; returns the plan and an approval link.
- `launch_plan`, read · agent, person · api, cli, mcp: Show the launch plan of a sealed run, whole or by section.

Modules: Launch gate (`src/mission_control/application/launch/launch_gate.py`, `src/mission_control/application/launch/launch_rows.py`, `src/mission_control/application/launch/seal_preparation.py` and 4 more; tests `tests/acceptance/test_04_launch.py`); Launch (`src/mission_control/domain/launch/`; tests `tests/tables/run_configuration/`, `tests/tables/changed_lines/`, `tests/tables/effective_state/`, `tests/tables/start_refusal/`, `tests/tables/audit_masking/`).

Tooling: `tools/dev/runs.py`, `tests/tables/compiler/fixtures/manifests/f0.yaml`, `tests/tables/compiler/fixtures/manifests/f1.yaml`.

<a id="approve"></a>
### 6. A person approves the plan

Person only, and on the API only: no CLI or MCP form until step 3's sign-in page. The answer names the approval and the configuration and plan hashes the person was shown, and renderer_version 1; another hash is refused CONFIGURATION_MISMATCH. ./dev send answers yes with the owner's profile. The link launch_approval returns answers 404 until that page.

- `launch_approve`, act · person (person only) · api: Answer a pending approval as a person: yes or no, for the hash you were shown.

Modules: Launch gate (`src/mission_control/application/launch/launch_gate.py`, `src/mission_control/application/launch/launch_rows.py`, `src/mission_control/application/launch/seal_preparation.py` and 4 more; tests `tests/acceptance/test_04_launch.py`).

<a id="start"></a>
### 7. Start the run on Temporal

Refused with APPROVAL_REQUIRED until the approval stands; then the launch decision, the run's units and the Temporal workflow mc.run.v2.

- `launch_start`, act · agent, person · api, cli, mcp: Start a sealed run whose launch is approved; the reply says what let it through.

Modules: Launch gate (`src/mission_control/application/launch/launch_gate.py`, `src/mission_control/application/launch/launch_rows.py`, `src/mission_control/application/launch/seal_preparation.py` and 4 more; tests `tests/acceptance/test_04_launch.py`); Run starter (`src/mission_control/adapters/temporal/run_starter.py`, `src/mission_control/application/ports/run_starter_port.py`; tests `tests/acceptance/test_04_launch.py`, `tests/checks/test_launch_directives.py`).

<a id="engine"></a>
### 8. The engine runs the stages

No operation: the scheduler process's tick decides which units are ready by routes, when-conditions and joins, and the work process runs each agent unit (Temporal workflow mc.unit.agent.v2).

Modules: Tick (`src/mission_control/application/engine/tick.py`, `src/mission_control/adapters/temporal/runtime/activities/tick_activity.py`; tests `tests/acceptance/test_05_engine.py`, `tests/checks/test_import_contracts.py`); Scheduler (`src/mission_control/domain/engine/scheduler/scheduler.py`, `src/mission_control/domain/engine/scheduler/state.py`, `src/mission_control/domain/engine/scheduler/decisions.py` and 7 more; tests `tests/tables/scheduler/`, `tests/tables/failure_policy/`); Run workflow (`src/mission_control/adapters/temporal/runtime/workflows/run_workflow.py`, `src/mission_control/adapters/temporal/runtime/workflows/work_list.py`; tests `tests/acceptance/test_05_engine.py`); Unit services (`src/mission_control/application/engine/unit_services.py`, `src/mission_control/adapters/temporal/runtime/activities/unit_activities.py`; tests `tests/acceptance/test_05_engine.py`, `tests/conformance/deep_agents/`); Worker composition (`src/mission_control/adapters/temporal/runtime/worker_composition.py`, `src/mission_control/adapters/temporal/runtime/capacity_reporter.py`, `src/mission_control/adapters/temporal/runtime/deployment.py`; tests `tests/acceptance/test_05_engine.py`).

Tooling: `src/mission_control/domain/engine/temporal_names.py`.

<a id="session"></a>
### 9. One agent session on Deep Agents

The Deep Agents adapter drives a session with the stage's instruction, inputs and tools; each message, tool call, model call and submitted output is recorded, and each output's bytes go to custody before their row.

Modules: Agent unit (`src/mission_control/adapters/temporal/runtime/workflows/agent_unit.py`, `src/mission_control/adapters/temporal/runtime/workflows/child_exchange_workflow.py`, `src/mission_control/adapters/temporal/runtime/activities/drive_session_activity.py` and 2 more; tests `tests/checks/test_unit_workflow_replay.py`, `tests/conformance/deep_agents/`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`); Session activities (`src/mission_control/application/engine/session_activities.py`, `src/mission_control/application/engine/session_collaborators.py`, `src/mission_control/application/engine/session_window.py` and 5 more; tests `tests/conformance/deep_agents/`, `tests/conformance/providers/test_scripted_submission.py`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`); Deep Agents (`src/mission_control/adapters/providers/deep_agents/`; tests `tests/conformance/deep_agents/`, `tests/conformance/providers/`, `tests/tables/mapper/`, `tests/tables/scripted_model/`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`); Provider port (`src/mission_control/application/ports/provider_port.py`; tests `tests/conformance/deep_agents/`, `tests/conformance/providers/`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`); Blob custody (`src/mission_control/application/record/blob_custody.py`, `src/mission_control/application/ports/blob_custody_port.py`, `src/mission_control/adapters/postgres/postgres_blob_custody.py` and 1 more; tests `tests/acceptance/test_07_record.py`).

Tooling: `src/mission_control/adapters/providers/deep_agents/pins.toml`, `src/mission_control/domain/search/table_data/providers/deep_agents.yaml`, `src/mission_control/application/workflow/seed_items/model`.

<a id="watch"></a>
### 10. Follow the run

The run's status, its units by state and what it waits on, until it ends completed and accepted, or otherwise.

- `run_show`, read · agent, person · api, cli, mcp: Show one run: status, result, position, unit counts, waits and publications.
- `run_units`, read · agent, person · api, cli, mcp: List a run's units in address order with status, wait reason, release result and seven times.

Modules: Run reads (`src/mission_control/application/engine/run_reads.py`, `src/mission_control/application/run/`, `src/mission_control/application/ports/run_reads_port.py` and 5 more; tests `tests/acceptance/test_04_launch.py`, `tests/checks/test_launch_directives.py`); Run ledger (`src/mission_control/application/engine/run_ledger.py`, `src/mission_control/application/ports/run_ledger_port.py`, `src/mission_control/adapters/postgres/postgres_run_ledger.py` and 1 more; tests `tests/acceptance/test_05_engine.py`, `tests/conformance/deep_agents/`).

<a id="record"></a>
### 11. Read the record

The run's entries in order, paged and bounded, and any entry's body opened by address, its bytes checked against the hash its row names.

- `run_entries`, read · agent, person · api, cli, mcp: List the entries under an address of a run in position order, with excerpts, one page at a time.
- `run_entry`, read · agent, person · api, cli, mcp: Open one entry's body by its address, one slice at a time.

Modules: Session recorder (`src/mission_control/application/record/session_recorder.py`, `src/mission_control/application/record/entry_reads.py`, `src/mission_control/application/record/record_stream.py` and 5 more; tests `tests/acceptance/test_07_record.py`, `tests/conformance/deep_agents/`, `tests/tables/entry_reads/`); Entry kinds (`src/mission_control/domain/record/entry_kinds.py`, `src/mission_control/domain/record/entry_types.py`, `src/mission_control/domain/record/entry_fact_types.py` and 5 more; tests `tests/tables/entry_kinds/`, `tests/tables/entry_body/`, `tests/tables/entry_address/`, `tests/tables/redaction/`).

<a id="evidence"></a>
### 12. Keep the run's evidence

Every submitted output reopened and re-hashed, the readable transcript and a receipt (units, outputs, hashes, recorded usage, the priced receipt of a paid run), in one folder that outlives the stack.

- `run_show`, read · agent, person · api, cli, mcp: Show one run: status, result, position, unit counts, waits and publications.
- `run_units`, read · agent, person · api, cli, mcp: List a run's units in address order with status, wait reason, release result and seven times.
- `run_entries`, read · agent, person · api, cli, mcp: List the entries under an address of a run in position order, with excerpts, one page at a time.
- `run_entry`, read · agent, person · api, cli, mcp: Open one entry's body by its address, one slice at a time.

Modules: Run reads (`src/mission_control/application/engine/run_reads.py`, `src/mission_control/application/run/`, `src/mission_control/application/ports/run_reads_port.py` and 5 more; tests `tests/acceptance/test_04_launch.py`, `tests/checks/test_launch_directives.py`); Session recorder (`src/mission_control/application/record/session_recorder.py`, `src/mission_control/application/record/entry_reads.py`, `src/mission_control/application/record/record_stream.py` and 5 more; tests `tests/acceptance/test_07_record.py`, `tests/conformance/deep_agents/`, `tests/tables/entry_reads/`); Blob custody (`src/mission_control/application/record/blob_custody.py`, `src/mission_control/application/ports/blob_custody_port.py`, `src/mission_control/adapters/postgres/postgres_blob_custody.py` and 1 more; tests `tests/acceptance/test_07_record.py`).

Tooling: `tools/dev/runs.py`, `tools/record/paid_transcript.py`.

<a id="approvals"></a>
### 13. Read or withdraw an approval

An approval's state, and a person's withdrawal of an approval or of a principal's credential.

- `launch_approval`, read · agent, person · api, cli, mcp: Show an approval's state, its short code and the link a person opens to answer it.
- `launch_revoke_approval`, act · person (person only) · api, cli, mcp: Revoke an approval you or another person gave, so that it lets nothing start.
- `access_revoke_principal`, act · person (person only) · api, cli, mcp: Cut off a principal's credentials for subsequent requests.

Modules: Launch gate (`src/mission_control/application/launch/launch_gate.py`, `src/mission_control/application/launch/launch_rows.py`, `src/mission_control/application/launch/seal_preparation.py` and 4 more; tests `tests/acceptance/test_04_launch.py`); Access (`src/mission_control/application/access/`, `src/mission_control/application/ports/principal_revoker_port.py`; tests `tests/acceptance/test_22_people_and_grants.py`, `tests/acceptance/test_10_sandbox_and_environment.py`, `tests/acceptance/test_04_launch.py`).

<a id="knowledge"></a>
### Knowledge: what a stage reads from and gives to Knowledge Services

**Not built in Mission Control.** Owned by MCB-18 (K1, the specifications of step 3 and Knowledge Services' first part, OVE-261), step 4 of the build, and the Knowledge Services issues MCB-20 to MCB-22 (OVE-265 to OVE-267), which keep their own feature maps in Knowledge Services' repository.

No operation of the registry, no module of the code map and no table of the contract serve it yet. SD-124 and SD-125 name `src/mission_control/application/knowledge/**` for when it is built, and are unenforced.
