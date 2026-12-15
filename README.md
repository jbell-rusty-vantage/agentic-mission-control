# Mission Control

**A durable control plane for multi-agent runs: a manifest is checked, sealed, approved by a person and run on Temporal, and
every agent session is recorded so it can be read back whole.**

Mission Control takes a declarative manifest (a goal, a Stage Graph of stages, the agents and capabilities each stage may
use, and the outputs it promises), compiles it, seals its configuration and plan, and asks a person to approve that exact
plan before it starts. [Temporal](https://temporal.io) schedules and recovers the run; PostgreSQL holds its state; every
output's bytes are in object storage. Each agent runtime plugs in behind one provider port.
[Deep Agents](https://github.com/langchain-ai/deepagents) is the first provider.

Built and maintained by [John Overton Bell](https://github.com/jbell-rusty-vantage).

For the four-clone AI Engineer backend on Claude Code and Codex, start with [the shared cloud procedure](docs/CLOUD.md) and [MC agent instructions](.agents/skills/mc-cloud/SKILL.md). The default quota check needs no vendor keys.

## Where it stands

The code is being rebuilt to its specifications, issue by issue (`MCB-<n>`), on `main`. What is built and proven:

- **The ground and the build protocol** (MCB-2, MCB-6): `./dev setup`, `./dev check` with every enforcer of the
  specification's code organization and a planted violation for each, `./dev accept`, `./dev review`, `./dev gate`, CI.
- **The canon and the generated surfaces** (MCB-1, MCB-3, MCB-4): one operation registry, from which the HTTP API, the MCP
  server and `missionctl` are generated; four processes (API, scheduler, work, ingress) and the installer.
- **Schema 1.0.0 and the local stack** (MCB-5): `./dev up` runs PostgreSQL, Temporal and object storage.
- **The compiler, launch and the engine** (MCB-8 to MCB-12): `workflow_validate`, `workflow_fit`, `workflow_compose` (with its check),
  `launch_submit`, the seal, a person's approval, `launch_start`; the tick, the run and unit workflows, the Deep Agents adapter and the session recorder. Fixtures F0 and
  F1 run to completion on the scripted model.
- **Qualified and released** (MCB-13, MCB-7, MCB-14): crash, recovery and read walks; the Deep Agents cells qualified;
  release `0.1.0` at the gate of step 1 and `0.2.0` at the gate of step 2, where F1 also ran once on a paid vendor model.
- **Codebase context** (MCB-16): the feature map of the spine, `features/spine.md`, written from the registry, the code map
  and the contract; the runners `./dev send`, `watch`, `record` and `evidence`; the operability bench.

Next: step 3, whose specifications MCB-18 writes. The issues and their order are in the specifications repository's
`interviews/specs/issues/README.md`; [docs/HANDOFF.md](docs/HANDOFF.md) says what the last closed issue left.

## Start here

- [docs/BUILD.md](docs/BUILD.md): how the build runs.
- [docs/HANDOFF.md](docs/HANDOFF.md): where the last session stopped.
- [docs/CODE-MAP.md](docs/CODE-MAP.md): every module, its home and its tests (written by `./dev docs`).
- [features/README.md](features/README.md): the feature maps, and how to start the stack, drive a mission and keep its
  evidence.
- [AGENTS.md](AGENTS.md): the rules an agent working here follows, and the directives with what enforces each.

```sh
./dev setup        # once in a clone: the pinned tools and the Git hooks
./dev check        # every enforcer, the planted violations, the tables and the checks
./dev up --seed tests/tables/compiler/fixtures/seed_f0        # the local stack, on the scripted model
./dev send tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"
./dev watch RUN_ID && ./dev evidence RUN_ID                     # follow it; keep its outputs and transcript
./dev accept all   # the acceptance walks of every built specification
```

## Repository history

Git history starts at the clean-slate baseline of 2026-11-06. The code of the earlier programs that the rebuild does not
reach was deleted on 2026-12-02; [docs/REPOSITORY-HISTORY.md](docs/REPOSITORY-HISTORY.md) says how to read it back.
