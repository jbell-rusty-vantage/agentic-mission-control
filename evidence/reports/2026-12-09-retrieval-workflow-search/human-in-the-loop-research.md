# Human in the loop on shell, MCP tools and skills: Deep Agents, LangChain and Mission Control

Research for John's question of 2026-12-09. I changed no repository file. Where a statement is **inferred** rather than read, it says so.

Versions read from `platform/agentic-mission-control/.venv/Lib/site-packages`: deepagents 0.7.43, langchain 1.5.2, langchain-core 1.8.5, langgraph 1.2.24, langgraph-checkpoint 4.3.2, mcp 2.3.0. **`langchain-mcp-adapters` is not installed.** Mission Control builds its own MCP tools, and does not use the `langchain.mcp` module that langchain 1.5.2 ships.

## Summary

- **John is right about the package's middleware: it is keyed by tool name.** `HumanInTheLoopMiddleware(interrupt_on={tool_name: True | InterruptOnConfig})` matches the exact name only. There is no wildcard and no class. The only dynamic part is a per-name `when(request) -> bool` predicate. LangChain's own guide for MCP lists the tool names when the server's tools are discovered, then gates them with `when`. So MCP tools can be gated this way. They are ordinary tools with names.
- **Mission Control's specification does not use that middleware.** The approval is the kernel's own `ToolApprovalMiddleware` (06 §7.4.2 row 8; 08 §7.11: "an approval is the kernel's Tool approval and never the package's own"). It is a `wrap_tool_call` around every tool call. It sorts each call into a class (shell, mcp_tools, file_tools and so on) and calls LangGraph's `interrupt(<wait id>)` when that class is gated. No list of names is needed. Mission Control knows every tool at admission anyway: MCP tools are built from pinned definitions as `mcp__<server>__<tool>`, tagged `metadata={"mcp": ref}`.
- **Skills need no gate of their own.** A Deep Agents skill is a `SKILL.md` that the agent reads with `read_file`. Its scripts run through the `execute` tool, which is the shell class, and only when the session has a sandbox. A skill's `include_tools` exposes tools that keep their own class. Gating `shell` gates every skill script, one `execute` call at a time. It does not gate each subprocess a script starts; network egress belongs to the exit and the `network` class.
- **Today nothing gates.** `ToolApprovalMiddleware` passes every call through. The gated classes are compiled but never reach the session. Child graphs leave the middleware out. The release reader is `NoReleaseRead`, and there is no person act for a tool hold. The engine half is already built and checked with synthetic interrupts: the drive classes a session `waiting`, records the condition, and resumes with `Command(resume=...)`, bound to the original interrupt ids. The Temporal unit workflow waits for the release. So `approval_shell` and `approval_mcp_tools` are rightly `documented`.
- **Recommendation: do not defer MCP on its own.** MCP is the easiest class to gate: the tools run in the work process, the names are pinned, the tools are already tagged. Shell and MCP share every missing piece. The real work is the hold, the decision and the person's page act. That is MCB-110's native-gate slice (step 4, blocked by MCB-37 and MCB-109). If something must wait, defer these: edit decisions, the binding of one occurrence across native gate, shell hook and exit (R-14-9), the `network` and `computer_use` classes, deadlines, delegated answerers and MCP elicitation. Size: one large issue, mostly the database contract change and the person act, not the middleware.

## 1. Upstream mechanics

### 1.1 LangChain v1 `HumanInTheLoopMiddleware` (langchain 1.5.2)

Source: `.venv/Lib/site-packages/langchain/agents/middleware/human_in_the_loop.py`.

- **Keyed by exact tool name.** The constructor is `__init__(self, interrupt_on: dict[str, bool | InterruptOnConfig], *, description_prefix=..., edit_notice=..., interrupt_mode="batched")` (lines 495-503). The lookup is `self.interrupt_on.get(tool_call["name"])`: line 742 in per-call mode, line 797 in batched mode. A tool with no entry is approved automatically (line 508). `True` allows every decision (lines 588-591). An entry whose config has no `allowed_decisions` raises `ValueError` (lines 592-602). **There is no wildcard, glob or class key.**
- **Decisions.** `DecisionType = Literal["approve", "edit", "reject", "respond"]` (line 87):
  - `edit` carries `edited_action {name, args}`. In per-call mode the name is pinned to the same tool and the args are checked against the tool's schema (lines 222-265).
  - `reject` returns an error `ToolMessage`, with an optional reason (lines 268-290).
  - `respond` returns a synthetic successful `ToolMessage` and does not run the tool.
