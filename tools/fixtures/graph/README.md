# Stage-graph fixture drivers

The drivers that ran the stage-graph campaign's atlas carriers (MCB-101 to MCB-116) against an
installed local stack: they check, submit, approve and start a workflow through the public API,
supply scripted model replies and external targets at declared boundaries, and reopen the outputs
as an independent reader. They are test tooling, not product code; the runtime they exercise is
under `src/mission_control`. How to run a workflow and what each carrier must show:
[the stage-graph runbook](../../../docs/STAGE-GRAPH-RUNS.md).

Run from the repository root with the root on the import path, either
`$env:PYTHONPATH = (Get-Location).Path` then `./.venv/Scripts/python.exe tools/fixtures/graph/<driver>.py`,
or `./.venv/Scripts/python.exe -m tools.fixtures.graph.<driver>`. Imports are absolute
(`tools.fixtures.graph.*`, `tools.dev.*`, `tests.conformance.fixtures.*`).

| Family | Drivers |
| --- | --- |
| Shared provisioning and reads | `provision_catalog_fixture`, `graph_session`, `graph_session_two`, `reopen_graph_handoff` |
| Outputs and transfer (1.1–1.3) | `prove_output_forms`, `prove_output_reads`, `prove_output_head_move`, `standard_answer_fixture`, `typed_candidate`, `graph_activation`, `graph_activation_report` |
| Maps, scopes and calls (2.1) | `graph_map_fixture`, `graph_map_late`, `graph_nested_capacity`, `graph_drive_capacity`, `graph_wide_*`, `graph_stagger_witness`, `graph_scope_fault`, `graph_fragment_fault`, `graph_planned_review_proof`, `graph_echo_publish`, `graph_covered_*` |
| Operators and reducers (2.2) | `graph_operator_*`, `graph_swarm`, `graph_script_limits`, `graph_research_fixture` |
| Loops and review (2.3) | `graph_loop_fixture`, `graph_loop_evidence`, `graph_review_proof` |
| Sessions, steering and providers (3.x) | `graph_steering_fixture`, `graph_child_steering_fixture`, `graph_budget_fixture`, `graph_wait_control`, `graph_provider_cells` |
| External work (4.1) | `graph_effect_receipt` |
| Reviewed publication and fork (4.2, RS-1) | `rs1_delivery` (provision, then arms B, C, unchanged-C; the fork arm awaits the post-review fork point), `rs1_application` (the durable application receiver), `rs1_verify` (independent application and Knowledge Services reads; fork-point audit), `rs1_people` (signed person pages for this installation) |
| Sandbox, secrets and the exit (CP1: MCB-28, 29, 30, FV-D263) | `cp1_sandbox/cp1_proof` (`provision`, `run --arm`, `negatives`; judged against the runner's `expected.json`), `cp1_sandbox/cp1_items` (the runner's scripted byte-oracle models, profiles and manifests over Builder C's seed, named in a `seed-refs.json` like `cp1_sandbox/seed-refs.example.json` (the folder is not `sandbox/`, which `.gitignore` excludes)) |
