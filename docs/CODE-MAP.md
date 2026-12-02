# Code map

Written by `./dev docs` from `.sdlc/modules.json`; never edited by hand (02, 5.2). One
section for each module that is built: its home first among its paths.

## Operation registry

One entry for each operation, with its shapes, its principals and its surfaces; the snapshot every surface is made from, and what changed since an earlier one

- Specification: `01-architecture`
- Layer: domain
- Paths: `src/mission_control/domain/surface/operation_registry.py`, `src/mission_control/domain/surface/edge_types.py`, `src/mission_control/domain/surface/local_operations.py`, `src/mission_control/domain/surface/feature_keys.py`
- Tests: `tests/tables/operation_registry/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## Surface generator

What each surface needs, made from a registry snapshot: the routes, the tools by principal kind, the commands, the skill entries, the envelope and the ceilings

- Specification: `01-architecture`
- Layer: domain
- Paths: `src/mission_control/domain/surface/surface_generator.py`
- Tests: `tests/tables/surface_generator/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## Operation dispatcher

The one function every binder calls: it carries a call from a transport to a handler and back, and makes every refusal the edge itself can give

- Specification: `01-architecture`
- Layer: application
- Paths: `src/mission_control/application/edge/operation_dispatcher.py`, `src/mission_control/application/edge/edge_codes.py`, `src/mission_control/application/edge/local_dispatch.py`, `src/mission_control/application/edge/repeat_passing.py`, `src/mission_control/application/edge/request_parse.py`, `src/mission_control/application/edge/startup.py`, `src/mission_control/application/edge/show_status.py`, `src/mission_control/application/ports/faults.py`
- Tests: `tests/tables/operation_dispatcher/`, `tests/tables/startup/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## Request verifier

Who calls: the credential verified against the installation's keys, the principal read, and the authority that lets it through

- Specification: `01-architecture`
- Layer: application
- Paths: `src/mission_control/application/edge/request_verifier.py`, `src/mission_control/application/edge/owner_authority.py`, `src/mission_control/adapters/postgres/postgres_principal_reads.py`, `src/mission_control/adapters/local/local_issuer_keys.py`
- Tests: `tests/tables/operation_dispatcher/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## Scope

The transaction of a database call bound to one tenant, the pool of one login, and the call of a function by name

- Specification: `01-architecture`
- Layer: adapters
- Paths: `src/mission_control/adapters/postgres/scope.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Temporal client

Whether Temporal answers, for the processes' start-up and show_status

- Specification: `01-architecture`
- Layer: adapters
- Paths: `src/mission_control/adapters/temporal/temporal_client.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Launch gate

Seal checked inputs and configuration, show the plan, bind a person's decision to its hashes, and start the approved run

- Specification: `04-launch`
- Layer: application
- Paths: `src/mission_control/application/launch/launch_gate.py`, `src/mission_control/application/launch/launch_operations.py`, `src/mission_control/application/launch/launch_rows.py`, `src/mission_control/application/launch/seal_preparation.py`, `src/mission_control/adapters/postgres/postgres_launch_gate.py`
- Tests: `tests/acceptance/test_04_launch.py`
- Verify: `./dev accept 04-launch`

## Run starter and reads

Start the committed run under its derived Temporal identity and expose its PostgreSQL status and units

- Specification: `05-engine`
- Layer: application
- Paths: `src/mission_control/application/ports/run_starter_port.py`, `src/mission_control/adapters/temporal/run_starter.py`, `src/mission_control/application/engine/run_reads.py`, `src/mission_control/adapters/postgres/postgres_run_reads.py`
- Tests: `tests/acceptance/test_04_launch.py`
- Verify: `./dev accept 04-launch`

## Blob custody

Store immutable content by tenant and hash, verify it on retrieval, and maintain the custody row through guarded database calls.

- Specification: `07-record`
- Layer: application
- Paths: `src/mission_control/application/record/blob_custody.py`, `src/mission_control/application/ports/blob_custody_port.py`, `src/mission_control/adapters/postgres/postgres_blob_custody.py`, `src/mission_control/adapters/storage/s3_blob_store.py`
- Tests: `tests/acceptance/test_07_record.py`
- Verify: `./dev check`, `./dev accept 07-record`

## API binder

The API's two route families and each process's health check, calling the dispatcher and holding no rule

