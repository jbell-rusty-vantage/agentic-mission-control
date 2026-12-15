---
type: Guide
title: "The build: where a session starts"
description: "Mission Control is rebuilt in place to its specifications, issue by issue, from 2026-11-29. This page says where the specifications, the issues and the ledger are, how a session works, who builds, what it may spend, and what it does in its first minute."
tags: [mission-control, agents, process, build]
---
# The build: where a session starts

From 2026-11-29 the work in this repository is the build of Mission Control to its specifications (owner
decisions FV-D172 to FV-D181). The earlier programs' documents are provenance (`docs/provenance.md`,
`docs/REPOSITORY-HISTORY.md`); their code was refactored in place or deleted. How to operate what is
built (the stack, a mission, its evidence) is in [the feature maps](../features/README.md).

## Where things are

Paths are from the BellLabs workspace root, `D:\dev\BellLabs` on the owner's machine. `<specs>` is the
current design checkout, `belllabs-design`. Point `DEV_SPECS_DIR` at its `shared/interviews/specs` directory.
For workspace and client work open [the feature reviews](../../../belllabs-design/platform/mission-control/BUILD.md).
For the integration contract use [the KS specification](../../../belllabs-design/platform/knowledge-services/SPEC.md).
Verify the canon against `canon/SOURCE.toml` before changing pins. The older clone
`platform/ai-engineer-research-2026-11-02/schema-units` serves the schema units workspace, has its own local
history and is behind; never point `DEV_SPECS_DIR` or `DEV_CANON_DIR` at it, since a canon pull from it
would take the canon back.

| What | Where | Session variable |
| --- | --- | --- |
| Why it is built: the overview and ambition, read before a first issue | `<specs>/shared/interviews/specs/OVERVIEW-AND-AMBITION.md` | under `DEV_SPECS_DIR` |
| The prompt that starts a build session | `<specs>/shared/interviews/specs/issues/STARTER-PROMPTS.md` | under `DEV_SPECS_DIR` |
| The issues, in their order, and the page a session starts from | `<specs>/shared/interviews/specs/issues/README.md` | under `DEV_SPECS_DIR` |
| The specifications of the spine, 00 to 07 | `<specs>/shared/interviews/specs/mc/<key>.md` | `DEV_SPECS_DIR` is the folder `specs` |
| The owner's answers, decisions `FV-D<n>` and statements `ST-<n>` | `<specs>/platform/mission-control/interviews/sessions/FV-S1/ANSWERS.md` | `DEV_CANON_DIR` points to `<specs>/platform/mission-control/interviews/sessions/FV-S1/synthesis/canon` |
| The ledger: each tool's state and handoffs | `.ledger/claude/build/`, `.ledger/codex/build/` | `DEV_LEDGER_DIR` is `.ledger` |
| The readiness probe for outside services | `_local-launchers/readiness.py` | none |
| Keys | `.secrets/` and this repository's `.env`. Never printed, never committed | none |

`DEV_AGENT` is `claude` or `codex`. Claude Code reads the four variables from `.claude/settings.local.json`,
which Git ignores on this machine. A Codex shell sets them itself; the values are in `.ledger/codex/README.md`.

<a id="ci"></a>
## Push and release checks

Every push to main has one required workflow with a five-minute runner timeout. It runs the repository checks, verifies the pushed commit range, and starts and completes one scripted F0 mission on a local stack. A timeout fails the push check. Treat a budget overrun as a build defect. GitHub controls time spent waiting for a runner.

The push job clones the exact checked-out commit into a second directory on the same runner. While the primary checkout runs `./dev check`, the second verifies its SHA, prepares its own environment and starts the local stack. Both branches must succeed. The scripted F0 mission waits for those results and the trailer check. The shutdown step always runs and targets only that temporary installation, including on check failure.

Full acceptance runs nightly and on release candidates. Before a step gate, push the candidate and run `gh workflow run ci.yml --ref main`. Verify that the dispatched run passes on the candidate commit, then run `./dev gate <step> --issue MCB-<n>`. The gate reads the full workflow by commit. A green push check alone cannot qualify a release.

## How a session works

1. **Refactor in place, on `main`.** Today's code is reshaped where it stands into what the specification
   says. No folder of old code, no rewrite beside it, no branch for an issue. A second session at the same time
   works in a Git worktree on `wt/<issue>` and lands by a fast-forward (FV-D175; superseded code is deleted,
   not kept as a legacy copy).
