---
type: Code Map
title: Code map
description: Code map of the modules, their homes, roles and executable checks.
tags: [implementation, code, tests, verification]
---
# Code map

Written by `./dev docs` from `.sdlc/modules.json`; never edited by hand (02, 5.2). One
section for each module that is built: its home first among its paths.

Start with the [operation index](../features/operations.md) for a handler and its SQL,
[environment](ENVIRONMENT.md) for process settings or [vocabulary](VOCABULARY.md)
for state transitions. Follow an operation from `application/domains.py` under
`src/mission_control/` to its service. Domain rules decide, application ports describe
I/O, adapters implement those ports and bootstrap wires them to the processes.

## Operation registry

Validate and publish operation facts and compare their versioned snapshots. The operation spec materializer joins those same facts to each live handler. The registry table checks publication and the architecture walk exercises the generated surfaces.

- Specification: `01-architecture`
- Layer: domain
- Paths: `src/mission_control/domain/surface/operation_registry.py`, `src/mission_control/domain/surface/compatibility.py`, `src/mission_control/domain/surface/registry_json.py`, `src/mission_control/domain/surface/schema_shape.py`, `src/mission_control/domain/surface/snapshot_file.py`, `src/mission_control/domain/surface/edge_types.py`, `src/mission_control/domain/surface/local_operations.py`, `src/mission_control/domain/surface/feature_keys.py`
- Tests: `tests/tables/operation_registry/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## Operation spec

What an operation declares, the limits on its request values, the rules each declaration must satisfy, and how the API binds handlers to checked declarations.

- Specification: `01-architecture`
- Layer: domain
- Paths: `src/mission_control/domain/surface/operation_spec.py`, `src/mission_control/domain/surface/receipt_render.py`, `src/mission_control/domain/surface/operation_rules.py`, `src/mission_control/domain/surface/constraints.py`, `src/mission_control/domain/surface/materialize.py`, `src/mission_control/application/domains.py`
- Tests: `tests/checks/test_operation_spec.py`, `tests/checks/test_operation_limits.py`, `tests/acceptance/test_08_agent_configuration.py`
- Verify: `./dev check`, `./dev docs`, `./dev accept 08-agent-configuration`

## Surface generator

What each surface needs, made from a registry snapshot: the routes, the tools by principal kind, the commands, the skill entries, the envelope and the ceilings of each agent tool profile; and the one rendered text of a result, the same on the CLI and over MCP

- Specification: `01-architecture`
- Layer: domain
- Paths: `src/mission_control/domain/surface/surface_generator.py`, `src/mission_control/domain/surface/rendered_reply.py`
- Tests: `tests/tables/surface_generator/`, `tests/tables/rendered_reply/`, `tests/checks/test_rendered_replies.py`, `tests/acceptance/test_01_architecture.py`, `tests/acceptance/operation_walks.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## Operation dispatcher

Check the caller, the published operation and the request before invoking its bound handler. Validate the answer and map edge refusals and passing faults.

- Specification: `01-architecture`
- Layer: application
- Paths: `src/mission_control/application/edge/operation_dispatcher.py`, `src/mission_control/application/edge/edge_codes.py`, `src/mission_control/application/edge/local_dispatch.py`, `src/mission_control/application/edge/repeat_passing.py`, `src/mission_control/application/edge/request_parse.py`, `src/mission_control/application/edge/startup.py`, `src/mission_control/application/edge/settings_schema.py`, `src/mission_control/application/edge/show_status.py`, `src/mission_control/application/ports/faults.py`, `src/mission_control/domain/surface/edge_catalog.py`
- Tests: `tests/tables/operation_dispatcher/`, `tests/tables/startup/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## Request verifier

Who calls: the credential verified against the installation's keys, the principal read, and the authority that lets it through

- Specification: `01-architecture`
- Layer: application
- Paths: `src/mission_control/application/edge/request_verifier.py`, `src/mission_control/application/edge/owner_authority.py`, `src/mission_control/application/edge/scoped_principal_grants.py`, `src/mission_control/adapters/postgres/postgres_principal_reads.py`, `src/mission_control/adapters/local/local_issuer_keys.py`, `src/mission_control/application/people/`, `src/mission_control/adapters/postgres/postgres_people.py`, `src/mission_control/adapters/passkeys/`, `src/mission_control/adapters/local/ceremony_signer.py`, `src/mission_control/adapters/local/workspace_notebook.py`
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

Whether Temporal answers, for the processes' start-up and system_status

- Specification: `01-architecture`
- Layer: adapters
- Paths: `src/mission_control/adapters/temporal/temporal_client.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Launch gate

Seal checked inputs and configuration, show the plan, bind a person's decision to its hashes, and start the approved run. Declare the launch domain's operation specs and handlers.