- **The `when` predicate** (`InterruptOnConfig.when`, lines 362-392). It is a function `ToolCallRequest -> bool`, set per tool name. It runs again on resume, so it must be deterministic. If it gives a different answer on resume, the reviewer's answer is skipped or the batched decisions no longer line up with the calls.
- **Two modes** (`InterruptMode`, line 170; class docstring lines 402-491):
  - `batched` (the default): one `interrupt(HITLRequest)` per model turn, raised in `after_model` (lines 764-865). Resume with `Command(resume={"decisions": [...]})`, one decision for each gated call, in order.
  - `per_call`: one interrupt per gated call, raised inside `wrap_tool_call` with a typed `response_schema` (lines 733-762, 985-1049). Resume with `Command(resume={interrupt_id: decision, ...})`. The docstring says `per_call` "is planned to become the default in the next major release" (line 418).
- **A checkpointer is required.** The pause is a LangGraph `interrupt`, saved in the checkpoint, and the run continues with `Command(resume=...)` on the same `thread_id` (lines 405-407 and the examples at 429-489).
- **Ordering caveat in `per_call` mode** (lines 557-566). Middleware listed before HITL runs again up to the pause on every resume, so it must have no side effects before it calls `handler`. This is the same constraint that 06's kernel row 8 states for Mission Control's own middleware: "runs again from its start, finds its intent by the tool call's id".

### 1.2 How Deep Agents 0.7.43 exposes it

Source: `.venv/Lib/site-packages/deepagents/graph.py` and `middleware/`.

- `create_deep_agent(..., interrupt_on: dict[str, bool | InterruptOnConfig] | None = None, permissions=...)` (graph.py:305-307). The main agent gets `HumanInTheLoopMiddleware(interrupt_on=main_interrupt_on)`, added after Mission Control's custom middleware is merged (graph.py:982-986). The package always uses the default `batched` mode.
- **Subagents** (docstring at graph.py:541-562; code at 816-845):
  - A declarative `SubAgent` inherits the top-level `interrupt_on`, unless it sets its own.
  - **A `CompiledSubAgent` (a prebuilt runnable) does not inherit it.** Approval has to be set up inside the compiled runnable.
  - A remote `AsyncSubAgent` does not inherit it either.
  - `subagents.py:660-662` adds HITL to a declarative child only when that child has `interrupt_on`.
- **Filesystem `permissions` with mode `"interrupt"`** become `interrupt_on` entries for `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob` and `grep`, each with a path-matching `when` predicate (`middleware/_fs_interrupt.py`, lines 1-45). This is the package's only built-in "computed" gate, and it covers paths, not tool classes.
- **The shell tool is `execute`.** It is one of `FsToolName` (`middleware/filesystem.py:1698-1702`). It exists only when the backend supports execution, that is, with a sandbox backend.

### 1.3 MCP tools

- **They are ordinary tools with names, so `interrupt_on` can list them.**
  - The installed `langchain.mcp` module (the successor of `langchain-mcp-adapters`) puts the tool's MCP annotations and `_meta` under `tool.metadata["mcp"]` (`langchain/mcp/tools.py:183-195`).
  - `langchain-mcp-adapters` has `MultiServerMCPClient(tool_name_prefix=False)`. With `True`, names become `{server}_{tool}`: <https://reference.langchain.com/python/langchain-mcp-adapters/client/MultiServerMCPClient>.
  - `langchain.mcp` prefixes names automatically for a multi-server config: <https://docs.langchain.com/oss/python/migrate/langchain-mcp-adapters>.
  - The JS 2.0 migration notes warn that a prefixing change breaks `interruptOn` rules (`delete_repo` no longer matches `github_delete_repo`): <https://docs.langchain.com/oss/javascript/migrate/langchain-mcp-adapters>.
- **LangChain's official MCP approval pattern** (<https://docs.langchain.com/oss/python/langchain/mcp/tools>, section "Human-in-the-loop"):
  1. Discover the tools once.
  2. Compute a set, for example the tools whose MCP annotation `destructive_hint` is true.
  3. Build `interrupt_on = {tool.name: InterruptOnConfig(allowed_decisions=[...], when=lambda req: req.tool_call["name"] in gated_set) for tool in tools}`.

  So even upstream, a "class" gate is a computed name set plus `when`. No native class or wildcard exists.
