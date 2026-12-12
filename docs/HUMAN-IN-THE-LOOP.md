# Human in the loop

Mission Control brings a person into a workflow in two ways. They are separate mechanisms with
separate states of build. John's direction (2026-12-09): both will be built and answered from the
same person surfaces. **The order is not decided.** Research with file:line references:
[evidence/reports/2026-12-09-retrieval-workflow-search/human-in-the-loop-research.md](../evidence/reports/2026-12-09-retrieval-workflow-search/human-in-the-loop-research.md).

| | Tool-call approval | Review node (`checkpoint` stage) |
|---|---|---|
| What the person answers | one tool call a session wants to make: approve or reject (edit later) | a packet of accepted outputs: accept, stop, or edit and resolve |
| Where it is declared | `gated_tool_classes` in a workflow profile (`workflow_profile:human-in-the-loop@1`: `[shell, mcp_tools]`) or the stage environment | a stage `kind: checkpoint` with `packet: [stage.output, ...]`; an export with `after: [review]` waits for it |
| Granularity | a class of tools: `shell` (`execute`, so every skill script), `mcp_tools` (every `mcp__<server>__<tool>`), file edits | the whole stage graph position |
| State on 2026-12-09 | **not built**: compile refuses with `CELL_NOT_QUALIFIED` (`approval_shell`, `approval_mcp_tools` are `documented`) | **built**: `run_round`, `control_review_resolve` (signed page act), pause and fork at a review (STAGE-GRAPH-RUNS) |
| Seeded example | `workflow_profile:human-in-the-loop@1` | `workflow:research-review@2`, `workflow:findings-swarm@2` |

## 1. Tool-call approval

**Design (specifications 06 §7.4.2 row 8, 08 §7.11).** Mission Control's own kernel middleware,
`ToolApprovalMiddleware`, wraps every tool call of a Deep Agents session and sorts it into a class:
- `execute` is `shell`;
- a tool tagged `metadata={"mcp": ref}` (built from the pinned definitions as `mcp__<server>__<tool>`) is `mcp_tools`;
- write, edit and delete are file edits.

When the class is gated, it calls `interrupt(<wait id>)`. The session waits in Temporal, a person
answers, and the session resumes with `Command(resume=...)` bound to that interrupt.

It is **not** LangChain's `HumanInTheLoopMiddleware(interrupt_on=...)`. That package gates by exact
tool name, with no class or wildcard, and Deep Agents passes `interrupt_on` only to declarative
subagents. 08 §7.11: "an approval is the kernel's Tool approval and never the package's own".

**Skills** need no gate of their own: a skill is a `SKILL.md` read with `read_file`, and its
scripts run through `execute`, so gating `shell` gates every skill script. The approval covers one
command string; what the command reaches on the network is the sandbox exit's job.

**What exists:**
- The engine half: a session classed `waiting`, the condition recorded, the Temporal wait, and
  the resume (`classify.py`, `drive.py`, `release_decision.py`, `session_activities.py`,
  `agent_unit.py`), tested with synthetic interrupts.
- The compile gate: `stage_cells.list_cells_to_judge` turns each gated class into an
  `approval_<class>` cell. Its refusal now points at the line that set `gated_tool_classes`.

**What is missing:**
1. `kernel/tool_approval.py` passes every call through.
2. The gated classes never reach the session: the sealed stage configuration records who set
   them, not their value.
3. Child graphs (`child_graph.py`) omit the middleware, so a gate could be bypassed through a child.
4. The release reader is the stub `NoReleaseRead` (`session_collaborators.py`).
5. There is no person act for a tool hold: it would be the tool variant of `control_review_resolve`, plus
   a database contract change for the hold and its decision, released through the AI Engineer
   database process.
6. Suites and evidence that move `approval_shell` and `approval_mcp_tools` from `documented` to
   `qualified` at the Deep Agents pin.

The work is the native-gate slice of MCB-110. MCP is no harder than shell; both need the pieces
above. Can wait: edit decisions, the `network` and `computer_use` classes, deadlines, delegated
answerers, and MCP elicitation (a server asking for input mid-call).

Until it is built, `workflow_profile:human-in-the-loop@1` refuses at compile, and the refusal says
how to proceed without it.

## 2. The review node in a workflow

A `checkpoint` stage holds the graph until a person resolves a review round over its `packet`.
An export listing the checkpoint in `after` is guarded: it is accepted and published only after
the signed review. The person reads the round with `run_round`, opens the revisions, and
signs `control_review_resolve` with the packet hash, round and revision IDs, or edits
(`control_review_edit`, then `control_review_resolve` `edit_it_yourself`). A review can be paused, forked
and chosen between: see [STAGE-GRAPH-RUNS](STAGE-GRAPH-RUNS.md), "Fork at a signed review".
Search finds review nodes with `catalog_find query="signed review" kinds=["stage"]`.

A staged act waiting for a person's signature survives the rename of the operations (database
contract 2.1.0): the passkey signs the act's id, not its operation's name, so the upgrade rewrites
each pending act's operation to its new name and the person's signature still completes it.

## 3. Approving a launch (not a loop, but the same person)

Every run starts only after a person approves its launch plan. An agent may `workflow_compose` (validate
and compile; never launches) and `launch_submit` (seals and asks for approval). Only a person can
`launch_approve`. Only then may an agent `launch_start`. Only a person can `workflow_publish`, and only for an
approved configuration.
