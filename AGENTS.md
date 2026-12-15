# Mission Control

For the isolated AI Engineer backend on Claude Code or Codex, open [mc-cloud](.agents/skills/mc-cloud/SKILL.md) and [the runbook](docs/CLOUD.md) first. From a multi-repository parent, explicitly read each checkout's guide. Only the fixed, free verification walk uses a synthetic test reviewer. Stop a user launch at the human approval boundary.

Use [private GitHub Issues](https://github.com/jbell-rusty-vantage/belllabs-design/issues) for internal work. All planning, triage, review and wayfinding skills use the [configured tracker and labels](docs/agents/issue-tracker.md). Keep this target when running setup. Never infer it from the implementation remote. See the [workspace alias register](../../belllabs-design/TRACKER.md).

For the local clarity refactor use `.scratch/operation-domains/plan/NEXT-SESSION.md` and current STATE. [Shared sprint index](../../belllabs-design/platform/sprints/UNITS.md) · [Output evidence](../../belllabs-design/platform/sprints/OUTPUTS.md). Keep each operation traceable from user action to decision, effect, receipt and proof. Use the [shared goals](../../belllabs-design/platform/sprints/README.md) to resolve reversible gaps. Reserve real deep missions for F01–02.

People build, approve and steer durable workflows. Preserve each attempt, decision and effect so Education and Biotech can reuse the same controls. Temporal schedules work. Deep Agents is the first provider.

- Find a feature in [the map](features/README.md), a module in [the code map](docs/CODE-MAP.md), or a rule with `./dev why <id>`. For issue work use `./dev context MCB-<n>` and [BUILD](docs/BUILD.md). Owner answers precede specs and code.
- [Workflow authoring](docs/STAGE-GRAPH-RUNS.md) · [style](docs/CODE-STYLE.md) · [operations and generated directives](docs/OPERATING.md#directives). In BellLabs see [the client and release plan](../../belllabs-design/platform/mission-control/BUILD.md).
- Preserve dirty work on main. Use named planes read-only by default. Never access aieng-graph. Keep secrets in the tenant store. Changes to data, deployment and paid work follow [the operating limits](docs/OPERATING.md#boundaries-and-invariants-rule--what-enforces-it) and owner approvals.
- Run `./dev check`. Distinguish tested, integrated and qualified results. A local proof establishes no deployment.