2. **A working path first, then complete.** Each issue has "Works first" and "Then complete". Commit when it
   works, hand over, then finish: the refusals and failure paths, the acceptance criteria, the documents
   (FV-D177).
3. **Read what you need.** The issue, then the sections it names. When they do not answer: the whole
   specification, then the answers. A section that cannot answer also gets a numbered entry in
   `BUILD-QUESTIONS.md` in its specification's folder.
4. **Few tests, each earning its place.** One acceptance file for each specification, walked through the real
   API on real processes, and one table of cases for each pure module (FV-D172).
   Follow the [house style](CODE-STYLE.md) for new and rewritten code.
5. **At each major commit**: three reviews by agents that did not write the change (clean code, completeness,
   testing), the documents updated, a handoff written (FV-D148, FV-D172).
6. **Commits** end with `Refs: MCB-<n>` (or the issue's `GH-<n>`) and `Decisions:` with the ids behind the
   change, in one trailer block. Push `main` after each closed issue. Never push with force. Deploying, pushing
   a tag and writing to a remote database are the owner's. Every trailer, `Second-pass: skip` and
   `Co-Authored-By:` among them, goes in that one final block with no blank line inside it; `./dev check
   commits <range>` refuses a message otherwise:

   ```text
   Add the disposable stack runner

   Why the change was made, in a sentence or two.

   Refs: MCB-16
   Decisions: FV-D172, FV-D175
   Second-pass: skip
   Co-Authored-By: <model> <noreply@anthropic.com>
   ```

## Deep Agents, LangGraph and LangSmith

Before work on the Deep Agents adapter, load the skill `langchain-build-agent` (`.agents/skills`), and for
tracing `langchain-agent-tracing`. They send you to the official documentation: `.mcp.json` names the two
servers, `langchain-docs` and `langchain-reference`. What was learned of the package's documentation and
tooling at the pin's move is in specification 06's folder, `notes/deep-agents-docs-and-tooling.md`.

## Who builds, and what a session may spend

Only frontier models build Mission Control: Fable 5.2, Opus 5.5 and GPT 6 Astra 6.2. A session on a smaller
model says so and stops before it writes code.

The owner authorizes the coding session and its delegated agents to use the owner's actual frontier-model
credits through the configured coding-agent accounts for implementation and review. When the owner chooses
a model or reasoning level for a session, follow that choice. For live Mission Control workflows, use the following provider and spending policy.

| Live workflow run | Authorized spend |
| --- | --- |
| Small proof or part of a workflow | Up to a few dollars, as the issue's budget says. |
| Later, a full stage-graph workflow variation | Budget $15-$20 per complete variation run, with a $20 ceiling. |

The model factory builds two vendors, OpenAI (`kind: vendor`, `vendor: openai`) and Anthropic
(`vendor: anthropic`). A `vendor` or `gateway` model item names its `key`, a secret of the tenant's
store (MCB-28, spec 10 section 7.5): the owner stores it once with
`missionctl access secret put --name openai_api_key --hosts api.openai.com --json`, the value on standard
input, never on the command line. The work process resolves the key from the store once in each
session activity; no process reads a key from its environment, and the check refuses a model whose
key the store cannot give (`SECRET_NOT_GRANTABLE`). The second OpenAI project is a second secret
(`second_openai_api_key`) that a model item names. How to seed a vendor run:
[the feature maps](../features/README.md), "A run on a vendor model". Workflow subagents may use the
same model or a slightly less capable one suited to their role. Include their calls in the run's
budget.
Acceptance gates use the scripted model at zero provider cost. Read back the actual cost of
each paid run and record it in the issue completion and handoff.

### Paid fixture transcripts (SD-179)

Every paid fixture gets a readable transcript, including a one-call probe, a partial workflow
and a failed or interrupted run. Keep the fixture objective, run ID, stage outcomes, recorded
messages, tool arguments and results, submitted outputs, and model usage together. Link the
transcript beside its receipt in the issue completion and handoff. Mark unavailable bodies
and unresolved costs. Export before stopping a disposable installation. After an interrupted
run resumes, refresh the same run's transcript.

From the runtime checkout, with the run's Mission Control profile, `./dev evidence` writes the
transcript, every output reopened and re-hashed, and a receipt into one folder (`tools/dev/runs.py`,
around the exporter `tools/record/paid_transcript.py`). Choose a destination in the issue ledger.
The optional priced receipt supplies the reconciled cost.

`transcript.md` and `transcript.jsonl` use the same paged public reads. Each JSON line
identifies one entry by run, position and address, including checkpoint positions without
private handles. Look for the parent's `subagent_call` or `subagent_spawn` and `subagent_wait`
tool calls, then follow `/sub:<name>` for the assignment, replies, tool activity and
`skill_loaded` receipts. Shell entries pair commands with captured output. Workspace file
entries identify the path, size, hash and authorized entry address without copying file bodies.
Inspect missing bodies, redaction, and session gaps independently of the export hashes.

The [reader profile example](../tests/conformance/providers/fixtures/terra-reader@1.yaml)
names a model, a skill and an MCP server by exact ref. The stage must already grant those
capabilities. Named children see skill names, descriptions and paths from their own sealed
subset. Loading instructions requires a file read. This scopes discovery only. A shared
sandbox still shares files and shell access. The example does not install a profile.

```text
./dev evidence RUN_ID --profile PROFILE --objective "What this fixture proves" --out DIR --receipt RECEIPT.json
```

Give near-full and full stage-graph variations on real inputs priority in the index. Name the
variation, the route it actually took and where to open the outputs. Include smaller proofs as they run.
[Transcript locations and receipts](../evidence/paid-runs/README.md)

<a id="feature-maps"></a>
## Feature maps and runners, step by step

A step's feature maps (`features/<map>.toml`, written into `.md` by `./dev docs`) and its `./dev`
runners are made when its parts near full function, by the last issue before that step's gate, and
never before the part works: a map of what does not run yet would describe intentions, not code. That
issue also re-runs the operability bench (`tools/search/bench_operability.py`, its cases in
`tools/search/cases/operability.yaml`), adds the step's questions to it, and moves its baseline only
with the change that explains the move. A blind agent, given only `AGENTS.md` and the questions,
answers them on the running stack; its misses are that issue's fix list (MCB-16 did this for steps 1
and 2: `features/spine.md`).

