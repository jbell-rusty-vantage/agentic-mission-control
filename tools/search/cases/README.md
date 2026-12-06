# The search's cases

The cases of `./dev search` (`tools/search/search.py`; 02, 7.4; R-02-64).

| File | What it is |
| --- | --- |
| `questions.yaml` | **The cases of known questions**: each a question a session asks before it reads code, and the one entry of the corpus that answers it, which the search must rank within the first `within` results. They are one check, `tests/checks/test_search_cases.py`, which runs inside `./dev check` only when a navigation source differs from the base of 7.3 (`NAVIGATION_INPUTS` in `tools/dev/dev_check.py`: `tools/search/`, `tools/canon/`, `tools/dev/`, `docs/`, `features/`, `README.md`, every `AGENTS.md`, `.sdlc/modules.json`, `canon/` and the acceptance files). A case marked `specifications: true` runs only where `DEV_SPECS_DIR` is set |
| `operability.yaml`, `operability-baseline.json` | **The operability bench** (`tools/search/bench_operability.py`; MCB-16): the owner's questions of how to start, drive, test and find Mission Control, each scored on route (the search ranks an answering page), reach (its commands, paths and facts are on that page or in `./dev`'s help) and valid (each command parses, each path exists); fifteen screening cases and five held-out paraphrases that judge and never guide. `tests/checks/test_runners_and_maps.py` runs it in every `./dev check` and fails below the baseline, which moves only with the change that explains it. The old retrieval bench (`bench_retrieval.py`, `queries.json`), whose cases named deleted pages, was deleted on John's word of 2026-12-04 (02's build questions, entries 49 and 72) |

## The rules of `questions.yaml`

1. A case names an entry the repository keeps: a document of `docs/` or `features/`, an `AGENTS.md`, a row of `canon/`, or, marked
   `specifications: true`, a specification `specs/mc/<key>.md`. Never a page 17.3 deletes.
2. Do not reword a case to make it pass. A failing case names a gap of the documents or of the search; mend that.
3. A case is added when a session asked a question the search did not answer.

A case is `words` (the question as a session asked it), `answer` (the one entry: a path, a
`path::test_name` acceptance node, or `canon/<file>#<name>`), `within` (the rank it must reach),
and optionally `specifications: true` and `contains: [...]` (texts the answering passage must hold,
so the right page cannot pass for the wrong reason).
