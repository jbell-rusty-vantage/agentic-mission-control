# Mission Control

## What it is and the plan in force

People build, approve and steer durable workflows. Preserve each attempt, decision and effect so Education and Biotech can reuse the same controls. Temporal schedules work. Deep Agents is the first provider.

Start with completed [Design issues](https://github.com/jbell-rusty-vantage/belllabs-design/issues) and pushed runtime evidence. The [December 12 snapshot](../../belllabs-design/platform/mission-control/CURRENT-PLAN.md) predates later commits. Use the [operations plan](../../belllabs-design/platform/mission-control/operation-domains/plan/README.md) for scope and [evidence guide](docs/OPERATING.md#operation-refactor-evidence) for U17–U23. Confirm ownership and open acceptance work before selecting a next unit.
[Shared sprint index](../../belllabs-design/platform/sprints/UNITS.md) · [Output evidence](../../belllabs-design/platform/sprints/OUTPUTS.md). Keep each operation traceable from user action to decision, effect, receipt and proof. Use the [shared goals](../../belllabs-design/platform/sprints/README.md) to resolve reversible gaps. Reserve real deep missions for F01–02.

## Run

From this checkout use `./dev.ps1` in PowerShell for `./dev`. Status and the exact help forms below need only Python 3.12+. Checks require a prepared environment. A bare clone lacks hooks and dependencies. Never install or start a stack during an offline walk.

| Task | Offline command | Boundary |
|---|---|---|
| Up | `./dev up --help` | Startup requires an isolated stack and seed. Never restart a shared stack. |
| Run | `./dev send --help` and `./dev watch --help` | Sending submits work and can approve and start it under the owner profile. With `--no-approve` it still submits but stops at pending approval without approving or starting. Neither form is a preview. |
| Check | `./dev check` | Local enforcers and tests. Blocked without hooks and dependencies. Distinguish tested, integrated, qualified and released. |
| Status | `./dev status` | Checkout stack and health only. This cannot establish the state of a separate research deployment. |
| Stop | `./dev down --help` | Stop only your own isolated stack. |

## Database and stack

The [BellLabs register](../../_local-launchers/DATABASES.md) and [research launcher](../../_local-launchers/research-mc.ps1) identify the active MC stack. The [operating guide](docs/OPERATING.md) separates its catalog from the canonical AI Engineer store and ingested corpus. Resolve the authorized data binding before launch. Never point the newer MC runtime at the canonical database.

## Find

Use the [operation index](features/operations.md) for every service, caller, surface and declared SQL dependency, [registry chapters](docs/operations/README.md) for fields and refusals, [feature map](features/README.md) for the core journey and [code map](docs/CODE-MAP.md) for modules. The [launch contract](docs/operations/launch.md#launch_approve) reserves approval for a person via API or page. The approval ID selects the record. Verify the configuration hash, plan hash and renderer version. An edited plan requires a new review. A scoped launch policy can authorize a start without an answer. Never infer that permission or change it to unblock work.

Read [environment and releases](docs/ENVIRONMENT.md) before selecting a target. Checkout health, a startup version range and a server's observed contract answer different questions. See [vocabulary](docs/VOCABULARY.md) for approval, retry, stop and completion. A completed run can be unaccepted.

## Read

[Workflow authoring](docs/STAGE-GRAPH-RUNS.md) · [style](docs/CODE-STYLE.md) · [operations and generated directives](docs/OPERATING.md#directives). In BellLabs see [the client and release plan](../../belllabs-design/platform/mission-control/BUILD.md).

For the isolated AI Engineer backend on Claude Code or Codex, open [mc-cloud](.agents/skills/mc-cloud/SKILL.md) and [the runbook](docs/CLOUD.md) first. From a multi-repository parent, explicitly read each checkout's guide. Only the fixed, free verification walk uses a synthetic test reviewer. Stop a user launch at the human approval boundary.

## Neighbours

In BellLabs, platform/agent-knowledge-services owns evidence admission, aiengineer/agent-engineer-db-contract pins the aggregate, and platform/mission-control-web owns the client. Check the [build guide](docs/BUILD.md) for local evidence requirements.

## Rules

Use [private GitHub Issues](https://github.com/jbell-rusty-vantage/belllabs-design/issues) for internal work. All planning, triage, review and wayfinding skills use the [configured tracker and labels](docs/agents/issue-tracker.md). Keep this target when running setup. Never infer it from the implementation remote. See the [workspace alias register](../../belllabs-design/TRACKER.md).

Preserve dirty work on main. Use named planes read-only by default. Never access aieng-graph. Keep secrets in the tenant store. Changes to data, deployment and paid work follow [the operating limits](docs/OPERATING.md#boundaries-and-invariants-rule--what-enforces-it) and owner approvals.

## History

[Handoff](docs/HANDOFF.md), [provenance](docs/provenance.md), [repository history](docs/REPOSITORY-HISTORY.md) and local scratch bundles describe earlier work. A saved walk applies only to its recorded revision.