- Specification: `04-launch`
- Layer: application
- Paths: `src/mission_control/application/launch/launch_gate.py`, `src/mission_control/application/launch/launch_rows.py`, `src/mission_control/application/launch/seal_preparation.py`, `src/mission_control/application/launch/launch_refusals.py`, `src/mission_control/adapters/postgres/postgres_launch_gate.py`, `src/mission_control/application/launch/launch_surface.py`, `src/mission_control/application/launch/launch_handlers.py`, `src/mission_control/application/ports/schema_workspace_port.py`, `src/mission_control/adapters/local/contract_schema_cutter.py`
- Tests: `tests/acceptance/test_04_launch.py`
- Verify: `./dev accept 04-launch`

## Access

Tenant secrets and host ceilings, staged person acts, record grants, and principal revocation.

- Specification: `22-people-and-grants`
- Layer: application
- Paths: `src/mission_control/application/access/`, `src/mission_control/application/ports/principal_revoker_port.py`
- Tests: `tests/acceptance/test_22_people_and_grants.py`, `tests/acceptance/test_10_sandbox_and_environment.py`, `tests/acceptance/test_04_launch.py`
- Verify: `./dev accept 22-people-and-grants`, `./dev accept 10-sandbox-and-environment`

## System

Publish the system status operation and bind it to the installation's health and release sources.

- Specification: `01-architecture`
- Layer: application
- Paths: `src/mission_control/application/system/`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Run starter

Start the committed run workflow under its derived Temporal identity and search attributes, outside runtime/ so that the API process may import it

- Specification: `05-engine`
- Layer: adapters
- Paths: `src/mission_control/adapters/temporal/run_starter.py`, `src/mission_control/application/ports/run_starter_port.py`
- Tests: `tests/acceptance/test_04_launch.py`, `tests/checks/test_launch_directives.py`
- Verify: `./dev check`, `./dev accept 04-launch`

## Control

The control domain declares commands, run acts, checkpoint reviews, forks and workspace takeover. RunControl, ReviewDesk and ForkGroups record decisions and wake the engine. Its codes (control_codes.py) are the refusals of steering a run and of a person's acts; receipt_refusals.py turns a receipt's failed state into one of them (U23).

- Specification: `05-engine`
- Layer: application
- Paths: `src/mission_control/application/control/`, `src/mission_control/domain/engine/control_codes.py`
- Tests: `tests/checks/test_launch_directives.py`, `tests/checks/test_receipt_refusals.py`, `tests/acceptance/test_05_engine.py`
- Verify: `./dev check`, `./dev accept 05-engine`

## Run reads

The run domain declares ten reads. RunReader reads run overviews, units, change feeds and review rounds through the run ledger and record store.

- Specification: `05-engine`
- Layer: application
- Paths: `src/mission_control/application/engine/run_reads.py`, `src/mission_control/application/run/`, `src/mission_control/application/ports/run_reads_port.py`, `src/mission_control/application/engine/steering.py`, `src/mission_control/application/engine/fork_groups.py`, `src/mission_control/application/engine/review_inputs.py`, `src/mission_control/application/engine/fork_plans.py`, `src/mission_control/adapters/postgres/postgres_run_reads.py`
- Tests: `tests/acceptance/test_04_launch.py`, `tests/checks/test_launch_directives.py`
- Verify: `./dev check`, `./dev accept 04-launch`

## Candidate dispatcher

Register a restricted output revision as a Knowledge Services candidate and admit the signed chosen revision, recovering a lost acknowledgement by the original key.

- Specification: `13-transfer-and-outputs`
- Layer: adapters
- Paths: `src/mission_control/adapters/knowledge/candidate_dispatcher.py`, `src/mission_control/adapters/knowledge/operations.py`
- Tests: `tests/acceptance/test_13_transfer_and_outputs.py`
- Verify: `./dev check`, `./dev accept 13-transfer-and-outputs`

## Export publication

Deliver a signed export under its sealed application binding and reconcile each destination's receipt using its original key.

- Specification: `13-transfer-and-outputs`
- Layer: adapters
- Paths: `src/mission_control/adapters/local/export_publication.py`, `src/mission_control/adapters/local/export_routes.py`, `src/mission_control/adapters/local/publication_lookup.py`
- Tests: `tests/acceptance/test_13_transfer_and_outputs.py`
- Verify: `./dev check`, `./dev accept 13-transfer-and-outputs`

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
- Paths: `src/mission_control/interfaces/http/api_binder.py`, `src/mission_control/interfaces/http/pages/`, `src/mission_control/interfaces/http/health.py`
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

Authenticate the socket and bound one acknowledged page per active run subscription.

- Specification: `01-architecture`
- Layer: interfaces
- Paths: `src/mission_control/interfaces/socketio/socketio_binder.py`, `src/mission_control/interfaces/socketio/run_subscription.py`
- Tests: `tests/tables/missionctl/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev accept 01-architecture`

## Missionctl

The command line of Mission Control: its commands from the snapshot, its profile, the request sent as the API binder takes it, and the reply printed as its operation's rendered text

