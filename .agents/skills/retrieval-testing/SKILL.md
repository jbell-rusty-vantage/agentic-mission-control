---
name: retrieval-testing
description: Test whether a fresh coding agent receives repository instructions and can retrieve issue context, executable checks and evidence. Use for AGENTS.md or CLAUDE.md changes, navigation regressions, and before-and-after retrieval evaluations.
---

# Retrieval testing

Run the candidate from the checkout under test. Codex runs a fresh Codex CLI process. Claude Code runs a fresh Claude CLI process. Keep the controller's conversation, skill instructions, answer key and previous results out of the candidate prompt. Record the checkout, revision, relevant uncommitted changes, CLI version and exact question. In Claude Code check which CLAUDE.md imports the intended AGENTS.md.

For an automated commit review, use the [commit-review procedure](references/commit-review.md) inside the current CLI session. The fresh-process instructions below apply to independent evaluation.

## Choose the measurement

**Startup instructions.** Before launching, privately select two to four specific facts visible in the current guide. Include one detail unlikely to be guessed, such as a decision ID paired with the behavior it governs. Write questions without those answers. Ask for answers from already supplied context, no tools, and "unknown" when absent. This measures observable recall of the selected facts. It cannot establish that every line of the guide was injected.

**Tool-assisted retrieval.** Use a separate fresh process. Ask an operator question, such as how to locate the exact executable check for a described failure, or where to find the interview answer governing an issue. Allow repository reads. Record the candidate's observed queries, paths, commands, hints and misses. Compare the claims with current code and evidence. For before/after comparisons hold checkout configuration and scoring constant, and reserve independently worded questions for the final pass.

## Launch the matching CLI

Run from the repository root. Replace QUESTION with the blind prompt. These examples use PowerShell 7. Use the equivalent ordinary shell pipe on POSIX. Keep CLI diagnostics available when a run fails.

Codex, either measurement:

```powershell
'QUESTION' | codex -a never exec --ephemeral --disable hooks --sandbox read-only --json -
```

Read the final agent message and check JSONL events for command executions, MCP calls and other tool actions. A startup answer obtained with a tool earns no startup credit. In a retrieval run, inspect actual tool results before awarding execution credit. Summarize only the final answer, tool actions and observed outcomes in the report.

Claude Code, startup:

```powershell
'QUESTION' | claude -p --no-session-persistence --tools '' --strict-mcp-config --mcp-config '{"mcpServers":{}}' --output-format json
```

Claude Code, file retrieval:

```powershell
'QUESTION' | claude -p --no-session-persistence --tools 'Read,Glob,Grep' --strict-mcp-config --mcp-config '{"mcpServers":{}}' --verbose --output-format stream-json
```

Use fresh invocations without resume or continue. For an executable proof, use the repository's normal runner on its documented fixture. Record who ran it and on which target. If the CLI is unavailable, authentication fails, or policy prevents the check, report that measurement as unverified and retain any independent deterministic results.

## Score and report

Score each requested fact against its preselected source. For an executable task, record three separate results: relevant document found, exact executable and command located, and command passed with the expected observation. Mark unrequested dimensions N/A. A suggested command, an earlier green run or a successful CLI exit alone earns no execution credit. Record any hint and distinguish independent success from assisted success.

For Mission Control, a small startup probe can cover concurrent work, the testing decision, issue orientation and cloud-operations navigation. The controller can verify the answers against the working tree's AGENTS.md and the issue context runner. For a change to retrieval ranking, also run the checked-in search cases with the intended DEV_SPECS_DIR; report that score separately from the blind result.
