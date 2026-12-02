# Proposal: Cursor sessions, coding services, and recurring knowledge services

**Review draft — November 30, 2026. No implementation, deployment, automation activation, or GitHub push performed.**

## 1. Decision proposed

Extend Mission Control's existing Cursor lanes and component materialization to support two product services: coding services and knowledge services. Both receive a complete, versioned agent profile, run inspectable multi-turn sessions, and return typed outputs. A successful mission can become a recurring domain service by publishing its workflow profile, graph template, component pins, evaluation criteria, and state policy.

Deliver a standalone direct CLI activator as well. It must run without Mission Control's HTTP server, PostgreSQL, or Temporal, yet use the same profile resolution and materialization logic. Managed missions continue through Mission Control. The standalone tool is an execution client and experiment surface, not a competing mission scheduler.

Preserve three separations:

- **Agent profile:** what the agent receives and is allowed to do.
- **Agent session:** a particular conversation, workspace, context window, and sequence of turns.
- **Recurring service:** a versioned workflow plus trigger, retained knowledge, freshness policy, budgets, and publication criteria.

Then compose them explicitly. A schedule does not itself preserve a conversation; a conversation does not itself make a reliable service.

## 2. Repository alignment and limits of this review

The literal shorthand `agentic-mission/m-control` returned 404. The connected account contains **jbell-rusty-vantage/agentic-mission-control**, which is the repository inspected for this draft.

Baseline: main commit **c91b7c2e034b1e8741d0fbff14a612d93e23ed2c**. All code references below refer to that snapshot.

The November 29 build direction supersedes the older provider program documents. The current canon says:

- An **agent profile** contains instruction parts, components, model policy, subagents, and approval policy, without naming the provider.
- A **workflow profile** supplies profiles per role, output contracts, transfer defaults, checks, guidance, and publication policy.
- Every workflow is a **Stage Graph**. Goal-directed behavior is a preset of a loop stage; a goal-directed workflow is shorthand for a one-stage graph.
- A **session spec** is the provider-native output of materialization, accompanied by a placement record.
- Subagents have a common declaration that each lane projects to its native representation.

These meanings govern this proposal. Older references to separate GoalDirected workflow roots are migration evidence, not the target architecture.

| Existing location | Observed implementation | Proposed treatment |
| --- | --- | --- |
| `domain/agentic_components/contracts.py` | Component kinds, version/digest coordinates, compatibility, readiness, secret references | Reuse; do not introduce a prompt-only parallel registry |
| `domain/agentic_components/projection.py` | ResolvedCapability, HostProjection, ProjectionReport, send options | Extend admission and read-back where needed; preserve unsupported/degraded/unqualified distinctions |
| `application/agentic_components/` | Projection, placement, materialization, layering | Shared compilation path for managed and direct execution |
| `adapters/cursor/local.py`, `bridge.py` | Python SDK bridge, workspace lease, resume options, dispatch reconciliation | Upgrade through qualification; retain existing boundaries |
| `adapters/cursor/cloud.py`, `cloud_api.py` | Cloud API lane and remote-session machinery | Retain durable session and dispatch ownership; verify current API behavior |
| `adapters/cursor/describe.py` | SDK/bridge pin 1.0.37; both lanes qualified=False | Refresh evidence per feature and runtime, not by blanket version bump |
| `interfaces/cli/main.py` | missionctl is an authenticated client, not a lifecycle owner | Keep managed CLI semantics; give standalone execution its own entry point |
| `.agents/skills/coding-cli-jobs/scripts/adapters/cursor.py` | Existing argument builder using stream-json, trust, force, sandbox, resume | Reuse as migration evidence; do not silently apply those flags to grok |

The governing build specifications are referenced by `docs/BUILD.md` in an external BellLabs workspace. They were not present in the repository tree inspected. Thus this is a source-aligned architectural proposal, not a claim of complete conformance with those external specifications. Before implementation, map it to the active build issues and relevant specification sections.