- Specification: `01-architecture`
- Layer: interfaces
- Paths: `src/mission_control/interfaces/cli/missionctl.py`, `src/mission_control/interfaces/cli/missionctl_files.py`, `src/mission_control/interfaces/cli/missionctl_client.py`, `src/mission_control/interfaces/cli/missionctl_openai.py`, `src/mission_control/interfaces/cli/missionctl_help.py`, `src/mission_control/interfaces/cli/missionctl_text.py`, `src/mission_control/interfaces/cli/__main__.py`, `src/mission_control/adapters/local/missionctl_profile.py`
- Tests: `tests/tables/missionctl/`, `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

## API process

The process that holds every surface; with the start-up and serving shared by the four processes, and the settings they read

- Specification: `01-architecture`
- Layer: bootstrap
- Paths: `src/mission_control/bootstrap/api_process.py`, `src/mission_control/bootstrap/services.py`, `src/mission_control/bootstrap/startup_steps.py`, `src/mission_control/adapters/local/clock.py`, `src/mission_control/bootstrap/serving.py`, `src/mission_control/bootstrap/process_settings.py`, `src/mission_control/bootstrap/knowledge.py`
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
- Paths: `src/mission_control/bootstrap/install.py`, `src/mission_control/adapters/local/installation_seed.py`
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

Compile a YAML manifest into the graph definition (GraphIR) and its immutable lock, or report refusals, open items and warnings. The compiler runs without a server, database or clock.

- Specification: `03-manifest-and-compiler`
- Layer: domain
- Paths: `src/mission_control/domain/engine/compiler/compiler.py`, `src/mission_control/domain/engine/compiler/input_budget.py`, `src/mission_control/domain/engine/compiler/media_blocks.py`, `src/mission_control/domain/engine/compiler/accepted_names.py`, `src/mission_control/domain/engine/compiler/base_schema.py`, `src/mission_control/domain/engine/compiler/compile_state.py`, `src/mission_control/domain/engine/compiler/compile_types.py`, `src/mission_control/domain/engine/compiler/edges_and_cells.py`, `src/mission_control/domain/engine/compiler/edit_distance.py`, `src/mission_control/domain/engine/compiler/findings.py`, `src/mission_control/domain/engine/compiler/fragment_places.py`, `src/mission_control/domain/engine/compiler/graph_passes.py`, `src/mission_control/domain/engine/compiler/transfer_contracts.py`, `src/mission_control/domain/engine/compiler/layer_rules.py`, `src/mission_control/domain/engine/compiler/manifest_parse.py`, `src/mission_control/domain/engine/compiler/manifest_pointer.py`, `src/mission_control/domain/engine/compiler/manifest_types.py`, `src/mission_control/domain/engine/compiler/names_and_lock.py`, `src/mission_control/domain/engine/compiler/product.py`, `src/mission_control/domain/engine/compiler/refusal_texts.py`, `src/mission_control/domain/engine/compiler/registered_checks.py`, `src/mission_control/domain/engine/compiler/registry/`, `src/mission_control/domain/engine/compiler/resolve_contracts.py`, `src/mission_control/domain/engine/compiler/stage_cells.py`, `src/mission_control/domain/engine/compiler/stage_expressions.py`, `src/mission_control/domain/engine/compiler/supply_links.py`, `src/mission_control/domain/engine/compiler/template_slots.py`, `src/mission_control/domain/engine/compiler/typed_views.py`, `src/mission_control/domain/engine/compiler/yaml_document.py`, `src/mission_control/domain/engine/canonical_json.py`
- Tests: `tests/tables/compiler/`, `tests/checks/test_compiler_same_bytes.py`
- Verify: `./dev check`

## Contract resolver

What an output's contract asks of a consumer, and whether a binding meets it

- Specification: `03-manifest-and-compiler`
- Layer: domain
- Paths: `src/mission_control/domain/engine/compiler/contracts/contract_resolver.py`, `src/mission_control/domain/engine/compiler/contracts/schema_dialect.py`
- Tests: `tests/tables/contract_resolver/`
- Verify: `./dev check`

## Catalog

Read and change tenant catalog items (ItemStore), search them (CatalogSearch), copy a configured source's skills in as pinned, unadmitted versions (CatalogImport, from the sources file MC_IMPORT_SOURCES_FILE), let a person admit a version (ItemStore.admit), show what each provider of the loaded provider table can do (ProviderCatalog), load shipped versions at startup (SeedLoader) and approve pinned MCP tool definitions.

- Specification: `08-agent-configuration`
- Layer: application
- Paths: `src/mission_control/application/catalog/`, `src/mission_control/adapters/postgres/postgres_catalog.py`, `src/mission_control/application/ports/catalog_port.py`, `src/mission_control/application/ports/import_source_port.py`, `src/mission_control/adapters/local/import_sources.py`, `src/mission_control/adapters/local/provider_proxy.py`, `src/mission_control/application/workflow/seed_items/`
- Tests: `tests/tables/catalog/`, `tests/checks/test_catalog_import.py`, `tests/acceptance/test_08_agent_configuration.py`
- Verify: `./dev check`, `./dev accept 08-agent-configuration`

## Secret store

Seal, store, resolve and archive a tenant's secrets by name, and its host ceiling; the one module that holds the installation's secrets key.

- Specification: `10-sandbox-and-environment`
- Layer: adapters
- Paths: `src/mission_control/adapters/secret_store/`, `src/mission_control/application/ports/secret_store_port.py`, `src/mission_control/adapters/postgres/postgres_secret_store.py`
- Tests: `tests/tables/value_cipher/`
- Verify: `./dev check`

## Catalog items

Validate item bodies, named refs, lifecycle events and provider features before a version enters the catalog, and plan the items a source's skills become (import_plan).

- Specification: `08-agent-configuration`
- Layer: domain
- Paths: `src/mission_control/domain/catalog/catalog_items.py`, `src/mission_control/domain/catalog/`, `src/mission_control/domain/agents/agent_fragments.py`, `src/mission_control/domain/agents/lifecycle_events.py`, `src/mission_control/domain/agents/provider_features.py`
- Tests: `tests/tables/item_rules/`, `tests/tables/import_plan/`, `tests/tables/provider_features/`
- Verify: `./dev check`

## Remote definitions

Fetch a server's tool definitions for the catalog, validate them and hash their canonical representation.

- Specification: `08-agent-configuration`
- Layer: domain
- Paths: `src/mission_control/domain/agents/remote_definitions.py`, `src/mission_control/adapters/mcp/`, `src/mission_control/application/ports/remote_server_port.py`
- Tests: `tests/tables/remote_definitions/`, `tests/acceptance/test_08_agent_configuration.py`
- Verify: `./dev check`, `./dev accept 08-agent-configuration`

## Launch

The Launch gate's pure rules: seal the launch configuration, render plans, mask audit inputs and decide approval state.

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

## Sealed plan

Seals accepted source revisions, receiver placements, workspace snapshots and scoped handoff grants at admission.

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
- Paths: `src/mission_control/domain/search/provider_table.py`, `src/mission_control/domain/search/provider_checks.py`, `src/mission_control/domain/search/table_data/`
- Tests: `tests/tables/provider_table/`
- Verify: `./dev check`

## Entry kinds

Declare the record entry kinds and validate the key, facts and body of each phase; the body rule and excerpt, redaction, and the address of a read.

- Specification: `07-record`
- Layer: domain
- Paths: `src/mission_control/domain/record/entry_kinds.py`, `src/mission_control/domain/record/run_events.py`, `src/mission_control/domain/record/entry_types.py`, `src/mission_control/domain/record/entry_fact_types.py`, `src/mission_control/domain/record/entry_body.py`, `src/mission_control/domain/record/entry_address.py`, `src/mission_control/domain/record/record_codes.py`, `src/mission_control/domain/record/redaction.py`, `src/mission_control/domain/record/redaction_patterns.toml`
- Tests: `tests/tables/entry_kinds/`, `tests/tables/entry_body/`, `tests/tables/entry_address/`, `tests/tables/redaction/`
- Verify: `./dev check`

## World reader

Read seed catalog items, provider cells and registered lookups at a consistent generation and version.

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/workflow/world_reader.py`, `src/mission_control/application/ports/world_port.py`
- Tests: `tests/acceptance/test_03_manifest_and_compiler.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## Draft compiler

Compile a draft against one world, store its refusal details and record the result and lock. Recompile a locked draft for launch and cut its check reply, and compose's validation findings, to 8,000 characters.

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/workflow/draft_compiler.py`, `src/mission_control/adapters/postgres/postgres_check_results.py`, `src/mission_control/domain/engine/compiler/authoring_requests.py`, `src/mission_control/application/workflow/check_reply.py`, `src/mission_control/application/ports/check_results_port.py`, `src/mission_control/application/ports/window_composer_port.py`
- Tests: `tests/checks/test_compose_validate_bound.py`, `tests/acceptance/test_03_manifest_and_compiler.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## Bounded reply

Cut a reply to a limit by removing its least useful parts first.

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/bounded_reply.py`
- Tests: `tests/acceptance/test_03_manifest_and_compiler.py`, `tests/checks/test_fit_agrees_with_compile.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## Workflow composer

Validate a manifest offline, check it against the catalog and give its author the next steps.

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/workflow/workflow_composer.py`
- Tests: `tests/acceptance/test_03_manifest_and_compiler.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## Workflow handlers

Declare workflow operations, bind them to services and map expected workflow errors.

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/workflow/workflow_handlers.py`, `src/mission_control/application/workflow/workflow_surface.py`, `src/mission_control/application/workflow/workflow_errors.py`
- Tests: `tests/acceptance/test_03_manifest_and_compiler.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## Fit

Read the selected table, compare runnable pins to the catalog and report each provider's fit for a stage.

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: application
- Paths: `src/mission_control/application/workflow/fit.py`, `src/mission_control/application/workflow/provider_source.py`, `src/mission_control/application/workflow/hook_routes.py`, `src/mission_control/bootstrap/provider_settings.py`
- Tests: `tests/checks/test_fit_agrees_with_compile.py`, `tests/acceptance/test_03_manifest_and_compiler.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## Refusals