- Specification: `01-architecture`
- Layer: interfaces
- Paths: `src/mission_control/interfaces/http/api_binder.py`, `src/mission_control/interfaces/http/health.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## MCP binder

The MCP server at /mcp, stateless JSON-RPC, calling the dispatcher and holding no rule

- Specification: `01-architecture`
- Layer: interfaces
- Paths: `src/mission_control/interfaces/mcp/mcp_binder.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Socketio binder

The Socket.IO namespace, which authenticates at connect and holds no rule

- Specification: `01-architecture`
- Layer: interfaces
- Paths: `src/mission_control/interfaces/socketio/socketio_binder.py`
- Tests: `tests/tables/missionctl/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Missionctl

The command line of Mission Control: its commands from the snapshot, its profile, and the request sent as the API binder takes it

- Specification: `01-architecture`
- Layer: interfaces
- Paths: `src/mission_control/interfaces/cli/missionctl.py`, `src/mission_control/interfaces/cli/__main__.py`
- Tests: `tests/tables/missionctl/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## API process

The process that holds every surface; with the start-up and serving shared by the four processes, and the settings they read

- Specification: `01-architecture`
- Layer: bootstrap
- Paths: `src/mission_control/bootstrap/api_process.py`, `src/mission_control/bootstrap/serving.py`, `src/mission_control/bootstrap/process_settings.py`
- Tests: `tests/tables/startup/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## Scheduler process

The process that holds the run and scope workflows and their ticks; it holds no storage credential

- Specification: `01-architecture`
- Layer: bootstrap
- Paths: `src/mission_control/bootstrap/scheduler_process.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Work process

The process that runs a unit's work and composes the provider adapters

- Specification: `01-architecture`
- Layer: bootstrap
- Paths: `src/mission_control/bootstrap/work_process.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Ingress process

The process that receives what outside services send

- Specification: `01-architecture`
- Layer: bootstrap
- Paths: `src/mission_control/bootstrap/ingress_process.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Install

The installer: the schema version under its lock, the tenant of the seed file, the issuer's keys and the owner's profile

- Specification: `01-architecture`
- Layer: bootstrap
- Paths: `src/mission_control/bootstrap/install.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Expression evaluator

Compiles and evaluates conditions

- Specification: `03-manifest-and-compiler`
- Layer: domain
- Paths: `src/mission_control/domain/engine/expressions/expression_evaluator.py`
- Tests: `tests/tables/expression_evaluator/`
- Verify: `./dev check`

## Compiler

A manifest's bytes into a GraphIR and a lock, or refusals, open items and warnings in the one refusal shape, with no server, no database and no clock

- Specification: `03-manifest-and-compiler`
- Layer: domain
- Paths: `src/mission_control/domain/engine/compiler/compiler.py`, `src/mission_control/domain/engine/compiler/accepted_names.py`, `src/mission_control/domain/engine/compiler/base_schema.py`, `src/mission_control/domain/engine/compiler/compile_state.py`, `src/mission_control/domain/engine/compiler/compile_types.py`, `src/mission_control/domain/engine/compiler/edges_and_cells.py`, `src/mission_control/domain/engine/compiler/edit_distance.py`, `src/mission_control/domain/engine/compiler/findings.py`, `src/mission_control/domain/engine/compiler/fragment_places.py`, `src/mission_control/domain/engine/compiler/graph_passes.py`, `src/mission_control/domain/engine/compiler/layer_rules.py`, `src/mission_control/domain/engine/compiler/manifest_parse.py`, `src/mission_control/domain/engine/compiler/manifest_pointer.py`, `src/mission_control/domain/engine/compiler/manifest_types.py`, `src/mission_control/domain/engine/compiler/names_and_lock.py`, `src/mission_control/domain/engine/compiler/product.py`, `src/mission_control/domain/engine/compiler/refusal_texts.py`, `src/mission_control/domain/engine/compiler/registered_checks.py`, `src/mission_control/domain/engine/compiler/registry/`, `src/mission_control/domain/engine/compiler/resolve_contracts.py`, `src/mission_control/domain/engine/compiler/stage_cells.py`, `src/mission_control/domain/engine/compiler/stage_expressions.py`, `src/mission_control/domain/engine/compiler/typed_views.py`, `src/mission_control/domain/engine/compiler/yaml_document.py`, `src/mission_control/domain/engine/canonical_json.py`
- Tests: `tests/tables/compiler/`, `tests/checks/test_compiler_same_bytes.py`
- Verify: `./dev check`

## Contract resolver

What an output's contract asks of a consumer, and whether a binding meets it

- Specification: `03-manifest-and-compiler`
- Layer: domain
- Paths: `src/mission_control/domain/engine/compiler/contracts/contract_resolver.py`, `src/mission_control/domain/engine/compiler/contracts/schema_dialect.py`
- Tests: `tests/tables/contract_resolver/`
- Verify: `./dev check`

## Seed catalog

The catalog's reads over the item files of the seed directory, a stand-in for 08's Catalog until build step 3

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/authoring/seed_catalog.py`, `src/mission_control/application/authoring/seed_items/`
- Tests: `tests/tables/compiler/`
- Verify: `./dev check`