- **MCP elicitation is a different feature.** It is the server asking the user for input during a call. `langchain.mcp`'s `MCPAdapter` turns it into a LangGraph `interrupt` (`langchain/mcp/adapter.py:146-198`; `elicitation.py`). It is not an approval gate, and Mission Control does not use it.

### 1.4 Skills

Source: `deepagents/middleware/skills.py`.

- A skill is a `SKILL.md` with frontmatter, plus optional files. The agent reads it with `read_file` (system prompt text, lines 879-897). The prompt then tells it: "Skills may contain Python scripts or other executable files. Always use absolute paths". In Deep Agents a script runs through the `execute` tool.
- `allowed-tools` in the frontmatter is only displayed ("-> Allowed tools: ...", lines 1107-1108). It enforces nothing.
- `metadata.include_tools` exposes named tools once the skill is read (lines 960-981; `_skill_tools.py`). Those tools are still called by name, through the same tool node.
- **So gating a skill comes down to gating `execute` (shell), plus `write_file`/`edit_file`/`delete` (file_tools) and whatever MCP or host tools it exposes.** Neither package can see what a script does inside one `execute` call. The person approves the whole command string. Its network access is the sandbox exit's to govern (the `network` class, 10's exit).

## 2. Mission Control today

### 2.1 Profile, compiler and cells

- **The profile.** `deployments/component-seed/items/workflow_profile/human-in-the-loop@1.yaml:1-9` sets `gated_tool_classes: [shell, mcp_tools]`. Its own comment cites 08 §7.11: the kernel's Tool approval, "never the package's own".
- **How the setting is compiled.**
  - It is a workflow-profile-only setting (`domain/catalog/item_bodies.py:346-353`).
  - It is an authority setting that may only grow from layer to layer (`domain/engine/compiler/layer_rules.py:94-113`).
  - Its values come from a closed set of six classes: `shell`, `file_tools`, `mcp_tools`, `host_tools`, `network`, `computer_use` (03 §5; `manifest_types.py:219`).
- **How a class becomes a requirement.** For each gated class, `list_cells_to_judge` adds the cell `approval_<class>`, with the need "gate <class>" (`domain/engine/compiler/stage_cells.py:258-260`). `judge_cell` (lines 86-109) accepts only:
  - a guarantee cell at `qualified` whose stability is not unstable, or
  - a cell that names an `enforcement`.

  Anything else is refused with `CELL_NOT_QUALIFIED` (lines 107-109). That is exactly John's error.
- **The six approval cells.**
  - `src/mission_control/domain/search/table_data/capabilities.yaml:49-66` declares `approval_shell`, `approval_file_tools`, `approval_mcp_tools`, `approval_host_tools`, `approval_network` and `approval_computer_use`, all in group `risk`, all guarantees.
  - The Deep Agents row (`table_data/providers/deep_agents.yaml:115-150`) gives all six `level: emulated`, `proof_state: documented`, dated 2026-11-28, with the detail "The kernel's Tool approval middleware, around every tool call; proven with 08 and 14 at step 4 (O-06-2)".
  - None of them names an `enforcement`, so there is no way around qualification.
  - There is no "skills" approval class.
- **What `qualified` requires mechanically** (`src/mission_control/domain/search/provider_table.py:255-265`):
  - a `suite` and a `run`;
  - the run's evidence JSON must exist under `table_data/evidence/deep_agents/`, and its `pin` must equal 0.7.43.

  Precedent: `hook_at_before_mcp` is qualified with `tests/conformance/deep_agents/hook_at_before_mcp/` and `evidence/deep_agents/hook_at_before_mcp.json`. Its shell twin, `hook_at_before_shell`, is still `documented` (`deep_agents.yaml:625`).

### 2.2 The session side: nothing gates yet

- **The middleware is a pass-through.** `adapters/providers/deep_agents/kernel/tool_approval.py:7-11`:

  ```python
  class ToolApprovalMiddleware(AgentMiddleware):
      """Step two has no gated tool classes or roster entries."""
      async def awrap_tool_call(self, request, handler):
          return await handler(request)
  ```