Build a refusal from its registered definition, including its reason, remedy and fingerprint. The workflow domain reuses a RefusalFactory for the release.

- Specification: `03-manifest-and-compiler`
- Layer: application
- Paths: `src/mission_control/application/refusals.py`
- Tests: `tests/acceptance/test_03_manifest_and_compiler.py`, `tests/acceptance/test_04_launch.py`
- Verify: `./dev check`, `./dev accept 03-manifest-and-compiler`

## JSON value

The type of a value that travels as JSON, shared by the surface's contracts, the compiler's findings, the record's entries and the provider port

- Specification: `01-architecture`
- Layer: domain
- Paths: `src/mission_control/domain/json_value.py`
- Tests: `tests/tables/operation_registry/`, `tests/tables/compiler/`, `tests/tables/entry_kinds/`
- Verify: `./dev check`

## Run ledger

The run's and the units' rows: decode a scope snapshot, build the decision arguments, and call the run ledger's scoped reads and idempotent writes through the contract's wrappers, with their refusal codes

- Specification: `05-engine`
- Layer: application
- Paths: `src/mission_control/application/engine/run_ledger.py`, `src/mission_control/application/ports/run_ledger_port.py`, `src/mission_control/adapters/postgres/postgres_run_ledger.py`, `src/mission_control/domain/engine/run_codes.py`
- Tests: `tests/acceptance/test_05_engine.py`, `tests/conformance/deep_agents/`
- Verify: `./dev check`, `./dev accept 05-engine`

