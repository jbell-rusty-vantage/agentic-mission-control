# Workflow and run vocabulary

## From composition to a start

1. Find components with [catalog](operations/catalog.md) and check provider capabilities.
   An agent import from a configured source still needs a person to admit the version.
   This admits an MC catalog item. KS evidence admission is a separate decision.
2. [Validate](operations/workflow.md#workflow_validate) checks the draft offline. Compose resolves
   dependencies and checks a lock. Fit checks a stage. A lock is no authority to run.
3. [Submit](operations/launch.md#launch_submit) seals inputs and configuration and returns a plan.
   To inspect an existing submission read `launch_plan` and `launch_approval`. An approval ID selects
   the row. The person answers on the API or confirmation page for the configuration hash, plan hash
   and renderer version. An edit requires fresh review. See [record_approval](../packages/mission-control-db-contract/functions/record_approval.sql).
4. [Start](operations/launch.md#launch_start) is a separate authorized act. A new top-level launch
   normally consumes an approved one-start offer. [Decision SQL](../packages/mission-control-db-contract/internal/decide_launch.sql)
   also handles covered child runs and policy decisions. A person can grant or revoke
   [launch delegation](operations/access.md#access_launch_delegation) on the page. The
   [policy check](../packages/mission-control-db-contract/internal/launch_delegation.sql) requires a scoped
   agent, the same submit actor, a new eligible seal within 24 hours, a pending unanswered offer,
   no run ceiling and no publish export, among other checks. This can authorize uncapped paid starts.
   It lapses the offer and records a policy decision without inventing an answer. It cannot override
   a refusal or revocation. Never assume or grant such permission for a verification walk.

## Approval, run and unit states

| Set | Values |
| --- | --- |
| One-start approval | `pending`, `approved`, `used`, `lapsed`, `revoked` |
| Standing approval | `pending`, `active`, `lapsed`, `revoked` |
| Run status | `pending`, `active`, `paused`, `ended` |
| Run result | `completed`, `failed`, `stopped` |
| Unit status | `blocked`, `ready`, `running`, `paused`, `waiting`, `accepted`, `rejected`, `failed`, `cancelled`, `skipped`, `invalidated` |

[Approval state](../src/mission_control/domain/launch/approval_states.py) uses the deadline even before
a stored row changes. Pending may become approved (standing becomes active), revoked on decline or
revocation, or lapsed. An approved one-start may be used once, expire or be revoked before use.
The [approval table](../packages/mission-control-db-contract/tables/approval.sql) separates these kinds.

[Run](../packages/mission-control-db-contract/tables/run.sql) begins pending. Start binds the sponsor and
activates it. Control may pause and resume work. Only an ended run has a result and acceptance flag.
[Completion](../src/mission_control/domain/engine/scheduler/completion.py) can fail fast or finish
completed with acceptance false, for example when a required export lacks a signed revision.
A confirmed stop ends work with a stopped result. Neither execution nor a command receipt is human acceptance.

[Scheduler state](../src/mission_control/domain/engine/scheduler/state.py) and the
[unit table](../packages/mission-control-db-contract/tables/unit.sql) separate status from wait reason.
Activation can block, release or skip work. Ready work can wait for worker capacity. Temporal
[starts units](../src/mission_control/adapters/temporal/runtime/workflows/work_list.py) on the queue
for their kind. Running work can pause or wait for a decision. Accepted, skipped, cancelled and
invalidated units are settled. Rejected and failed units settle only when no longer held.
[Unit reads](../packages/mission-control-db-contract/reads/run_units.sql) can derive
`awaiting_decision` for a ready unit with no stored wait or a settled attempt awaiting a decision.

## Inspection, recovery and intervention

Use [run reads](operations/run.md) to inspect position, units and waits. Resume a scoped feed from
its cursor or read a subscription snapshot and history. Page entries by position, then reopen a body
by address or an output by exact revision. Cursor replay reads history. Temporal replays workflow
decisions and workers recover sessions. Neither grants permission to repeat a side effect.

Read [control](operations/control.md) before intervening. Follow an addressed command with
`control_command_show`. A receipt is distinct from delivery and settlement. A person can request
durable run stop through `control_stop`. For an uncertain effect, the sponsor may request a probe
with the original key. An inconclusive probe leaves it waiting. Retrying an eligible failed isolated
agent starts a fresh attempt, preserves history and may cost money. Check the exact round or generation
before review, fork choice or workspace handoff. The registry restricts these acts individually.

[KS stages](../src/mission_control/adapters/knowledge/operations.py) depend on configured bindings.
The [candidate dispatcher](../src/mission_control/adapters/knowledge/candidate_dispatcher.py) checks
identity and custody before registration. A mismatched receipt requires reconciliation. A candidate
budget refusal preserves the supplier code. A registration receipt alone cannot prove downstream
admission. Keep the exact revision, source and distinct receipts together.