Your explicit branch-after-approval instruction governs this proposal delivery even though the repository's normal build workflow uses main. No remote branch was created.

## 3. Current provider evidence

Vendor documentation was checked on November 30. Some cursor.com URLs redirect to docs.grok.com. Preserve exact package names and surface distinctions.

| Surface | Verified finding | Design consequence |
| --- | --- | --- |
| Harness SDK [S1] | `@cursor/sdk` exposes local/cloud agents, multiple sends and resume; package and CURSOR_API_KEY names remain | Primary programmable harness route |
| SDK release notes [S2] | Retrieved release index includes 1.5.0, newer than the repository's 1.0.37 pin | Qualify a current exact release; do not label the existing pin current |
| Native subagents [S3] | Project declarations support editor, legacy CLI, and cloud; subagents can resume by returned ID | Conversation cycles are documented, but adapter recovery still needs proof |
| Deployable Agent SDK [S4, S5] | `@grok/agent-sdk` is a different surface; child-local skills/tools/hooks directories are ignored | Use full peer agents when specialists need independent component profiles |
| BYOK [S6] | Anthropic keys are supported; provider billing is separate; documented OpenAI coverage is narrower | Do not assume every preferred model or runtime is covered |
| Automations [S7] | Scheduled/event-triggered Cloud Agents with optional persistent memories | Candidate trigger/hosting surface, not the authoritative research record |
| Hooks [S8] | Cloud command hooks work, but coverage differs; HTTP MCP output can be redacted and early read-only turns lack hooks | Hooks supplement enforcement and recording; they cannot guarantee universal capture |
| Skills [S9] | Skills are versioned packages with instructions, scripts and references | Preserve actual packages and dependencies |
| Current terminal [S10] | `grok` uses `streaming-json` and named resumable sessions | Separate CLI driver from legacy Cursor arguments |
| Agent SDK CLI [S11] | Local and hosted command sets differ; hosted continuation uses session commands | Do not invent `agent-sdk run --prod` support |

**BYOK is the first qualification gate.** A Cursor API credential authenticates to the harness; an Anthropic API key pays for provider inference. These are separate credentials. Placing ANTHROPIC_API_KEY in a cloud shell does not demonstrate that the harness uses it.

The inspected documentation does not establish a complete account-specific path from your editor's Claude key to each of SDK-local, SDK-cloud, legacy CLI, current terminal, and Automations. Test those independently with one bounded prompt each. Record selected model, observed route where available, provider charge, harness charge, account context, and explicit failures. Never silently substitute Grok or another model when a required Claude route is unavailable. A zero Cursor charge alone does not prove free inference or BYOK routing.

No live authenticated provider calls were made for this proposal.

## 4. Full agent component contract

The following is a proposed authoring checklist, not a new accepted schema. Reconcile field names with the canon before implementing.

| Contract area | Required information |
| --- | --- |
| Identity and provenance | Profile revision, source, component versions and digests, compilation receipt |
| Instructions | Role, objectives, repository guidance, scoped rules, precedence and conflict policy |
| Skills | Exact skill pins; complete SKILL.md packages, scripts, references, dependency/runtime requirements, discovery and invocation policy |
| Plugins | Plugin pins and resolved member list; no unrecorded expansion |
| MCP | Server definitions, transport, tool/schema pins, allowed tools, credential references, readiness checks |
| Scripts and hooks | Script bytes/digests, interpreter, event bindings, timeout, failure policy, supported runtime coverage |
| Subagents | Roster, role, description, model policy, component profile, context policy, conversation mode, concurrency and depth limits |
| Model route | Requested model, effort/settings where supported, credential binding, billing route, allowed fallback policy |
| Environment | Runtime and SDK pins, OS, repository and base SHA, workspace lease, toolchain, dependencies, network/filesystem policy |
| Context | Input references, retrieval sources, context budget, memory access, compact/relay policy |
| Outputs and acceptance | Typed artifact contract, criteria, independent checks, publication authority |
| Operations | Time/cost/turn limits, cancellation, recovery, telemetry, retention and redaction |

