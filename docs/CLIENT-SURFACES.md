# Client surfaces: modelling the best of Claude Code and Codex in Mission Control

**Status:** proposal and intake plan. The reference screenshots and descriptions are still to come from John. Nothing
here is built.

**Where the client lives:** the web and desktop client is owned by a neighbouring repository (`platform/mission-control-web`,
see `AGENTS.md`). This repository owns the operations the client calls. This document records what the client should
model and which operations already back it, so the two repositories agree.

## The principle

An agent session inside a workflow stage is the same kind of thing as a top-level, user-facing agent session. A person
should be able to open any stage session, watch the conversation as it happens, and steer it, whichever provider runs
it. The client should therefore have one session view, used for the top level and for every stage, with the stage's
address and attempt shown as context rather than as a different screen.

## What already backs this

Steering a running unit is the operation `control_command` ([control chapter](operations/control.md#control_command)):

| Part | What exists |
| --- | --- |
| Target | `{run_id, address, attempt, generation}`, as `run_units` shows them. A stale target is refused `TARGET_CHANGED`, a missing one `TARGET_UNAVAILABLE`. |
| Kinds | `tell`, `add_context`, `interrupt`, `relay`, `pause`, `resume`, `stop`, `raise_budget`. |
| Receipt | The reply gives a command id and a position. `control_command_show` reports whether it was delivered and applied. |
| Files | `control_add_context` attaches files to a running unit. |
| Idempotence | The same request id returns the first receipt. A different command under the same id is refused. |

[MISSION-RECORD](MISSION-RECORD.md) already says how to judge steering: record the addressed attempt and the position
shown before an action, compare acceptance, claim, application and the actual session record, and never treat an
accepted command alone as proof of delivery. The client should show those states rather than a single "sent".

**Queue versus steer.** John describes several strategies for getting a message into a running session, including queuing
a message and steering it. Which of the kinds above, or which provider behaviours, correspond to each strategy is not
settled in this document. Confirm the mapping with the code in `src/mission_control/application/engine/steering.py`
and the provider adapters before designing the control.

## Intake: how reference behaviours get captured

John will go through Claude Code and Codex on each surface (command line, web, desktop), pick the fundamentals and the
features he finds most valuable, and upload screenshots with a description of each. Each one becomes a row:

| Field | Meaning |
| --- | --- |
| Tool and surface | For example Codex on desktop. |
| Behaviour | What it does, in one sentence, in John's words. |
| Screenshot | File name. |
| Why it matters | What makes it valuable in daily use. |
| Mission Control equivalent | The existing operation or read that would back it, or none. |
| Gap | What is missing in the operations, the client, or both. |
| Applies to | Top-level session, stage session, or both. |

Keep the table in a file beside this one once screenshots arrive, and store the images with it. Do not describe a
behaviour from memory. Describe only what a screenshot or John's note shows.

## Rules for modelling a behaviour

1. Build it once for the session view and reuse it for stage sessions. A stage-only variant needs a reason.
2. Show the addressed unit, attempt and generation near any control that acts, and refresh on `TARGET_CHANGED` before retrying.
3. Show delivery truthfully: accepted, claimed, applied, and what the session record shows.
4. Keep the approval boundary. Launch approval stays with a person on the approval page. Steering must not become a
   route around it (see `AGENTS.md`).
5. Provider differences should appear as labelled capabilities, not as different layouts.
6. Reads an agent makes stay bounded. A session view must not load an unbounded transcript.

## Open questions

- Which steering strategies exist today per provider, and which are available for a stage session mid-turn?
- Does the client need a live stream of a stage session, and does one exist behind the page reads today?
- Which surface (web or desktop) should get each behaviour first?
- Where do the screenshots and the behaviour table live, in this repository or in the client's?

Tracking for this work belongs in the private design tracker named in `AGENTS.md`, not in this repository.