## Tick

Run one scheduler step over a consistent snapshot and commit its decisions and work list in one transaction; registered as an activity with its failure and retry contract

- Specification: `05-engine`
- Layer: application
- Paths: `src/mission_control/application/engine/tick.py`, `src/mission_control/adapters/temporal/runtime/activities/tick_activity.py`
- Tests: `tests/acceptance/test_05_engine.py`, `tests/checks/test_import_contracts.py`
- Verify: `./dev check`, `./dev accept 05-engine`

## Unit services

The unit side of the run ledger: settle an attempt and claim a hint, as retryable activities whose contract refusals reach the workflow unretried

- Specification: `05-engine`
- Layer: application
- Paths: `src/mission_control/application/engine/unit_services.py`, `src/mission_control/adapters/temporal/runtime/activities/unit_activities.py`
- Tests: `tests/acceptance/test_05_engine.py`, `tests/conformance/deep_agents/`
- Verify: `./dev check`, `./dev accept 05-engine`

## Unit wire

The values that cross Temporal between the run workflow, the unit workflows and their activities, and the derived names of a run's workflow and its search attributes

- Specification: `05-engine`
- Layer: domain
- Paths: `src/mission_control/domain/engine/unit_wire.py`, `src/mission_control/domain/engine/temporal_names.py`
- Tests: `tests/acceptance/test_05_engine.py`, `tests/checks/test_launch_directives.py`
- Verify: `./dev check`, `./dev accept 05-engine`

## Run workflow

The durable run loop: it calls the tick on each hint or timeout, and issues the starts and cancels of the work list the committed tick returned; PostgreSQL decides

- Specification: `05-engine`
- Layer: adapters
- Paths: `src/mission_control/adapters/temporal/runtime/workflows/run_workflow.py`, `src/mission_control/adapters/temporal/runtime/workflows/work_list.py`
- Tests: `tests/acceptance/test_05_engine.py`
- Verify: `./dev check`, `./dev accept 05-engine`

## Worker composition

Build and promote the two pinned Temporal workers, read the routed build of the Worker Deployment, and report the free agent slots from the drives actually running

- Specification: `05-engine`
- Layer: adapters
- Paths: `src/mission_control/adapters/temporal/runtime/worker_composition.py`, `src/mission_control/adapters/temporal/runtime/capacity_reporter.py`, `src/mission_control/adapters/temporal/runtime/deployment.py`
- Tests: `tests/acceptance/test_05_engine.py`
- Verify: `./dev check`, `./dev accept 05-engine`

## Agent unit

