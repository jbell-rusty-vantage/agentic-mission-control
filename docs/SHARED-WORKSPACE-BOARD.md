# Shared workspace board: letting parallel sessions help each other

**Status:** proposal and experiment design. Nothing here is built or has been run.

**Evidence level:** the cited papers were read as abstracts or summaries. Numbers are preliminary and come from
benchmarks that may not match our stages.

**The question:** when an objective is split into sub-objectives that run in parallel, can one session help another,
for example by noticing before it submits that its finding unblocks or corrects a sibling? Today sessions interact with
the coordinator and the run, not with each other.

## What exists and what is not confirmed

John reports that Mission Control already has a workspace ledger used for knowledge work and software development
work, without scanning, analysis or routing on top of it. This repository's documents mention run ledgers, per-stage
files and findings, and per-run records, but I did not find a document that describes the workspace ledger itself.
**Before building, read the ledger's real contract and write what it holds, who may write and who may read, here.**
The design below assumes only a shared, ordered, readable record, and must be checked against what the ledger does.

Existing constraints that apply regardless (see [OPERATING](OPERATING.md)): an agent's reads have a bound and state
their size (SD-52), history carries references and digests not result bodies (SD-1), and an accepted command is not
proof of delivery ([MISSION-RECORD](MISSION-RECORD.md)).

## Research that bears on it

| Work | Relevance | Link |
| --- | --- | --- |
| ScaleMAS (arXiv 2610.16120) | Agents coordinate only through an append-only shared store of linked messages with publish, search (at most 8 ranked results) and visit. Bounded reads keep each agent's intake fixed as the group grows, and citation counts act as a quality signal. Four agents matched eight ReAct agents on a software benchmark with about half the tokens. Small-model results. | [arXiv](https://arxiv.org/pdf/2610.16120) |
| AgentFugue (arXiv 2605.24486) | Peer agents on one task share concise notes through a hub and selectively read each other's. Abstract only. | [arXiv](https://arxiv.org/html/2605.24486) |
| Towards a Science of Scaling Agent Systems (arXiv 2512.08296) | Independent agents amplified errors about 17 times against one agent, centralized coordination about 4 times. Gains depend on task shape, and sequential tasks got worse. | [arXiv](https://arxiv.org/abs/2512.08296) |
| Putnam 2025 in Rocq (arXiv 2603.20405) | Many subagents retried the same obstacle. Suggests detecting shared failure and stopping early, which a visible board makes possible. | [arXiv](https://arxiv.org/pdf/2603.20405) |
| MULTILOOP (arXiv 2611.15754) | Failure modes include redundant subagents and parallelizing dependent tasks. | [arXiv](https://arxiv.org/pdf/2611.15754) |

Protocols such as A2A are one way for agents to talk to each other. They are not required here. A shared board needs no
agent-to-agent protocol, because sessions read and write a record instead of messaging.

## Proposed design

**Posts.** Each session writes short typed entries to the board: `finding` (with its evidence), `blocked-on` (what it
needs), `finished` (what it produced), `offer` (what it could help with), and `retraction`. An entry cites earlier
entries it builds on. No free-form chat.

**Scan.** Before a session submits, and optionally at set points during work, it makes one bounded read of the board
(a fixed number of ranked entries, size stated) and answers two questions: does anything here unblock another session,
and does anything change my own answer? Reading is cheap. Writing an `offer` is how it volunteers.

**Routing.** An `offer` does not reach the other session directly. The coordinator or a verifier session sees it and
decides: deliver it as added context to the target unit, discard it, or ask for evidence first. Delivery uses the
existing steering operations (`control_add_context`, `control_command` with `tell`), so the receipt, position and
delivery checks already in the record apply.

**Verification.** Because error amplification is the main risk, nothing a session learns from the board counts as an
accepted finding until it passes the same review or merge gate as any other output. Help is a hint, not evidence.

**Stopping duplicated effort.** The coordinator watches for several sessions posting `blocked-on` for the same cause
and stops spawning or reassigns.

## Experiment

Same task, same budget, same models, three arms:

1. coordinator only, as today
2. coordinator plus a read-only board, where sessions can scan but not offer
3. board with offers, routed and verified as above

Run first at small scale (4 to 8 sessions), then at the larger rungs in
[DISTRIBUTED-AGENTIC-REASONING](DISTRIBUTED-AGENTIC-REASONING.md). Choose a task whose sub-objectives truly depend on
each other in places, because on fully independent work the board has nothing to add, and on a strict chain parallelism
itself hurts.

**Measure:** answer quality against reference answers, total cost, wall time, tokens spent on scanning and posting
separately from task tokens, how many offers were made, delivered and used, how many used offers were wrong, duplicated
findings, and sessions stopped early.

**Decide in advance:** the board arm must beat arm 1 on quality or cost without raising the wrong-help rate, or it is not adopted.

## Open questions

- What exactly does the workspace ledger store today, and can it carry typed, cited, ranked entries with a bounded read?
- Who runs the scan, the session itself at submit time or a separate watcher session?
- How should entries expire or be retracted when a session's attempt is retried?
- Should offers across providers be treated the same?

Tracking for this work belongs in the private design tracker named in `AGENTS.md`, not in this repository.
