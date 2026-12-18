# Distributed agentic reasoning: research and a plan for large parallel runs

**Status:** proposal and reading list. Nothing here is implemented or has been run. A launch of the large run described
below is paid work and needs the owner's approval under [the operating limits](OPERATING.md#boundaries-and-invariants-rule--what-enforces-it).

**Evidence level:** the papers were read as abstracts or tool-generated summaries, not in full. Treat each number as
preliminary until someone reads the paper. Several results are from small or specific benchmarks and may not carry to
our stages.

**Why this document exists:** distributed reasoning and parallel execution are central to Mission Control and to the
Biotech application, and they deserve the same research support as [context compaction](CONTEXT-COMPACTION.md). The
question is not only whether many agents can reason together. It is how to spend parallelism where it helps, avoid it
where it hurts, and see the difference in a run.

## What the research says

| Work | Finding | Link |
| --- | --- | --- |
| Towards a Science of Scaling Agent Systems (arXiv 2512.08296) | 260 configurations across six benchmarks, five coordination setups and three model families, with tools, prompts and compute held fixed. Multi-agent coordination helped only when it fit the task: tasks that split into parallel parts gained (one finance task by up to about 81% under centralized coordination, web browsing only about 9%), and a sequential planning task got worse under every multi-agent design (roughly 39% to 70% lower). When the single-agent baseline was already above about 45%, more agents gave little or negative return. Measured error growth against one agent was about 17x for independent agents, 8x decentralized, 5x hybrid and 4x centralized, so centralized verification contained errors best. A rule using the 45% threshold picked the best architecture for about 87% of held-out configurations, within known task types. | [arXiv](https://arxiv.org/abs/2512.08296) |
| ScaleMAS, substrate-centric coordination (arXiv 2610.16120) | Agents coordinate only through a shared append-only store of linked messages with publish, search (at most 8 ranked results) and visit. No roles and no direct messages. Reads are bounded, so each agent's intake stays fixed as the group grows. Reported scaling up to 128 agents, tolerance of a permanently failing agent, and at matched compute better results than debate, coordinator-based and blackboard baselines. Four agents matched eight ReAct agents on a software benchmark with about half the tokens. Small-model results; check before generalizing. | [arXiv](https://arxiv.org/pdf/2610.16120) |
| Drop the Hierarchy and Roles (arXiv 2603.28990) | 25,000 tasks, 8 models, 4 to 256 agents, 8 protocols. A minimal-structure sequential protocol beat centralized coordination by 14%, and quality scaled sub-linearly up to 256 agents with no measurable loss. Stronger models self-organized well. Weaker models still benefited from rigid structure. Open models reached about 95% of closed-model quality at about 24 times lower cost. | [arXiv](https://arxiv.org/abs/2603.28990) |
| AgentFugue (arXiv 2605.24486) | Peer agents on the same long-horizon task, with a shared hub that records concise notes on what each agent established, tried or ruled out, and lets each selectively read the others' notes. Abstract only. | [arXiv](https://arxiv.org/html/2605.24486) |
| Reinforcement Learning for LLM-based Multi-Agent Systems through Orchestration Traces (arXiv 2605.02801) | Survey that describes orchestration traces, a temporal graph of what an orchestrator decided, as a unit for audit. Reports a swarm product scaling to 100 subagents and 1,500 coordinated steps in one version and 300 and 4,000 in the next. | [arXiv](https://arxiv.org/pdf/2605.02801) |
| MULTILOOP (arXiv 2611.15754) | Lists orchestration failures: parallelizing subtasks that depend on each other, overly broad prompts to subagents, redundant subagents, over-parallelizing, and verification loops. Abstract only. | [arXiv](https://arxiv.org/pdf/2611.15754) |
| Model or Harness? failure taxonomy (arXiv 2607.28802) | Includes a case where an orchestrator split a dependency chain into parallel subtasks and the shared foundation lived in one subagent that the others never received. Abstract only. | [arXiv](https://arxiv.org/pdf/2607.28802) |
| Putnam 2025 in Rocq with an orchestrator (arXiv 2603.20405) | A two-level orchestrator spawned 141 subagents. A fast first burst solved the easy problems, then two hard problems got more than 80 subagents each that mostly retried the same obstacle. The authors suggest detecting when several agents fail at the same bottleneck and stopping early. | [arXiv](https://arxiv.org/pdf/2603.20405) |
| Empirical Study of Multi-Agent Collaboration for Automated Research (arXiv 2603.29632) | For a simple fixed-budget task, subagents were more stable and efficient, while agent teams kept more upside on complex changes. | [arXiv](https://arxiv.org/pdf/2603.29632) |
| SILO-Bench, ACL 2026 | Benchmark for distributed coordination when each agent holds only part of the information, with 54 configurations. | [paper](https://aclanthology.org/2026.acl-long.1354.pdf) |
| Hitchhiker's Guide to Agentic AI, section on parallel subagent fleet execution (arXiv 2606.24937) | Describes fleet execution as a design axis, and speculative execution: several agents attempt the same task differently and the best result is chosen, which helps when failures are independent. | [arXiv](https://arxiv.org/pdf/2606.24937) |

### Biotech examples to compare against

Multi-agent drug and biomedical research systems already exist, mostly with a small fixed set of specialist agents
under an orchestrator, not hundreds of parallel sessions. Read these for the roles they use and the evidence they keep:
[OrchestRA](https://www.arxiv.org/pdf/2512.21623), [PharmaSwarm](https://arxiv.org/html/2504.17967v1),
[FROGENT](https://arxiv.org/abs/2508.10760v2), [BIORESEARCHER](https://arxiv.org/pdf/2605.05985) (claim-level debate and
provenance-preserving reports) and [DeepEvidence](https://arxiv.org/pdf/2601.11560v1). Whether a large parallel fleet
improves on those small teams for our biotech tasks is an open question this plan would test.

## What this means for us

1. **Parallelism has to be earned by task shape.** The strongest result is that gains depend on whether the work
   decomposes into independent parts. A research question that splits into many independent evidence searches is a fit.
   A chain where each step needs the last is not.
2. **Verify centrally even when exploring widely.** Error growth was lowest with centralized verification. Our signed
   review, quorum joins and operators that merge and deduplicate with no model turn are the natural place for it.
3. **Prefer a bounded shared record to free-form messaging.** ScaleMAS and AgentFugue both use a shared record with bounded
   reads. Our accepted outputs, typed findings and citations already behave like one. The open question is whether stage
   sessions should be able to search sibling findings during a run, and under what read bound (SD-52 already requires a
   bound on agent reads).
4. **Stop duplicated effort.** The Putnam and MULTILOOP results both show many agents hitting one obstacle. A run should be
   able to notice convergent failure and stop spawning.
5. **Count the cost of coordination.** Coordination messages consume tokens the reasoning needed, and tool-heavy work
   showed an efficiency penalty in one analysis. Record coordination tokens separately from task tokens.

## What the repository already has

These are the existing pieces, named from the repository's own documents, not new proposals:

- Parallel roots and operators that merge, deduplicate and count with no model turn (`deployments/workflow-seed/workflows/findings-swarm.yml`).
- Keyed fan-out with `max_items`, `max_concurrency`, a completion rule, failure tolerance and a choice to finish or cancel
  surplus work, and first or cancelling quorum joins ([MISSION-RECORD](MISSION-RECORD.md)).
- Worker capacity published as free agent slots with a semaphore on active drives, set by `MC_AGENT_SLOTS` ([ENVIRONMENT](ENVIRONMENT.md)).
- Each stage session in its own sandboxed session, with records of attempts, retries and provider usage.
- Cross-run steering and a capacity fixture (`tools/fixtures/graph/graph_capacity_steering.py`).

Whether any current deployment can reach 150 concurrent sessions is unknown. Find out before planning the run.

## Plan for a large parallel run

Goal: learn what it is like to run on the order of 150 agent sessions at once, each in its own compute environment,
with concurrency inside a session only where a task needs it, and learn whether it beats a smaller team on a Biotech task.

**Rule one: climb a ladder and never start at the top.** Each rung needs its numbers read before the next is approved.

| Rung | Sessions in parallel | Purpose |
| --- | --- | --- |
| 0 | 1 | Single-agent baseline on the chosen task. The scaling paper's 45% rule needs this number first. |
| 1 | 4 to 8 | Check the fan-out, the merge operators and the review gate on real work. |
| 2 | 24 to 32 | Find where the scheduler, slots, database and provider limits bite. |
| 3 | about 150 | The full run, only if rung 2 shows gains and clean stops. |

**Choose a task that decomposes.** For Biotech, a literature or evidence sweep over many independent targets or claims,
each producing typed findings with citations, then a merge, a deduplication and a signed review.

**Compare coordination shapes at each rung**, on the same task and budget:

- independent parallel sessions with a central merge
- the same plus a bounded shared findings record that sessions can search
- a small team of the fixed specialist roles used in the biotech papers above

**Measure** per rung: task quality against assertion-based reference answers, total cost, wall time, tokens for the task
and tokens for coordination, error and duplicate rate in the merged findings, the number of sessions that converge on
the same failure, and platform limits hit (slot waits, admission delay, provider rate limits, database load).

**Stop rules written before the run:** a hard spend ceiling; stop spawning when several sessions fail on the same
bottleneck; stop a rung when quality does not rise over the previous rung; cancel surplus work when a completion rule is met.

**Concurrency inside a session** is a second axis. Within a single agent session, run independent tool calls or
sub-tasks in parallel only where they do not depend on each other, and record when it was used and what it saved.

**Cost control.** The run does not need to stay up. Keep the stack disposable, use scripted or small-model sessions for
the plumbing rungs, and reserve real models for the rungs that test quality. Record every number so a later run can be
compared without repeating the spend.

Sessions helping each other through a shared board is a separate experiment: see [SHARED-WORKSPACE-BOARD](SHARED-WORKSPACE-BOARD.md).

## Open questions

- What is the current maximum number of concurrent agent sessions and what limits it?
- Can a stage session read a bounded view of its siblings' accepted findings, and should it?
- Where should an orchestration trace live so a run can be audited for who spawned what and why?
- Which Biotech task is the first test, and who owns its reference answers?

Tracking for this work belongs in the private design tracker named in `AGENTS.md`, not in this repository.