## The two passes after a commit

**During the operation-domains refactor**, the project hook files for Claude Code and Codex are
removed. Sessions maintain documentation by hand. Keep `DEV_SECOND_PASS=off` in the user
environment and in `.claude/settings.local.json` during the refactor.

When the refactor is finished and automatic review is wanted again, restore the declarations with
`git restore --source=bb3e896b -- .claude/settings.json .codex/hooks.json`, commit them, then
remove `DEV_SECOND_PASS` from both locations and start a new session.

With automatic review enabled, the two passes work as follows.

1. **Git's pass, with no model**, for every commit by any tool or person: the `post-commit` hook runs
   `tools/hooks/commit_owed.py`. It writes what the commit leaves owed into the owed queue
   (`.ledger/owed/<repository>/`): a document that names a path the commit deleted, renamed or changed a good
   deal; `./dev docs` to run again when a home of `src/` or `packages/` is gained, moved or lost (the code
   map); code changed with no file under `tests/` changed beside it. For a commit of documents, generated files, formatting or waiting paths it writes nothing.
2. **The second pass edits documents and reports test gaps.** Claude Code starts Sonnet 5.5 from
   `.claude/settings.json` with a $0.50 limit. In a Codex shell (`CODEX_THREAD_ID` set), the installed
   Git hook records the session and exact commit in the queue. The trusted project hook in
   `.codex/hooks.json` starts `codex exec` on GPT-6.2 Sol after the shell call finishes. Both use
   `tools/hooks/second_pass.py` and the same review prompt, disable child hooks, and leave edits
   uncommitted. The Codex child gets a 15-minute timeout and returns exact replacements. The hook
   checks them against the current documents, applies them, and runs the document writers when owed.
   Codex CLI has no equivalent dollar cap. Review the project's hooks in Codex with `/hooks` for
   delivery after a commit, at the next prompt, or when a session starts.
   If the shell suppresses Git hooks, the Codex hook records HEAD before a `git commit` command and
   uses the reflog afterward to classify commits the command produced.