Compilation yields the **session spec** plus a receipt for every requested component: resolved, placed, discovered, exercised where relevant, unsupported, degraded, or unqualified. A required component that cannot be honored blocks launch. An optional omission must appear in the preview and final receipt.

Do not turn skills into a list of names or a pasted mega-prompt. Materialize their complete packages. Separate “discoverable” from “invoked”: discovery alone is not evidence that a required procedure ran.

Projection is runtime-specific. The harness SDK supports file-based hooks, inline MCP and subagents; local settings sources must be deliberate. Cloud configuration cannot be inferred from a developer's home folder. Re-supply ephemeral options on resume and validate materialized digests before another turn. [S1]

Use existing repository layering: preserve AGENTS.md, merge governed project configuration, isolate generated files, and restore only files owned by materialization. Concurrent experiments must not overwrite each other's configuration.

A profile change creates a new immutable revision. Apply it at a turn boundary with an explicit receipt; use a new session generation if the provider cannot safely reload that component.

## 5. Coding and knowledge services

| | Coding services | Knowledge services |
| --- | --- | --- |
| Primary package | SDLC instructions, repo conventions, planning, implementation, review, validation | Domain expertise, search, retrieval, extraction, transformation, ingestion |
| Typical skills | Diagnose, implement, test, review, migration, documentation | Source discovery, evidence extraction, contradiction review, synthesis, curriculum update |
| Tools | Git, build/test commands, dependency docs, browser tests, issue context | Search APIs, domain sources, document parsing, knowledge retrieval and write gateways |
| Output | Patch, affected files, validation results, unresolved risks, proposed PR description | Attributed assertions, source/version/time, uncertainty, synthesis, proposed knowledge revisions |
| Acceptance | Explicit criteria plus actual checks on the exact candidate | Evidence and schema checks plus knowledge admission |
| Publication | Separate authority for push, merge, deploy | Separate authority for promoting claims and publishing lessons |

Both share the same agent profile and session machinery. Keep product-specific behavior in profiles, components, and application services. The generic runtime should not embed educational or biotech source rules.

**Mixed example:** a library release changes an API used in a lesson. Knowledge work identifies the documented change and affected concepts. Coding work updates the runnable example in an isolated workspace. A verifier executes it against the pinned library version. Publication links the lesson revision, evidence, tested code, and exact dependency versions. A failed coding check blocks publication of the example even if the explanatory text is accepted.

## 6. Multi-turn specialists

Provide two explicit delegation modes.

**Native subagent:** for a specialist scoped to its parent session and compatible with the provider's inherited tools. Persist the provider child ID, parent/session address, role, profile revision, invocation ordinal, latest outcome, and supported resume scope. A second instruction addresses that same child rather than creating an unrelated invocation. Native resume is documented; parent/process restart and cloud survival need separate tests. [S3]

**Managed child session:** for a specialist needing its own skills, tools, workspace, lifetime, or recoverable conversation. Its caller uses proposed orchestration operations equivalent to open, send, inspect, wait, cancel, and resume. These are conceptual service operations, not claimed Cursor API methods. Expose them through a governed MCP service if a parent model needs to call them.

Default the recurring domain specialists to managed children when their state must survive the parent. Use native children for bounded work where their inheritance and recovery guarantees suffice.

Each message carries a stable identity, sender/recipient, causal reply reference, profile revision and payload digest. Persist before dispatch. One writer sends turns to a given session; concurrent requests queue. The parent receives both an actionable summary and artifact references, and can challenge findings or send new evidence across multiple cycles.

Fallback is explicit: if native child state cannot be resumed, create a replacement generation with a recorded context transfer. Never label that full native continuation. Do not invent a universal SDK call for resuming an internal Task child.

The deployable Agent SDK's inherited child surface cannot meet arbitrary independent child-component contracts. Its own documentation recommends full agents for independently useful specialists. Treat that as a real boundary, not a reason to discard component requirements. [S5]