- **The materializer puts it in the kernel but does not use the package's HITL.** `materializer.py:107-116` places it in the kernel stack. `create_deep_agent(...)` at lines 176-200 gets no `interrupt_on` and no `permissions`, which matches 06 §7.4.2: "`HumanInTheLoopMiddleware` … absent". Subagents are handed over as compiled runnables (lines 187-196), which would not inherit `interrupt_on` anyway (§1.2).
- **Children have no approval middleware at all.** `child_graph.py:45-60` builds each child with `create_agent` and the filesystem, command boundary, keeper, recorder, budget and catalog-hooks middleware, but **without `ToolApprovalMiddleware`**. A child still gets the MCP tools (line 43) and `execute` when it has a sandbox backend. A gate added only to the main agent could therefore be bypassed through a child. MCB-110 says so: "Govern declarative and compiled children".
- **The gated classes do not reach the session.**
  - The sealed stage configuration bytes in `tests/tables/run_configuration/cases/f0/sealed_f0.json:11-12` carry `set_by.gated_tool_classes` but no field holding the value.
  - `grep gated` finds no use under `domain/agents/`, `adapters/providers/` or `application/engine/`.
  - The only runtime reader is the SQL containment check of a covered call (`packages/mission-control-db-contract/functions/start_covered_call.sql:65-66`).
  - **Inferred:** the effective classes have to be added to the sealed `WorkerConfiguration`, or resolved from the sealed environment at materialize time, before the middleware can know what to gate.
- **The classification already exists.** `kernel/catalog_hooks.py:34-46` (`_tool_events`) sorts each call:
  - `execute` → shell;
  - `request.tool.metadata` containing `"mcp"` → MCP;
  - `write_file`/`edit_file`/`delete` → file edit.

  This is the class map the Tool approval needs, apart from host tools and computer use.
- **MCP tool names are pinned and known at admission.** `mcp_tools.py:53-61` names each tool `mcp__{server.name}__{definition.name}` with `metadata={"mcp": server.ref}`. Lines 64-88 refuse with `CONFIGURATION_CHANGED` unless the definitions hash and the tool subset match the seal (SD-85, SD-97).

### 2.3 The engine side: built and checked

- **A pending interrupt is classed `waiting`.** In `adapters/providers/deep_agents/classify.py:249-250`, a pending interrupt makes the session `waiting`. At lines 361-362 the wait id is `str(state.interrupts[0].value)`, which is the value the Tool approval passes to `interrupt(...)`.
- **The drive pauses and resumes.** `drive.py:143-146` returns `DriveResult("waiting", …, wait_id)` when no release is set, and `Command(resume=ctx.release)` when one is. Lines 213-249 bind the decision to the original interrupt ids through `release_decision.py`'s `ReleaseDecision`, which writes an intent and its targets once and survives a lost reply or a historical replay.
- **The session activities record and read the wait.** In `application/engine/session_activities.py`:
  - lines 598-620 record the `waiting` condition through `record_unit_condition`;
  - lines 633-662 (`read_release`) poll `self.releases.release_of(unit, wait_id)` and record `resumed`;
  - lines 436-439 read the decision into `ctx.release`.
- **But the reader is the stub.** `self.releases = NoReleaseRead()` (line 136). `application/engine/session_collaborators.py:149-154` returns no release, and its `decision()` raises "no release decisions exist at step two".
- **The Temporal unit workflow waits.** `adapters/temporal/runtime/workflows/agent_unit.py:114` and `175-182` wait for a release on `waiting` or `paused`.
- **Checks.** Synthetic graphs that call `langgraph.types.interrupt` exercise the drive's handling: `tests/checks/test_parallel_interrupts.py`, `test_historical_release.py`, `test_lost_release_reply.py`, `test_selected_parallel_release.py`, `test_selected_session.py`. No test drives a real gated tool call.

### 2.4 The person side

- **A checkpoint resolution exists, with no tool variant.** The person-only operation `resolve_review` works for checkpoints:
  - `application/people/page_acts.py:50,82`;
  - `application/engine/task_rounds.py:131`;
  - `packages/mission-control-db-contract/functions/resolve_checkpoint.sql`, where a person page act with a passkey is checked against `person_page_act`;
  - wired at `bootstrap/api_process.py:347`.

  There is no tool variant. `HumanTaskService`, `open_request`, `next_releases` and `acknowledge_release` exist nowhere in `src/`.
