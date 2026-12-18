# Context compaction: references and a plan to compare strategies

**Status:** proposal. Nothing here is implemented. It collects the compaction research gathered on 2026-12-18 and
proposes how to make a compaction strategy something a workflow author can choose, an experiment can compare, and a
coordinator can look up before it spawns a workflow.

**Evidence level:** every paper below was read as an abstract or a tool-generated summary, not in full. Treat each
number as preliminary until someone reads the paper. The vendor controls in the last table come from community and
documentation snippets and must be checked against each vendor's current official reference before anyone relies on them.

## Why this matters for Mission Control

A long agent session resends its whole history on every turn. Most of those input tokens are cache reads, so they are
cheap per token but add up, and they say little about real work. Compaction shrinks the history, and the usual
implementation (summarize at a threshold, then restart from the summary) has three costs:

- the agent stops while the summary is written
- the summary replaces the start of the history, so the prefix cache no longer matches and the next call pays for a
  fresh write
- the summarizer cannot know what the agent will need later, so detail is lost without any signal

The References section lists work that attacks each of these. The proposal after it is how we would find out which
approach suits our stages.

## References

| Work | What it contributes | Link |
| --- | --- | --- |
| CompactionBench and APEC, Microsoft Research (preprint, Nov 2026) | Analysis of 13.5M GitHub Copilot agent sessions: 7.8% trigger compaction yet account for 44.2% of tokens. A benchmark of repeated compaction in persistent coding sessions. APEC, asynchronous progressive compaction. | [page](https://www.microsoft.com/en-us/research/publication/benchmarking-long-horizon-agent-context-compaction-with-compactionbench), [PDF](https://www.microsoft.com/en-us/research/wp-content/uploads/2026/10/CompactionBench_preprint.pdf) |
| Slipstream, Princeton (arXiv 2605.08580) | Runs compaction in parallel with the agent on the original context and validates the candidate summary against what the agent actually did next, instead of trusting it blind. | [arXiv](https://arxiv.org/abs/2605.08580) |
| Parallel Context Compaction, Penn State (arXiv 2605.23296) | Compaction in parallel with inference rather than a blocking call. Notes that heavy summarization also compresses the most recent context. | [arXiv](https://arxiv.org/html/2605.23296v1) |
| Memex(RL), indexed experience memory (arXiv 2603.04257) | Keeps a small working context of structured summaries with stable indices, and stores the full interactions outside the context under those indices. | [arXiv](https://arxiv.org/html/2603.04257) |
| Beyond Compaction, Context Window Lifecycle (arXiv 2606.11213) | Structured eviction in place of summarization. Sheds action episodes whose effects are already stored in the environment and keeps user turns and active reasoning. | [arXiv](https://arxiv.org/pdf/2606.11213) |
| ACON, Microsoft and KAIST (arXiv 2510.00615) | Learns task-specific compression guidelines for histories and observations, and distills the compressor into a smaller model. | [arXiv](https://arxiv.org/html/2510.00615v1) |
| Microsoft Agent Framework compaction | A shipping implementation with message groups kept atomic (a tool call and its results), pluggable strategies, and composable triggers on tokens, messages, turns and tool calls. | [docs](https://learn.microsoft.com/en-us/agent-framework/agents/conversations/compaction) |

### APEC in detail

Read from the PDF through a summarizing fetch, so confirm against the paper before building on it.

1. **Start.** When the context reaches a soft threshold (50% of the window in the main setup), no background job is
   running and the summary prefix is still below that threshold, it snapshots the history and summarizes it in the
   background. The agent keeps running on the untouched context.
2. **Commit.** On each loop iteration, if the job is ready, the summary is appended to an ordered prefix list, the tail
   becomes the messages after the snapshot's end, and the job slot is cleared. No timeout or quality check is described.
3. **No choice between summaries.** There is one job slot. Summaries are never merged. They accumulate in order.
4. **Hard limit.** At a hard threshold (90%) it runs one blocking full compaction, resets the prefix to a single
   summary and starts a new epoch. Once the prefix itself reaches the soft threshold it stops launching background jobs
   and lets the context grow to the hard limit.
5. **Cache.** The prefix is append-only, so cached work for the system prompt and earlier summaries stays valid. Only the
   new tail is uncached. The hard reset is the exception.
6. **Reported result** (one frontier model, averaged over tasks and five trials): accuracy 77.95% against 69.29% for
   synchronous compaction, total cost $16.37 against $21.93, and cache hit rate after compaction about 31% against 7 to 9%.

APEC treats the summarizer as a black box and says nothing in the page we read about which content to keep.

## Vendor controls beyond a raw threshold

Unverified against official references. Re-check before use.

| Tool | What can be customized, as reported | Limits reported |
| --- | --- | --- |
| Claude Code | A `PreCompact` hook fires before manual or automatic compaction and can act on the transcript. `/compact` takes focus instructions. An environment override for the automatic threshold percentage is reported. A `PostCompact` hook receives the finished summary. | Reports say `custom_instructions` is empty for automatic compaction and that hook output cannot always steer the summary, so the hook is best used to save state to disk and read it back after compaction. Sources disagree on whether a hook can block compaction, and one lists a setting that disables automatic compaction outright. |
| Codex CLI | `model_auto_compact_token_limit`, `model_context_window`, a `compact_prompt` override (inline or from a file) and a percent threshold that compacts after a final response. `/compact` accepts follow-up instructions. | The limit is capped at 90% of the window, so it can only be lowered. Higher values are ignored silently. |

Neither tool is reported to expose the choice of what to compact, which segments to keep, or asynchronous background
summaries. Those would have to live in our harness.

## Proposal for Mission Control

None of the names below exist yet. They are placeholders for the discussion.

### 1. Make the strategy a declared input to a stage

Today a stage declares its inputs, `context.budget` and session policy (`session: fresh` in the seed
`report-optimizer` workflow). Add a compaction choice alongside them, as a catalog item resolved at compile time, so a
manifest names it the same way it names `agent_profile:deep-research@2`:

```yaml
- key: write
  kind: agent
  compaction: compaction_profile:threshold-summary@1   # placeholder family
```

First candidate profiles to author, each one a documented strategy:

- `threshold-summary`: today's behaviour, the baseline
- `async-progressive`: the APEC shape (soft threshold, one background job, append-only prefix, hard reset)
- `validated-async`: the same with a Slipstream-style check before commit
- `indexed-memory`: Memex-style references with the full record kept outside the context
- `evict-settled-actions`: the Context Window Lifecycle shape

Open question for whoever owns the provider: what does the Deep Agents provider do today when a session grows, and
which of these can sit in front of or inside it. We did not verify that.

### 2. Compare the strategies with experiments

Use the existing experiment skills (`.agents/skills/langchain-agent-experiments`, `.agents/skills/langchain-eval-engineering`).

- **Dataset.** Long, multi-step stage tasks drawn from past runs under `evidence/`, plus tasks that force repeated
  compaction. Write assertion-based reference outputs so a correct answer can be scored whatever the summary lost.
- **Variants.** One experiment per profile over the same dataset, same model, same stage.
- **Measures.** Task accuracy, total cost, compaction cost alone, wall time, input tokens, cache hit rate after
  compaction, and the number of compactions. Record cache reads separately from fresh input and output.
- **Cliff check.** Repeat each task at increasing compaction pressure, because a published result describes quality
  dropping sharply once memory is compacted too hard.
- **Cost trap to test.** Replacing a cached prefix with a short summary can cost more than keeping the long prefix, since
  a cache write is billed above the base rate and a cache read well below it. Measure dollars, not only tokens.

### 3. Let a coordinator retrieve what worked

Coordinators already read the catalog before they spawn workflows (`docs/COORDINATOR-CATALOG.md`). Give each compaction
profile item a small evidence record they can read: which experiments covered it, on which task shapes, the measured
accuracy, cost and cache numbers, and an evidence level (paper only, replicated here, used in production). A coordinator
choosing for a long research stage can then retrieve the profile with the best measured result for that shape, and
fall back to the baseline when there is no local evidence.

### 4. Record the choice in the run

The run should keep which profile applied, when each compaction fired and what it removed, so a completed run can be
audited and an experiment result can be traced back to the exact behaviour. This follows the existing rule that each
attempt, decision and effect is preserved.

## Suggested first steps

1. Read the APEC PDF in full and replace this summary with a checked one.
2. Find out what the current provider does on long sessions and record the baseline numbers.
3. Pick five long stages from past evidence and build the dataset.
4. Prototype `async-progressive` as a harness option and run the first comparison against the baseline.
5. Decide whether the profile family belongs in the catalog before writing any manifest syntax.

Tracking for this work belongs in the private design tracker named in `AGENTS.md`, not in this repository.
