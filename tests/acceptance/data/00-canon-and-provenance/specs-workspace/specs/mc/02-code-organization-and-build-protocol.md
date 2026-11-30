# Code organization and the build protocol

## 4. Requirements

<a id="req-naming"></a>
### C. Naming in code

- **R-02-15** (G) A name, a contract field or a state must exist in code only if it is in the canon's data files, with the canon's spelling. (FV-D149; FV-D160)

## 7. Deep modules

<a id="a7"></a>
**A7. The directive table and its check.**

```toml
# directives.toml: one table for each directive this repository owns (FV-D135 EM-36)
[[directive]]
id = "SD-26"
rule = "Mission Control's database is written only through functions the contract package owns; no application code holds a write statement, and the runtime login holds no table write grants"   # the register's words, whole
paths = ["src/mission_control/**"]
enforcer_kind = "lint"            # architecture | types | lint | runtime | test   (FV-D135 EM-37)
enforcer = "./dev check sql"
test = "tests/enforcers/sql/string"
state = "enforced"                # enforced | unenforced | waived
waiver = ""                       # required when state is "waived": the id of the decision that waives it
```

```python
def check_directives(table, guide, baseline, changed_paths):
    # table: directives.toml. guide: AGENTS.md. baseline: tools/quality/directives-baseline.json.
    # changed_paths: in the hook, the staged files; in CI, the files the pushed commits change; at a gate, the
    # files that differ from the tag of the step before; by hand, the files that differ from `--base <commit>`.
    # 1. `keys`: every row has all eight keys; `enforcer_kind` is one of the five; `state` is one of the three;
    #    the pair (`id`, `enforcer`) is unique. A directive two rules hold has two rows; an unenforced one has
    #    one row, with an empty `enforcer`.
    # 2. `enforced`: a row with state "enforced" has `enforcer` and `test` set, and the test path exists.
    # 3. `waived`: a row with state "waived" has a decision id in `waiver`, of the form `FV-D<n>` or `SD-<n>`.
    #    `paths` is never empty. No row of the table at the base is missing from the table. The base
    #    is the commit before the change that is checked: in the hook, `HEAD`; in CI, the commit before the
    #    pushed ones; at a gate, the tag of the step before; by hand, the commit `--base <commit>` names.
    # 4. `guide`: the text between the lines `<!-- directives:begin -->` and `<!-- directives:end -->` of
    #    AGENTS.md equals the table rendered from the data: a Markdown table with the columns Id, Rule,
    #    Paths, Enforcer, State, one row for each directive, in the order of the file.
    # 5. `count`: count(state == "unenforced") equals baseline["unenforced"]. The committed baseline is never
    #    higher than the one at the base, but for the rows a change adds for a specification newly
    #    built (ids the table at the base lacked): it may rise by exactly their unenforced number.
    #    Otherwise the count only falls, and the file falls with it (SD-158).
    # 6. `touched`: for each row with state "unenforced", if a path of `changed_paths` matches the row's
    #    `paths`, the change must also move the row to "enforced" or "waived" (FV-D135 EM-38).
    # Each failure is one line that names the rule and, where one row is at fault, the directive's id.
```

A register row moves from the interview's register to this table when a specification is built, with the state
its section 16 gives it; at step 1 the rows are those of 01's and 02's section 16. The row's states and
transitions are [section 6](#s6-directive-row).

<a id="a8"></a>

## 19. Open items and limits

<a id="s19-open"></a>
### 19.1 Open items

| Id | What | Owner | Blocks |
| --- | --- | --- | --- |
| O-02-1 | The canon's rule and tooling: which names count and how they are read from code; how the canon's data files arrive in `canon/`; the canon's tooling taking over from `./dev docs` the generation of `feature_keys.py`; the generator of the machine tables **Answered by 00**: the rule of names in its section 7, the pull that brings the files into `canon/`, and the three generators, which read `canon/` alone | 00 | The `canon` enforcer; R-02-50 |
