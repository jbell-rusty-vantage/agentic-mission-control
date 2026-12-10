# Fixture B: two stages, context transfer — completed and accepted (2026-12-10)

Run `4cf5bd6e-e684-520f-a410-eb5884f86f46`, approved by John, started 18:00:53Z, ended 18:01:38Z,
`completed`, both outputs accepted on attempt 1. Composed, submitted, started and watched by a
Claude Code subagent (Opus 5.5) with the coordinator skill and an agent credential, through
Mission Control operations only ([call-log.jsonl](call-log.jsonl), [manifest.yml](manifest.yml)).
Evidence by `./dev evidence`: [run/transcript.md](run/transcript.md), [run/receipt.json](run/receipt.json),
outputs by hash in [run/outputs/](run/outputs/) (no hash disagreed).

## What ran

| Stage | Model calls | Tools | Output |
|---|---|---|---|
| `research` | 5 (Opus 5.5) | `tavily_search` ×2, `tavily_extract` ×4 | `answer`, 1,597 B, `sha256:c983fcc0…`: v1.28.0 of the Temporal TypeScript SDK with its notable changes, every claim followed by a URL |
| `brief` | 4 (Opus 5.5) | `read_file` ×1 (sandbox) | `brief`, 672 B, `sha256:b28c81da…`: three bullets, URLs kept, "Copies matched: yes" |

Every URL the answer cites (5) appears in the research stage's Tavily calls and results; the
brief's 3 URLs are all from the answer.

## What stage 2 received, and how it was placed

`brief` binds `research.answer` twice. The record shows:
- **inline** (`answer_inline`): the whole answer text in the session's first message, under
  `Input answer_inline:` (entry `brief/attempt:1/session:1/entry:2`).
- **file** (`answer_file`): the first message names it as `File answer_file: /inputs/answer_file/answer`.
  The agent read it with `read_file` (7 lines). The `input_opened` entry (`entry:16`) records
  path `/inputs/answer_file/answer`, placement `file`, revision `67fc08b2…` and hash
  `sha256:c983fcc0…`, which is exactly `research.answer`'s accepted output.

So both placements delivered the accepted output unchanged: inline into the window, and as a
file in the sandbox that is opened on demand and recorded when opened. The agent's own comparison
agreed ("Copies matched: yes").

## Cost

Recorded usage: 9 model calls, 186,710 input tokens of which 129,473 were cache reads, and 3,199
output tokens. At Opus 5.5's $4 / $20 per MTok (cache reads $0.20), that is about **$0.32–0.38**
(the range is cache-write pricing), plus 6 Tavily calls. No money ceiling: one needs a sponsor
policy, which only the signed-in page can set (not built), and spending is not metered.

## What the coordinator could not do

The subagent's `list_entries` calls returned ENTRY_NOT_FOUND, though the record holds 108 entries
(read here with the owner's `./dev record`). It addressed attempts as `research:1`; the record's
addresses are `research/attempt:1/session:1/entry:N`, a grammar neither the skill nor the refusal
states. Its tool calls, usage and inputs were therefore invisible to it; this note supplies them.