## Launch rules

Seal the launch configuration, render plans, mask audit inputs and decide approval state.

- Specification: `04-launch`
- Layer: domain
- Paths: `src/mission_control/domain/launch/`
- Tests: `tests/tables/run_configuration/`, `tests/tables/changed_lines/`, `tests/tables/effective_state/`, `tests/tables/start_refusal/`, `tests/tables/audit_masking/`
- Verify: `./dev check`

## Scheduler

Fold a scope snapshot into the ordered decisions of its sealed scheduler version.

- Specification: `05-engine`
- Layer: domain
- Paths: `src/mission_control/domain/engine/scheduler/scheduler.py`, `src/mission_control/domain/engine/scheduler/state.py`, `src/mission_control/domain/engine/scheduler/decisions.py`, `src/mission_control/domain/engine/scheduler/versions/`, `src/mission_control/domain/engine/scheduler/slots.py`, `src/mission_control/domain/engine/scheduler/projection.py`, `src/mission_control/domain/engine/scheduler/completion.py`, `src/mission_control/domain/engine/scheduler/failure_policy.py`, `src/mission_control/domain/engine/scheduler/__init__.py`, `src/mission_control/domain/engine/engine_errors.py`
- Tests: `tests/tables/scheduler/`, `tests/tables/failure_policy/`
- Verify: `./dev check`

## Activation

Classify dependencies, decide routes and release, and reject a join the graph cannot reach.

- Specification: `05-engine`
- Layer: domain
- Paths: `src/mission_control/domain/engine/scheduler/activation.py`, `src/mission_control/domain/engine/scheduler/quorum.py`, `src/mission_control/domain/engine/scheduler/join_reachable.py`
- Tests: `tests/tables/activation/`, `tests/tables/compiler/`
- Verify: `./dev check`

## Transfer plan stand-in

Seal each admitted binding against its accepted heads and workflow inputs.

- Specification: `05-engine`
- Layer: domain
- Paths: `src/mission_control/domain/engine/sealed_plan.py`
- Tests: `tests/tables/sealed_plan/`
- Verify: `./dev check`

## Journal reducer

Rebuild a run's decided units, outcomes, facts and accepted heads from its decision journal.

- Specification: `05-engine`
- Layer: domain
- Paths: `src/mission_control/domain/engine/journal_reducer.py`
- Tests: `tests/tables/journal_reducer/`
- Verify: `./dev check`

## Provider table

Validate release capabilities and provider cells and identify their contents by hash.

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: domain
- Paths: `src/mission_control/domain/search/`
- Tests: `tests/tables/provider_table/`
- Verify: `./dev check`

## Entry kinds

Declare the record entry kinds and validate the key, facts and body of each phase.

- Specification: `07-record`
- Layer: domain
- Paths: `src/mission_control/domain/record/`
- Tests: `tests/tables/entry_kinds/`
- Verify: `./dev check`

## World reader

Read seed catalog items, provider cells and registered lookups at a consistent generation and version.

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/authoring/world_reader.py`
- Tests: `tests/acceptance/test_03_manifest_and_compiler.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## Draft check

Compile a selection, put its refusal details in custody, then record its result and lock in one database transaction.

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/authoring/draft_check.py`, `src/mission_control/application/authoring/authoring_operations.py`, `src/mission_control/adapters/postgres/postgres_check_results.py`, `src/mission_control/domain/engine/compiler/authoring_requests.py`
- Tests: `tests/acceptance/test_03_manifest_and_compiler.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## Provider fit

Read the selected table, compare runnable pins to the catalog and report each provider's fit for a stage.

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: application
- Paths: `src/mission_control/application/authoring/fit.py`, `src/mission_control/application/authoring/provider_source.py`, `src/mission_control/bootstrap/provider_settings.py`
- Tests: `tests/checks/test_fit_agrees_with_compile.py`, `tests/acceptance/test_03_manifest_and_compiler.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`