The agent unit workflow: one admitted attempt on its pinned version, from its session's preparation to its settlement, with the thin registrations of 06's activities and the session values that cross Temporal

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: adapters
- Paths: `src/mission_control/adapters/temporal/runtime/workflows/agent_unit.py`, `src/mission_control/adapters/temporal/runtime/workflows/child_exchange_workflow.py`, `src/mission_control/adapters/temporal/runtime/activities/drive_session_activity.py`, `src/mission_control/adapters/temporal/runtime/activities/child_exchange_activity.py`, `src/mission_control/domain/engine/session_wire.py`
- Tests: `tests/checks/test_unit_workflow_replay.py`, `tests/conformance/deep_agents/`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`
- Verify: `./dev check`, `./dev accept 06-provider-port-and-deep-agents-adapter`

## Session activities

Prepare, deliver, drive and close one recorded agent session through the provider port, with the five step 2 collaborators of the drive context

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: application
- Paths: `src/mission_control/application/engine/session_activities.py`, `src/mission_control/application/engine/workspace_artifacts.py`, `src/mission_control/application/engine/session_collaborators.py`, `src/mission_control/application/engine/session_window.py`, `src/mission_control/application/engine/child_broker.py`, `src/mission_control/application/engine/cited_handoff.py`, `src/mission_control/application/engine/standard_revisions.py`, `src/mission_control/application/engine/output_edits.py`, `src/mission_control/application/engine/session_definitions.py`
- Tests: `tests/conformance/deep_agents/`, `tests/conformance/providers/test_scripted_submission.py`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`
- Verify: `./dev check`, `./dev accept 06-provider-port-and-deep-agents-adapter`

## Provider port

The provider port: its six facets and twelve methods, its two exceptions, and the work-process values an adapter takes and returns

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: application
- Paths: `src/mission_control/application/ports/provider_port.py`
- Tests: `tests/conformance/deep_agents/`, `tests/conformance/providers/`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`
- Verify: `./dev check`, `./dev accept 06-provider-port-and-deep-agents-adapter`

## Agent configuration

Check the agent stage against provider capabilities, seal its configuration from the lock, and read its instruction sections and ordered hooks at execution.

- Specification: `08-agent-configuration`
- Layer: domain
- Paths: `src/mission_control/domain/agents/agent_configuration.py`, `src/mission_control/domain/agents/subagent_fragments.py`, `src/mission_control/domain/agents/agent_checks.py`, `src/mission_control/domain/agents/candidate_contract.py`, `src/mission_control/domain/agents/candidate_profiles.v1.json`, `src/mission_control/domain/agents/submission_facts.py`, `src/mission_control/domain/agents/hook_rules.py`
- Tests: `tests/tables/agent_configuration/`, `tests/tables/agent_fragments/`, `tests/tables/hook_rules/`, `tests/acceptance/test_08_agent_configuration.py`
- Verify: `./dev check`, `./dev accept 08-agent-configuration`

## Composition stand-in

The stand-in for 11's composition until step 3: the stage's instruction and the provider's defaults, composed from the sealed plan

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: domain
- Paths: `src/mission_control/domain/context/composition_stand_in.py`, `src/mission_control/domain/context/window_rules.py`, `src/mission_control/domain/context/stage_brief.py`
- Tests: `tests/conformance/deep_agents/`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`
- Verify: `./dev check`, `./dev accept 06-provider-port-and-deep-agents-adapter`

## Deep Agents

