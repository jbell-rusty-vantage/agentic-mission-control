---
type: Concept
category: surfaces
title: Coordinator authoring and launch
description: How a coordinator checks a workflow, submits its manifest and inputs for human approval, and starts the sealed run.
tags: [mission-control, authoring, coordinator, mcp, implementation]
aliases: [coordinator authoring, mission launch, manifest start, authoring session]
questions:
  - How does a mission go from description to an explicit start?
  - Why is my mission start blocked?
  - How do I compile and submit a Mission Manifest?
updated: 2026-12-02
---

# Coordinator authoring and launch

The [Coordinator](../../GLOSSARY.md) is an API client with authoring capabilities. It
may run in Codex, Claude Code, a dashboard chat or an admitted Deep Agent session; its
conversation with the human is not the execution program and not Temporal history
(`mission-control-general/general-mission-control/SPECIFICATION.md` (deleted 2026-11-01; last at `66185d2e`),
"Coordinator interaction and authoring").

## Specified interaction

1. Establish application, tenant and actor from authenticated context, then select a
   bounded context pack: schemas, available behaviors, templates, capabilities,
   grants and policies ([Context Selection](../../GLOSSARY.md)).
2. Discuss the outcome with the human: goals, success criteria, evidence,
   deliverables, side effects, review needs and ceilings. This is the
   [Interview](../../GLOSSARY.md), the question-asking mode of a bounded, budgeted
   [Authoring Session](../../GLOSSARY.md), used for research, ingestion, content and
   coding missions alike. Its result is recorded as the [Mission Brief](../../GLOSSARY.md), the manifest's `brief` block in the user's words ([mission manifest](mission-manifest.md#the-mission-brief-and-the-purpose-card)).
3. Choose exact templates, profiles, skills, MCP tools, sandbox profiles and
   executors from the admitted catalog; missing capabilities are visible blockers.
4. Create an editable [Draft](../../GLOSSARY.md) with program, objectives, bindings,
   completion contracts and governors.
5. Validate without launching agents or performing domain writes. The
   [Validation Report](../../GLOSSARY.md) is typed: errors with JSON pointers, missing
   capabilities, policy conflicts, cost and capacity warnings, transition impact.
6. Submit a revision proposal, compile deterministically, resolve any required
   authoring review, commit the revision and activate its head with expected-head
   concurrency ([revisions](revisions.md)).
7. Start a run with immutable input and binding manifests. Start is a separate,
   explicit, authorized call; commit does not imply start. Application policy may let
   the coordinator make that call within the human-authorized task.
8. Observe events and artifacts, resolve human tasks through attributed actions,
   issue commands (structural edits create a new proposal), and submit outputs as a
   completion candidate; Mission Control computes acceptance ([completion](completion.md)).

`AuthoringSession@1` records draft ids, participants and attributed decision refs;
raw chat stays in the client's product store. The spec's MCP surface for this flow is
the `mission_*` family (`mission_create`, `mission_validate`, `mission_proposal_create`,
`mission_revision_activate`, `mission_run_start`, `mission_human_task_resolve`, ...).

## Installed launch flow

1. Use the agent's installation profile to check the manifest and retain the resulting lock hash.
2. Call `submit` with the manifest bytes, workflow ID, lock hash and inputs. The Launch gate checks
   the submission and records a sealed run, launch plan and pending approval.
3. Read `show_launch_plan` and `show_approval`. A person calls `approve` with the approval ID,
   answer, configuration hash, plan hash and renderer version displayed for review.
4. After approval, call `start` for the run. If delivery to Temporal failed after the database
   recorded the start, retry with the same request ID. Read the recorded start time with `show_run`.

The installed API, MCP server and CLI expose the same operations. The
[operator guide](../MISSION_CONTROL_LOCAL_API.md#check-approve-and-start-a-workflow) gives the HTTP
fields and installation profile commands. The earlier coordinator facade still provides catalog
discovery, design validation and result reads. Its design validation alone confers no launch authority.
The [Mission Manifest](mission-manifest.md) concept describes the earlier family-specific authoring model.

## Specified only

The earlier family authoring model records the interview's Mission Brief. The specified
`AuthoringSession@1` record, interview budget and context-pack selection remain design work.

# Citations

- [Launch gate](../../src/mission_control/application/launch/launch_gate.py), [operation registry entries](../../src/mission_control/application/launch/launch_operations.py), [acceptance walk](../../tests/acceptance/test_04_launch.py).
- [Coordinator MCP server](../../src/mission_control/interfaces/mcp/coordinator_server.py), [coordinator facade](../../src/mission_control/application/coordinator/coordinator_facade.py).
- [SPEC-05](../specs/archive/fast-track-2026-10/SPEC-05-mission-manifest.md), [ADR-0022](../adr/0022-mission-manifest-yaml-authoring-surface.md), [ADR-0034](../adr/0034-mission-manifest-v1-settled-environment-inheritance-chains-agents-hooks.md).