- **The request table has no tool kind.** `packages/mission-control-db-contract/tables/stage_request.sql` allows `request_kind IN ('question','terminal_hold','budget')`.
- **The work belongs to issue MCB-110.**
  - Specification 14 places native approval at step 4: R-14-9 at `14-human-review-and-holds.md:128`, the gate rules at lines 342-348, AC-14-6 at line 670.
  - It is issue MCB-110 "Requests and approvals" (Linear OVE-295, size large, blocked by MCB-37 and MCB-109). Its "Refactors in place" section names this exact gap: "Replace the pass-through ToolApprovalMiddleware and no-release reader at the actual 06 materializer/driver … Govern declarative and compiled children".
  - The cells' own proof is O-06-2 (06 lines 3657 and 6317): "The approval cells' proof (`approval_<class>`), with the Tool approval middleware in full | 06 with 08 and 14 | Step 4".
  - Git log: MCB-37 (the step 3 gate) is in progress, and MCB-109 and MCB-110 are not built.

## 3. Recommendation

### (a) Human in the loop on MCP tools: feasible now, two ways

1. **With the package (what John described).** Build `interrupt_on` at materialize time from the pinned tool names: `{t.name: InterruptOnConfig(allowed_decisions=["approve","reject"]) for t in remote_tools}`, and pass it to `create_deep_agent`. This is upstream's documented MCP pattern (§1.3). It works because Mission Control's MCP tool list is fixed at admission (SD-85). Its costs:
   - it contradicts 08 §7.11 and 06 §7.4.2, which make the package's HITL absent;
   - it uses the `batched` interrupt shape and payload (`HITLRequest`/`{"decisions": [...]}`), not a wait id;
   - it records no intent before the effect (R-06-35);
   - it does not reach the compiled children;
   - it sits outside the kernel order, after the custom middleware.
2. **With the kernel, as specified (recommended).** Give `ToolApprovalMiddleware.awrap_tool_call` a real body:
   1. Classify the call with the class map of `catalog_hooks._tool_events`, extended for host tools.
   2. If the class is not gated, call `handler`.
   3. If it is gated, record the intent once, keyed by the tool call id, through `ctx.record`.
   4. Call `interrupt(<wait id>)`. This is the same mechanism as upstream `per_call` mode.
   5. On resume, run again, find the intent, and apply the decision: approve runs the tool; reject returns an error `ToolMessage`. Upstream's `_answer_message` is the shape to copy.

   The wait id, `record_unit_condition`, the Temporal wait and `Command(resume=…)` are already built (§2.3). No name list is needed. The MCP class is `request.tool.metadata["mcp"]`, which `mcp_tools.py` already sets.

   **Inferred:** reusing upstream's `Decision` TypedDicts (`approve`/`reject`, with `edit` later) as the release payload keeps the person-facing shape compatible with LangChain's documentation.

### (b) Shell and skills

The same middleware gates `execute` as `shell`, and that covers every skill script.

- The shell class only means something when the stage has a sandbox, because `execute` exists only on a sandbox backend (`materializer.py:96-100`, 223).
- One approval covers one `execute` command string, not each subprocess inside it.
- Egress from a running script is the exit's (`approval_network` and the `network_allow_list` cell).
- Specification 14 also wants the shell hook and the exit bound to the same occurrence (R-14-9, AC-14-6). That binding can follow later without changing the native gate.
- `hook_at_before_shell` is still `documented`. Qualifying it fits naturally into the same conformance work.

### (c) What has to be built to move `approval_shell` and `approval_mcp_tools` to `qualified`