## 7. Graph composition and recurring service promotion

For the requested swarm, use a Stage Graph whose agent work stages use goal-directed loop presets. Keep non-agent wait, operator, and checkpoint stages available; they do not require artificial agent sessions.

Example graph:

1. Detect source/version changes and seal a worklist.
2. Fan out domain research loop stages, each with its own session and acceptance criteria.
3. Evaluate evidence and resolve conflicting findings.
4. Run coding loop stages for affected examples or libraries.
5. Validate runnable examples and assemble the educational revision.
6. Publish through the declared acceptance and publication policy.

A loop may require multiple turns, specialist exchanges, or session generations. The stage is not synonymous with one process or one provider prompt. Convergence consumes exact accepted output revisions. Late arrivals cannot silently rewrite a sealed downstream input.

Promote a successful mission into a service only after capturing:

- Graph template and workflow profile revisions.
- Agent and component pins for each role.
- Required source coverage, freshness targets, change-detection rules.
- Output schemas and evaluation criteria.
- Retrieval state, accepted knowledge revisions and unresolved questions.
- Trigger, timezone, overlap/missed-run policy, budgets and disable controls.
- Publication target, authority and rollback policy.
- Evidence that the first repeat run behaves correctly.

Default recurring runs to fresh sessions grounded in accepted knowledge and prior run summaries. Reuse a conversation for an ongoing investigation when useful; do not accumulate every weekly run into an unlimited transcript.

For software education, track dependency version, documentation version, release date, retrieval time, affected lesson IDs, tested runtime, and compatibility bounds. Distinguish a newly announced feature from one verified in the runnable lesson environment.

## 8. Fuse Cursor Automations with Mission Control

Offer two explicit modes:

**Managed service — recommended production path.** Temporal owns recurrence, stage scheduling and durable mission progress. Cursor is an execution lane. Cursor Automations can contribute external notices or launch requests through an authenticated intake, with a stable trigger ID and deduplication. They do not separately schedule the same mission.

**Provider-hosted experiment.** Cursor Automations or a deployable Agent SDK project owns an intentionally isolated scheduled job. It publishes a result envelope into the knowledge service. Mission Control may observe/import the receipt but does not pretend it scheduled or controlled that execution. Record the different recovery and enforcement coverage.

This uses Cursor's cloud interfaces and hosting without creating two authorities for one run. Decide the mode at service creation; show it in inspection.

Automation memories may hold hints and summaries. Authoritative claims, source versions, accepted revisions, and publication receipts remain in the knowledge service. [S7] Updating a prompt or memory is not equivalent to revalidating an educational module.

## 9. Standalone direct CLI module

Proposed working name: **mc-cursor**. This name and syntax are proposal-only, not installed commands or canon additions.

The implementation belongs in the repository's existing distribution, with a standalone console entry point and lazy optional provider dependencies. Reuse profile loading, component resolution, projection, receipts and provider drivers. A small TypeScript sidecar is an option if current SDK capability requires it; do not rewrite the Python runtime merely to use the TypeScript API.

Proposed interface:

```text
mc-cursor doctor --runtime sdk-local
mc-cursor plan --profile profiles/coding.json --workspace ./repo
mc-cursor run --profile profiles/coding.json --workspace ./repo --task-file task.md
mc-cursor send --session SESSION --message-file followup.md
mc-cursor inspect --session SESSION
mc-cursor resume --session SESSION
mc-cursor cancel --session SESSION
mc-cursor export --session SESSION --output ./receipt.json
```

Driver choices: sdk-local, sdk-cloud, legacy Cursor CLI, and current grok CLI. Each has its own capability declaration and exact executable/package version. Do not normalize unsupported controls into false success.

The first release supports sdk-local plus one explicitly qualified native CLI driver. Add sdk-cloud using the existing cloud adapter boundary. Current-terminal support is a distinct projection and protocol task.

