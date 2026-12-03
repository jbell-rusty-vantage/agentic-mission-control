# The search's cases

The cases of `./dev search` (`tools/search/search.py`; 02, 7.4; R-02-64).

| File | What it is |
| --- | --- |
| `questions.yaml` | **The cases of known questions**: each a question a session asks before it reads code, and the one entry of the corpus that answers it, which the search must rank within the first `within` results. They are one check, `tests/checks/test_search_cases.py`, which runs inside `./dev check` only when a file of `tools/search/` differs from the base of 7.3. A case marked `specifications: true` runs only where `DEV_SPECS_DIR` is set |
| `queries.json`, `baseline.json`, `baseline-before.json` | Today's retrieval bench (84 cases), moved here in place by 17.3, with `tools/search/bench_retrieval.py`. Its cases name concept pages of `docs/knowledge/` and module `AGENTS.md` guides, which 17.3 deletes, so they measure nothing of the target's documents; it gates nothing. Kept until John rules on it (02's build questions, entry 49) |

## The rules of `questions.yaml`

1. A case names an entry the repository keeps: a document of `docs/`, an `AGENTS.md`, a row of `canon/`, or, marked
   `specifications: true`, a specification `specs/mc/<key>.md`. Never a page 17.3 deletes.
2. Do not reword a case to make it pass. A failing case names a gap of the documents or of the search; mend that.
3. A case is added when a session asked a question the search did not answer.
