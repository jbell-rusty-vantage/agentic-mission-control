# Projection template

Copy the headings; replace the example bodies. The examples are shaped like this repository
(`src/mission_control/`, a new operation of the registry, here a person cancelling a run) so the
level of detail is visible; they are not a design and decide nothing.

````markdown
---
type: Specification
title: "<TOPIC>: architecture projection"
description: "<one sentence: what is being built, for which decisions, as which modules>"
tags: [mission-control, projection, <area>]
---

# <TOPIC>: architecture projection

**Status:** draft <date> · accepted <date> · as built <date>. Decisions: `FV-D<n>`, `SD-<n>` (read each with `./dev why <id>`). Issue: `MCB-<n>`.

## 1. Goal

<the owner's words, verbatim, then one sentence of restatement>

## 2. Module map

| Module | Layer | Interface (one line) | Hides | Refuses |
| --- | --- | --- | --- | --- |
| `application/engine/run_cancel.py` (new) | application | `cancel_entry(service) -> OperationEntry` | the decision row and the signal to the run's workflow | a run already ended (`RUN_NOT_ACTIVE`), a caller that is not a person (`PERSON_ONLY`) |
| `domain/engine/scheduler/scheduler.py` | domain | `decide(state, events) -> Decisions` (existing) | how a cancel ends each unit | - |
| `adapters/postgres/postgres_run_ledger.py` | adapter | `cancel(run_id, actor) -> CancelRow` | the contract function call | a contract refusal, passed through with its code |

## 3. File tree

```text
src/mission_control/
├── application/engine/
│   └── run_cancel.py            new: the operation entry and its service (deep module)
├── adapters/postgres/
│   └── postgres_run_ledger.py   changed: calls the contract function cancel_run
packages/mission-control-db-contract/
└── functions/cancel_run.sql     new: writes run_journal and run_head; a schema cut (§7)
tests/tables/run_cancel/
└── test_run_cancel_table.py     new: the refusal cases of §8
tests/acceptance/test_05_engine.py   changed: a criterion that cancels a held run on the stack
features/spine.toml              changed: the part "Follow the run" names cancel_run
```

## 4. Interfaces

```python
@dataclass(frozen=True)
class CancelRequest:
    """A person's request to end a run before its units finish."""
    run_id: UUID
    reason: str


def cancel_entry(service: RunCancelService) -> OperationEntry:
    """The registry's entry for `cancel_run`: an act, person only, on the API, CLI and MCP.
    Its facts (summary, schemas, principals) are what every surface is generated from (SD-89)."""
```

## 5. Dependency chain

```text
interfaces/http/api_binder.py  (generated route /v1/acts/cancel_run)
  └─► application/edge/operation_dispatcher.py                (interfaces call application)
        └─► application/engine/run_cancel.py                   (the entry's handler)
              ├─► application/ports/run_ledger_port.py          (application depends on the port)
              └─► domain/engine/scheduler/*                     (pure decisions; no I/O)
adapters/postgres/postgres_run_ledger.py ──implements──► RunLedgerPort   (adapters implement ports)
domain/*  imports: stdlib and mission_control.domain only     (./dev check imports)
```

## 6. Sequence

`missionctl cancel_run --run-id RUN_ID --reason TEXT` → `POST /v1/acts/cancel_run` → the
dispatcher verifies the caller is a person → `run_cancel` → the contract function `cancel_run`
(one transaction) → the next tick reads the journal and ends the units → `show_run` reads
`ended`, result `cancelled`.

## 7. Data and migrations

| Table / function | Change | Contract | Schema version |
| --- | --- | --- | --- |
| `cancel_run` | new function, writes `run_journal`, `run_head` | `packages/mission-control-db-contract/functions/` | a cut: `./dev cut schema <version>` |

## 8. Seams and tests

| Seam | Test | Catches | Misses |
| --- | --- | --- | --- |
| the entry's refusals | `tests/tables/run_cancel/test_run_cancel_table.py` | an agent cancelling; a cancel of an ended run | the engine's reaction |
| the stack | `tests/acceptance/test_05_engine.py` (`./dev accept 05-engine`) | a held run ends `cancelled`, its units settle | a vendor model's behaviour |

## 9. Record and observability

The journal row and its event; `./dev watch RUN_ID` shows the run end `cancelled`; `./dev record
RUN_ID` shows each unit's settlement.

## 10. Non-goals and open questions

- Non-goal: <what this projection deliberately leaves out>
- Open: <question> → `grill-with-answers`, or the specification's `BUILD-QUESTIONS.md`

## Conformance (as built <date>)

| Projected | As built | Why |
| --- | --- | --- |
| `cancel_entry(service)` | `cancel_entry(service, *, clock)` | the decision row needs a time; injected to keep the handler pure |
````
