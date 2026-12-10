# Unit 1 — codification refinements, 2026-12-09 (run 3)

For John. Unit 1 of the session that followed
`HANDOFF-2026-12-09b-refinements-and-paid-fixtures.md`, after you accepted the recommendations
(recorded as FV-D267; the compose ruling of the same day as FV-D266).

**Done when** (written before the work): `./dev docs` is clean, `compose` is in the coordinator
skill's references, and a rerun of the retrieval run writes steps 19–21 to real files. All three
hold. `./dev check` passes. `./dev accept 03-manifest-and-compiler` passes 18 of 18 built criteria
and `./dev accept 08-agent-configuration` 10 of 10 (evidence in `evidence/acceptance/`).

## What changed

| Change | Where |
|---|---|
| `instruction_part:deep-research@2` no longer asks for the internal-comms skill, which the seed does not hold. A changed item is a new version: both deep-research agent profiles and all seven seed workflows moved to @2 and were republished; every @1 is retired. Search shows only @2 (268 rows, as before). | `deployments/component-seed/`, `deployments/workflow-seed/`, receipts `evidence/seed/*-2026-12-09b.json` |
| `orient` now says how a stage receives each input placement (`inline`, `file`, `reference`, `select`, `absent`) and what `submit_output` takes for each output form. A table test fails if a form or placement is added without a line. | `domain/catalog/workflow_outline.py` (`PLACEMENTS`, `FORMS`), `application/catalog/navigation.py` |
| The coordinator skill teaches orient → find → describe → compose → submit → a person approves → start → watch, the author's direct searches, and line-located findings. Its references now include `compose`. | `skills/mission-control-coordinator/`, `tools/dev/coordinator_skill.py` |
| The retrieval run writes portable file names. Run 2 lost steps 19–21: a `:` in a name sent the content to an NTFS stream that git never saw, leaving three empty files (now removed). | `tools/fixtures/graph/retrieval_contract_run.py` |
| A refusal shortened to fit the 8,000-character reply kept no line or column (acceptance 03, AC-12). It keeps them now. | `application/authoring/draft_check.py` |
| AC-19's scope input did not match its own pinned schema, which `submit` now enforces. Test data fixed. | `tests/acceptance/test_03_manifest_and_compiler.py` |
| The canon names the new reply fields (`orient` patterns, placements, forms; `validate` locations; `publish_workflow` manifest; `compose`). | specifications `d04b1c7`, canon pull `70a36cf9` |
| Housekeeping from earlier commits: two report scripts marked executable, one file formatted, one type error. | — |

## Run 3

[run/](run/): the same 43 steps as run 2, on the @2 seed. Steps 19–21 are now real files. Every
outcome matches run 2: the deep-research fixture and the 7 seed workflows pass; the broken,
missing-callee and operator-field cases are refused at the same lines. The locks differ only
because the profiles moved to @2.

## Not done in this unit

- The pattern filter, feature-kind facet, skill collections and subagent seed workflow wait for one
  schema cut after the paid fixtures (FV-D267).