| What | Where |
| --- | --- |
| Carry the effective `gated_tool_classes` into the sealed stage configuration. Changing the sealed bytes changes configuration hashes, so the version moves from 1.1. | `domain/agents/agent_configuration.py` (`EffectiveAgentConfig`), its seal path, `tests/tables/run_configuration` |
| The real Tool approval: the class map, intent recorded once, `interrupt(wait_id)`, the decision applied on resume | `adapters/providers/deep_agents/kernel/tool_approval.py`; the class map shared with `kernel/catalog_hooks.py:34-46` |
| Give children the same middleware with the parent's classes, so a child cannot remove them | `adapters/providers/deep_agents/child_graph.py:45-60`; `materializer.py:107-116` |
| A tool hold and its decision: a `tool` request kind or a new table, a writer to open the hold, a person-only resolve variant, and `release_of`/`decision` reads | `packages/mission-control-db-contract/tables/stage_request.sql` (or new), `functions/` (beside `resolve_checkpoint.sql`), wrappers in `adapters/postgres/wrappers/`. **This is a schema change, so it needs a contract release through the AI Engineer database process** (AGENTS.md). |
| A real `ReleaseRead` in place of `NoReleaseRead` | `application/engine/session_collaborators.py:149-154`, `session_activities.py:136`, wired in `bootstrap/` |
| The person's act: page and operation for the tool variant of `resolve_review`, showing tool, class and canonical args | `application/people/page_acts.py`, `interfaces/http/pages/people_pages.py`, `domain/surface` registry |
| Conformance suites and evidence for each cell, each with the session parked, the person deciding approve and reject, and a resume with a crash between decision and resume. Then set `proof_state: qualified`, `suite` and `run` in the table. | `tests/conformance/deep_agents/approval_shell/`, `.../approval_mcp_tools/`, `src/mission_control/domain/search/table_data/evidence/deep_agents/approval_*.json`, `table_data/providers/deep_agents.yaml:115-132` |
| An acceptance walk on the stack: compile with `workflow_profile:human-in-the-loop@1`, then submit, approve, start, park, decide through the person page and resume | `tests/acceptance/test_14_human_review_and_holds.py` (AC-14-6's native part); `./dev accept` |

**What proves it:** a scripted session (zero spend) on local PostgreSQL and Temporal, with both workers and the real `mcp_servers` loopback server already used by `hook_at_before_mcp`. It should:

- call `execute` and an `mcp__…` tool under the profile;
- park with one wait each;
- take approve on one and reject on the other through the real person page act;
- resume to the right outcome, with the intent recorded once;
- show a child's gated call parking the same way.

The evidence JSON must carry `pin: 0.7.43`.

**Magnitude:** one large issue, the native-gate slice of MCB-110. The middleware and the class map are small. The size comes from the hold and decision rows, the contract release, the person act and the stack proofs. Classes beyond shell and MCP (`file_tools`, `host_tools`) then cost little each. `network` and `computer_use` do not: they sit at the exit and the sandbox, not at a tool call.

### (d) What to defer

- **Not MCP on its own.** Deferring MCP while doing shell saves almost nothing: both need the same middleware, hold, release reader and person act.
- **Defer these, each a part of MCB-110 or MCB-109 that the first gate does not need:**
  - edit decisions, with argument hashes;
  - one occurrence bound across native gate, shell hook and exit (R-14-9, AC-14-6 in full);
  - `network` and `computer_use` gating;
  - deadlines and reminders (MCB-109, §7 deadline policy);
  - delegated answerers and `request_act` routing;
  - gating by MCP annotations such as `destructive_hint`, as an optional finer selector later;
  - MCP elicitation, which is a separate feature.
- **Until it is built,** keep the profile `human-in-the-loop@1` uncompilable, as it is now. `CELL_NOT_QUALIFIED` is the correct refusal. Do not mark the cells qualified, and do not add an `enforcement` to get around them.

## 4. Open questions

1. **Order.** Specification 14 and MCB-110 place this at step 4, after MCB-37 (the step 3 gate) and MCB-109 (checkpoint rounds). Building the native-gate slice now means pulling part of MCB-110 forward, which is John's decision. The answers in force (FV-D177 to D181, and the 2026-12-08 ordering) do not cover it.
2. **Package or kernel.** Using the package's `interrupt_on` (option a.1) would contradict 08 §7.11 and 06 §7.4.2. Choosing it needs an owner decision recorded as an answer. I recommend the kernel route.
3. **The schema change.** A tool hold needs a database contract change, released through the AI Engineer database process. Is the 2.0.0 cut of 2026-12-09 (`d36e9fc7`) still open to amend, or does this need a new release?
4. **Which decisions to allow in the first slice.** Approve and reject only, or edit as well? Edit pulls in R-14-9's argument-hash rules.
5. **What the person sees for a shell call.** The raw command string, with or without the sandbox's working folder (`shell_folder_and_exit` is `not_read`)? And for MCP: the server ref, tool and canonical args?
6. **Inferred, to confirm:** whether the effective `gated_tool_classes` should be a new field of the sealed `WorkerConfiguration`, or read from the sealed stage environment at materialize time. The f0 fixture shows only `set_by` for it.