The latest terminal documentation gives this native pattern [S10]:

```sh
grok -p "Inspect this repository and report the failing test cause" --output-format streaming-json
grok --resume SESSION_ID -p "Now examine the related regression"
```

These illustrate vendor invocation only. The proposed module first materializes the profile, applies declared permissions, validates dependencies, and records state. It does not add unconditional auto-approval flags.

Direct mode uses durable local session records and the provider's supported checkpoint store. It has no hidden PostgreSQL or Temporal dependency. A process crash requires explicit resume/reconciliation unless a supervisor is running. Cloud continuation follows the provider's lifetime. This is intentionally less infrastructure than a managed mission, and its receipts state that difference.

Emit machine events on stdout and diagnostics on stderr. Accept prompt files/stdin without shell interpolation. Capture real provider status separately from output-contract acceptance. Session records include workspace, driver/version, profile digest, native IDs, dispatch journal, observed offset, artifact references and usage.

Experiments vary model, skills, hooks, MCP tools or context policy independently. Record the resolved profile and task/input revisions with outcomes, duration and cost. Never compare runs whose effective components are unknown.

## 10. Durability, fault tolerance and observability

Temporal orchestrates deterministic progression. Provider I/O and session driving occur in activities; durable state and immutable artifacts remain outside worker memory.

| Failure or boundary | Required behavior |
| --- | --- |
| Worker dies after request dispatch | Reconcile against provider/run identity before sending again; unknown becomes in-doubt |
| Stream disconnects | Reattach using persisted cursor where supported; deduplicate frames |
| Stream expires | Read terminal provider state and retain a visible observation gap |
| Local host disappears | Restore only from available checkpoint/workspace records; otherwise relay to a new generation |
| Rate limit or capacity denial | Persist wait/backoff, respect provider retry guidance and shared budgets |
| Concurrent send | Queue under session ownership; no competing writers |
| Cancellation | Stop new work, request provider cancellation, settle uncertain effects and cost |
| Subagent failure | Keep child outcome and artifacts; retry/replace within explicit policy |
| Context limit | Compact or relay under the declared mode, preserving provenance and required context |
| Output exists but fails checks | Preserve candidate; request repair or fail acceptance |
| Duplicate schedule/webhook | Deduplicate before paid execution |
| Graph fan-out completes unevenly | Apply declared join/selection policy; transfer only sealed accepted revisions |

Do not promise exactly-once external side effects from retries alone. Side-effecting tools need stable operation keys and a receiving service that deduplicates or reconciles them.

Keep three independent evidence streams: provider frames, hook observations, and tool-service receipts. Record launch, materialization, turn dispatch, child calls, tool requests, artifacts, acceptance, cancellation and usage settlement with causal identities. Mark fields unavailable when a provider does not expose them.

Cloud HTTP MCP generic hooks can deny calls but have restricted visibility; early read-only turns may bypass hook execution. Therefore enforce knowledge writes and publication at the receiving service too. A loopback callback used by the local lane is not reachable from an arbitrary cloud VM. [S8]

Observability should expose an agent tree, conversation cycles, component receipts, graph progress, waits, source coverage, output revisions and cost. Record tool outcomes rather than claiming access to hidden reasoning.

## 11. Delivery sequence and acceptance

| Increment | Concrete result | Acceptance evidence |
| --- | --- | --- |
| 1. Compatibility investigation | Exact runtime matrix, BYOK route results, selected SDK pin | Bounded model calls and component discovery per selected surface |
| 2. Shared profile compilation | Full component plan and session spec receipts | Missing required skill/hook/tool blocks; profile collisions are visible |
| 3. Direct launcher | Standalone run/send/resume/inspect/cancel/export | Runs with MC services absent; multi-turn state survives process restart |
| 4. Managed Cursor integration | Existing lanes updated through current build contracts | Real Temporal/PostgreSQL run, restart reconciliation, no duplicate paid turn |
| 5. Specialist conversations | Native and managed child modes | Parent delegates, challenges, resumes child, receives revised artifact; inherited limits enforced |
| 6. Coding/knowledge composition | Mixed library-to-lesson graph | Attributed change produces tested code and a linked educational revision |
| 7. Recurring service | Versioned template/profile plus one schedule owner | Duplicate trigger, overlap, missed run, budget and publication checks |