Both automatic reviewers receive [the commit review criteria](../tools/hooks/review_criteria.md)
and [the document and test instructions](../tools/hooks/second_pass_prompt.md). Both also receive the
[retrieval skill's commit-review procedure](../.agents/skills/retrieval-testing/references/commit-review.md)
directly in the prompt, as does the optional direct reviewer. Each uses its current session. Codex additionally
receives the committed diff, current document excerpts and a JSON replacement schema. The
`./dev review <issue>` command includes the same criteria in its three manual issue briefs.
The classifier skips ordinary document-only commits. If a checkout also installs a review of
every commit, use `python tools/hooks/direct_review.py <sha> <report-path>` from its repository
root. This optional read-only reviewer uses the shared criteria and both opt-outs.

What this asks of you: when the report says it edited documents, read the diff and commit them with your next
commit. Its lines under TESTS are a report, not a change: you decide which test earns its place. A commit made
by hand normally waits in the queue.

### Choose the second-pass reviewer

By default, commits from Claude Code use Sonnet 5.5 and commits from Codex use GPT-6.2 Sol.
To choose a reviewer explicitly, run one of these commands in PowerShell before starting the
coding CLI. The setting applies to the reviewer for new commits made from that shell.

| Reviewer setting | PowerShell command |
| --- | --- |
| Claude Code with Sonnet 5.5 | `$env:DEV_SECOND_PASS_BACKEND = 'claude'` |
| Codex CLI with GPT-6.2 Sol | `$env:DEV_SECOND_PASS_BACKEND = 'codex'` |
| Restore automatic selection | `Remove-Item Env:DEV_SECOND_PASS_BACKEND -ErrorAction SilentlyContinue` |

For a manual review, pass `--backend claude` or `--backend codex` to the second-pass script.
For example, from the repository root, this reviews only the current commit with Sonnet 5.5
if it has a pending queue entry:

```powershell
python tools/hooks/second_pass.py --commit (git rev-parse HEAD) --backend claude
```

To process **all pending entries** for this worktree with Sonnet 5.5, use
`python tools/hooks/second_pass.py --drain --backend claude`.

To leave a commit out, end its message with the trailer `Second-pass: skip`. To switch both passes off for a
shell, set `DEV_SECOND_PASS=off`. The Git hooks are installed by `./dev setup`, with the `pre-commit` hook
that runs `./dev check` and the `commit-msg` hook.

The passes are a net, not the contract. The three reviews at a major commit and the issue's "Done when" still
decide whether the work is complete.

## The first minute

1. Read `AGENTS.md`, this page, and both tools' `build/STATE.md` in the ledger with the newest handoff of each.
2. Open the issues' page. Take the first issue that is neither closed nor claimed and whose blockers are closed.
3. Write `claim.md` in `.ledger/<your side>/build/MCB-<n>/`: your tool, your model team, your working tree,
   the time.
4. Before a paid or remote call, run the readiness probe.

## Run the unit tests and type checks before you commit

Before a commit, test the change offline with `./dev check` in the configured clone: the unit
tables, repository checks, the enforcers of `tools/quality/` and their planted violations. It needs
no stack and no network, and the `pre-commit` hook runs it on the staged tree (unstaged edits are
set aside while it runs, so stage everything the change needs). `./dev check types` runs the strict
mypy enforcer on its own. Both return zero on success. What runs against the stack instead:
`./dev accept <key>` walks a specification's acceptance file on the running local stack
(`./dev up`), and the feature maps' runners or `./dev disposable` give integration evidence
([features/README.md](../features/README.md)).

While we move fast (John, 2026-12-10), a name a change adds on purpose is recorded with `./dev canon
adopt` in `canon-local.toml` rather than waiting on a canon change, and a rule listed in
`tools/quality/notices.toml` (today `directives.touched`) prints `notice:` lines without failing. Both
are explained, with how to tighten a rule again, in [Changing the rules while we move fast](CHECKS.md).

## When a session stops

Write a handoff in `.ledger/<your side>/build/handoffs/`, in the shape of `.ledger/HANDOFF-TEMPLATE.md`: where
the issue stands, what is half done, the exact next command, what broke, what waits for the owner, what was
spent. When an issue closes, what must last goes into the issue's section "Completion" and into
`docs/HANDOFF.md` here, and `STATE.md` on your side is brought up to date.