The Deep Agents adapter builds the graph from pinned packages, prepares the workspace layout, delivers files and inline media, drives the stream, records events and checkpoints, and classifies a resume. It holds the kernel middleware and scripted model.

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: adapters
- Paths: `src/mission_control/adapters/providers/deep_agents/`
- Tests: `tests/conformance/deep_agents/`, `tests/conformance/providers/`, `tests/tables/mapper/`, `tests/tables/scripted_model/`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`
- Verify: `./dev check`, `./dev accept 06-provider-port-and-deep-agents-adapter`

## Conformance

The one provider conformance suite: the checks of a recorded session shared by the real-stack acceptance walk and the isolated package cases

- Specification: `06-provider-port-and-deep-agents-adapter`
- Layer: adapters
- Paths: `src/mission_control/adapters/providers/conformance/`
- Tests: `tests/conformance/deep_agents/`, `tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py`
- Verify: `./dev check`, `./dev accept 06-provider-port-and-deep-agents-adapter`

## Session recorder

Read bounded pages and body slices from the tenantÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢s record. Write one session log: the record sink gathers ordered entries, places each body, and flushes one batch, kept for an identical retry after an uncertain commit; the contract's refusals decoded at the adapter

- Specification: `07-record`
- Layer: application
- Paths: `src/mission_control/application/record/session_recorder.py`, `src/mission_control/application/record/entry_reads.py`, `src/mission_control/application/record/record_stream.py`, `src/mission_control/application/record/entry_batch.py`, `src/mission_control/application/ports/session_recorder_port.py`, `src/mission_control/adapters/postgres/postgres_session_recorder.py`, `src/mission_control/adapters/postgres/postgres_child_broker.py`, `src/mission_control/adapters/postgres/contract_errors.py`
- Tests: `tests/acceptance/test_07_record.py`, `tests/conformance/deep_agents/`, `tests/tables/entry_reads/`
- Verify: `./dev check`, `./dev accept 07-record`

## Knowledge contracts

Resolve installed offers and seal the selected principal, purpose, grant, source queries and result contracts.

- Specification: `23-knowledge-services-seam`
- Layer: domain
- Paths: `src/mission_control/domain/engine/compiler/knowledge_contracts.py`
- Tests: `tests/tables/compiler/test_knowledge_stage.py`
- Verify: `./dev check`

## Map expansion

Expand an admitted collection into keyed scopes, enforce concurrency and stagger, and collect the accepted revisions. Compile a planner's proposed stages against the sealed host before admitting inner work.

- Specification: `12-kinds-of-stage`
- Layer: application
- Paths: `src/mission_control/application/engine/map_expansion.py`, `src/mission_control/application/engine/map_results.py`, `src/mission_control/application/engine/planned_graph.py`, `src/mission_control/domain/engine/compiler/map_contracts.py`, `src/mission_control/domain/engine/scheduler/instances.py`, `src/mission_control/domain/engine/scheduler/map_controller.py`, `src/mission_control/domain/engine/scheduler/stagger.py`
- Tests: `tests/tables/scheduler/test_scheduler_table.py`, `tests/conformance/deep_agents/test_worker_capacity.py`, `tools/fixtures/graph/graph_map_fixture.py`
- Verify: `./dev check`, `python -m pytest tests/tables/scheduler/test_scheduler_table.py tests/conformance/deep_agents/test_worker_capacity.py`

## Operators

Check and execute pinned operator contracts on sealed inputs, enforce limits on script execution, and reuse a recorded result for the same inputs. Send keyed effects to their admitted target, recover ambiguous handoffs by lookup and submit the confirmed receipt to downstream stages.

- Specification: `12-kinds-of-stage`
- Layer: domain
- Paths: `src/mission_control/domain/engine/operators.py`, `src/mission_control/domain/engine/operator_contracts.py`, `src/mission_control/domain/engine/operator_script.py`, `src/mission_control/domain/engine/compiler/operator_rules.py`, `src/mission_control/domain/engine/compiler/effect_contracts.py`, `src/mission_control/domain/engine/compiler/export_targets.py`, `src/mission_control/application/engine/compute_activity.py`, `src/mission_control/adapters/local/idempotent_effects.py`, `src/mission_control/adapters/compute_runner.py`, `src/mission_control/adapters/compute_memory.py`, `src/mission_control/adapters/postgres/postgres_compute_cache.py`, `src/mission_control/adapters/temporal/runtime/activities/compute_registration.py`, `src/mission_control/adapters/temporal/runtime/workflows/compute_unit.py`
- Tests: `tests/tables/operators/test_operators.py`
- Verify: `./dev check`, `python -m pytest tests/tables/operators/test_operators.py`

## Covered launch

Publish an approved workflow configuration, validate a caller against its pinned interface, and settle the parent from the exact callee and attempt. A stopped parent wakes an outstanding callback wait in its callee.

- Specification: `12-kinds-of-stage`
- Layer: application
- Paths: `src/mission_control/application/engine/covered_launch.py`, `src/mission_control/application/workflow/publication.py`, `src/mission_control/domain/engine/compiler/call_contracts.py`, `src/mission_control/adapters/postgres/postgres_covered_calls.py`, `src/mission_control/adapters/temporal/runtime/activities/call_activity.py`, `src/mission_control/adapters/temporal/runtime/workflows/call_unit.py`, `src/mission_control/adapters/temporal/runtime/workflows/callback_wait.py`, `src/mission_control/application/ports/launch_view_port.py`
- Tests: `tests/tables/operators/test_covered_settlement.py`, `tools/fixtures/graph/graph_covered_fixture.py`
- Verify: `./dev check`, `python -m pytest tests/tables/operators/test_covered_settlement.py`

## Loop controller

Resolve each round's exact carry revisions, select the eligible winner under the sealed loop policy, and bind the requested history or selected result for the next reader.

- Specification: `12-kinds-of-stage`
- Layer: domain
- Paths: `src/mission_control/domain/engine/scheduler/loop_controller.py`, `src/mission_control/domain/engine/scheduler/loop_carry.py`, `src/mission_control/domain/engine/compiler/loop_contracts.py`, `src/mission_control/application/engine/loop_plan.py`, `src/mission_control/application/engine/loop_results.py`
- Tests: `tests/tables/scheduler/test_loop_controller.py`, `tools/fixtures/graph/graph_loop_fixture.py`
- Verify: `./dev check`, `python -m pytest tests/tables/scheduler/test_loop_controller.py`

## Task rounds

Freeze a checkpoint's selected revisions at one scheduler position and authorize reads of that round. Validate judge independence and derive the verdict score from findings on the bound subject.

- Specification: `14-human-review-and-holds`
- Layer: application
- Paths: `src/mission_control/application/engine/task_rounds.py`, `src/mission_control/domain/engine/scheduler/review_round.py`, `src/mission_control/domain/engine/compiler/judge_rules.py`, `src/mission_control/domain/engine/review_assessment.py`
- Tests: `tests/tables/scheduler/test_review_assessment.py`, `tools/fixtures/graph/graph_review_proof.py`
- Verify: `./dev check`, `python -m pytest tests/tables/scheduler/test_review_assessment.py`

## Sandbox rules

The sandbox rules check and seal each stage's environment, size, recipe, research workspace and scoped schema workspace. The installation supplies a default recipe. The sandbox provider table requires conformance evidence against the real provider.

- Specification: `10-sandbox-and-environment`
- Layer: domain
- Paths: `src/mission_control/domain/sandbox/sandbox_rules.py`, `src/mission_control/domain/sandbox/sandbox_fragments.py`, `src/mission_control/domain/sandbox/sandbox_checks.py`, `src/mission_control/domain/sandbox/sandbox_configuration.py`, `src/mission_control/domain/sandbox/schema_workspace.py`, `src/mission_control/domain/sandbox/research_workspace.py`, `src/mission_control/domain/sandbox/sandbox_provider_table.py`, `src/mission_control/domain/sandbox/table_data/`, `src/mission_control/domain/agents/secret_names.py`
- Tests: `tests/tables/compiler/`, `tests/tables/agent_configuration/`, `tests/tables/sandbox/`, `tests/conformance/sandbox/`
- Verify: `./dev check`, `uv run python tests/conformance/sandbox/docker_cells.py`

## Sandbox provisioner

Provides, snapshots, restores, stops, resumes, releases and sweeps the sandbox of an attempt, its row written only through `claim_sandbox` and `set_sandbox_state`; Mission Control's own sandbox provider runs it on a Docker Engine, locked with no network, built from its recipe's prepared image.

- Specification: `10-sandbox-and-environment`
- Layer: adapters
- Paths: `src/mission_control/adapters/sandbox/sandbox_provisioner.py`, `src/mission_control/application/ports/sandbox_provisioner_port.py`, `src/mission_control/adapters/sandbox/docker_sandbox.py`, `src/mission_control/adapters/sandbox/docker_cli.py`, `src/mission_control/adapters/sandbox/__init__.py`, `src/mission_control/adapters/postgres/postgres_sandbox_rows.py`
- Tests: `tests/conformance/sandbox/`
- Verify: `uv run python tests/conformance/sandbox/docker_cells.py`, `./dev check`

## Exit rules

The exit's pure decision (A1): a host's name judged before it is resolved, Mission Control's own hosts and private addresses refused before any grant, the granted hosts within the tenant's ceiling, and the headers a keyed request receives over TLS only.

- Specification: `10-sandbox-and-environment`
- Layer: domain
- Paths: `src/mission_control/domain/sandbox/exit_rules.py`
- Tests: `tests/tables/exit_rules/`
- Verify: `./dev check`

## Exit

The proxy every networked sandbox of Mission Control's own reaches out through: whose connection by its address, granted hosts tunnelled unread, a granted key added outside over TLS, each refusal and keyed request an exit event; the installation's exit authority, and the cipher that opens a stored key.

- Specification: `10-sandbox-and-environment`
- Layer: adapters
- Paths: `src/mission_control/adapters/sandbox/exit/`, `src/mission_control/adapters/postgres/postgres_exit.py`
- Tests: `tests/tables/exit_rules/`
- Verify: `./dev check`, `./dev up`

## Exit process

The fifth process, on the login mc_exit, run as the container mc-exit: its start-up checks, its production refusals and the proxy served on MC_EXIT_BIND with a health answer inside the container.

- Specification: `10-sandbox-and-environment`
- Layer: bootstrap
- Paths: `src/mission_control/bootstrap/exit_process.py`
- Tests: `tests/tables/startup/`
- Verify: `./dev check`, `./dev up`

## Langsmith sandbox

The hosted sandbox provider `langsmith`: a client built at each call from the tenant's langsmith_api_key, LangSmith's own access control as the network, its errors turned into codes without their text.

- Specification: `10-sandbox-and-environment`
- Layer: adapters
- Paths: `src/mission_control/adapters/sandbox/langsmith_sandbox.py`
- Tests: none
- Verify: `./dev check`

## Daytona sandbox

The hosted sandbox provider `daytona`, opt-in (Docker is the installation's default, OR-1): Daytona's v2 API with a client built at each call from the tenant's daytona_api_key, the recipe built once as a named image, Daytona's network policy as the network (block_all, allow_domains), its errors turned into codes without their text.

- Specification: `10-sandbox-and-environment`
- Layer: adapters
- Paths: `src/mission_control/adapters/sandbox/daytona_sandbox.py`
- Tests: `tests/conformance/sandbox/daytona_cells.py`
- Verify: `./dev check`