Failure drills must include a send acknowledged just before worker death, failed hook service, missing skill dependency, child ID loss, stream expiry, duplicate trigger, cancelled cloud run, and a provider “success” whose output fails acceptance.

Keep implementation, offline testing, integration and live qualification separate. The existing lanes' qualified=False stays until the relevant live evidence exists. Do not restore obsolete tests solely because old documentation mentions them; add the acceptance evidence required by the active build.

Before a branch push, the review package should contain this proposal, its source/capability matrix and the agreed implementation slices. Proposed branch: `proposal/cursor-session-services`. The approval requested is for pushing the proposal, not for deploying or activating recurring paid work.

## 12. Sources and repository anchors

Vendor sources, retrieved November 30, 2026:

- **S1:** [Harness TypeScript SDK](https://docs.grok.com/build/agents-window/sdk/typescript).
- **S2:** [SDK release notes](https://cursor.com/docs/release-notes/sdk). Retrieved index includes 1.5.0; confirm exact registry version and release provenance when pinning.
- **S3:** [Agents Window subagents](https://docs.grok.com/build/agents-window/subagents).
- **S4:** [Deployable Agent SDK](https://docs.grok.com/build/agents-window/agent-sdk).
- **S5:** [Agent SDK subagents](https://cursor.com/docs/agent-sdk/reference/subagents).
- **S6:** [Bring your own API key](https://docs.grok.com/build/agents-window/help/models-and-usage/api-keys).
- **S7:** [Automations](https://docs.grok.com/build/agents-window/cloud-agent/automations) and [automation help](https://prod.cursor.com/help/ai-features/automations).
- **S8:** [Agents Window hooks](https://docs.grok.com/build/agents-window/hooks).
- **S9:** [Agent skills](https://docs.grok.com/build/agents-window/skills).
- **S10:** [Current terminal headless scripting](https://docs.grok.com/build/cli/headless-scripting).
- **S11:** [Deployable Agent SDK CLI](https://docs.grok.com/build/agents-window/agent-sdk/reference/cli).

Repository anchors at the inspected commit:

- [Build direction](https://github.com/jbell-rusty-vantage/agentic-mission-control/blob/c91b7c2e034b1e8741d0fbff14a612d93e23ed2c/docs/BUILD.md).
- [Canonical vocabulary](https://github.com/jbell-rusty-vantage/agentic-mission-control/blob/c91b7c2e034b1e8741d0fbff14a612d93e23ed2c/canon/glossary.yaml).
- [Component contracts](https://github.com/jbell-rusty-vantage/agentic-mission-control/blob/c91b7c2e034b1e8741d0fbff14a612d93e23ed2c/src/mission_control/domain/agentic_components/contracts.py).
- [Projection contract](https://github.com/jbell-rusty-vantage/agentic-mission-control/blob/c91b7c2e034b1e8741d0fbff14a612d93e23ed2c/src/mission_control/domain/agentic_components/projection.py).
- [Cursor adapter](https://github.com/jbell-rusty-vantage/agentic-mission-control/tree/c91b7c2e034b1e8741d0fbff14a612d93e23ed2c/src/mission_control/adapters/cursor).
- [Existing direct CLI argument builder](https://github.com/jbell-rusty-vantage/agentic-mission-control/blob/c91b7c2e034b1e8741d0fbff14a612d93e23ed2c/.agents/skills/coding-cli-jobs/scripts/adapters/cursor.py).

**Review status:** current documentation and selected repository contracts/code inspected; no live BYOK verification, runtime qualification, code implementation, deployment or branch push. External build specification alignment remains a pre-implementation requirement.
