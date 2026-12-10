# Changing the rules while we move fast

We are in startup mode (John, 2026-12-10): names and code change often, and the checks must not make
every change wait on another repository or on a ruling. Every rule stays. What changes is that two of
them have a recorded, reviewable path forward, in this repository, one command each. Nothing here is
automatic: each step is a command you run and a diff you review.

## New names: `canon-local.toml`

`canon.name` (`tools/quality/canon.py`, `tools/canon/names.py`) holds every name the code declares to
the canon: operation names, request and reply fields and refusal codes of the registry's snapshot
(`.generated/registry.json`), the contract package's tables, columns, functions, reads and
`CHECK ... IN` members, and the public `Literal` and `StrEnum` members under
`src/mission_control/domain/`. `canon/` is copied byte for byte from the specifications repository by
`./dev canon pull`, and `canon.source` holds it to `canon/SOURCE.toml`; never edit it by hand.

`canon-local.toml`, at the root beside `canon/`, is the local addendum: names the code adds on purpose
that the canon does not hold yet, each with its class, its object for a field, why, and the date it
was added. `canon.name` holds the code to `canon/` and to this file.

**When you add a name on purpose** (a new operation, field, table, column, member, refusal code):

1. Make the names exist. For the registry's names, write the snapshot first:
   `./dev docs --snapshot`, since the rule reads `.generated/registry.json`.
2. Run `./dev canon adopt --why "MCB-<n>: <what the names are for>"`. It appends one entry for each
   name the rule fails that the canon holds in no spelling, and prints each one. `--dry-run` prints
   without writing. Run twice, it adds nothing.
3. Read the diff of `canon-local.toml`. Every entry should be a name you meant to add. An entry you
   did not expect is a typo or a leftover in the code: fix the code, delete the entry, run it again.
4. `./dev check canon` is silent. Commit `canon-local.toml` with the change that adds the names.

**A name the canon writes another way is never adopted.** When the rule says "is spelled another way;
the canon writes X", the code takes the canon's spelling. `./dev canon adopt` says how many such lines
remain. When `canon.name` fails, it prints a hint on stderr that points here.

**Carrying names upstream.** `./dev canon owed` prints the entries by class: what a later canon change
in the specifications repository should add. After that change is published, `./dev canon pull` drops
each entry the new canon holds, writes `canon-local.toml`, stages it with the rest of the pull and
prints a line for each entry dropped. An entry the canon now writes another way is dropped too, so the
rule then asks the code for the canon's spelling. An entry for a name the code no longer declares can
be deleted by hand.

## Rules that report without failing: `tools/quality/notices.toml`

Each enforcer of `tools/quality/` reads `tools/quality/notices.toml` from the root it checks. A
violation of a rule listed there is printed on stderr after `notice: `, followed by one line per rule
with its count, and does not fail `./dev check` or the `pre-commit` hook. Every other rule fails as
before. A rule that no enforcer has, or a file that does not parse, stops the check with exit 2, so a
typo loosens nothing. The planted violations under `tests/enforcers/` have no such file and fire as
they always did.

Today it lists one rule: `directives.touched`. An edit to a path that an unenforced row of
`directives.toml` names is reported, not refused. Record in the issue's or the unit's state the
governed paths you edited. Enforcing a row where that is cheap and honest is still welcome.

**To make a rule a notice**, add one entry, with John's decision behind it:

```toml
[[notice]]
rule = "<enforcer>.<rule>"   # as `./dev check <enforcer> --rules` names it
why = "who decided, when, and what still holds"
since = "YYYY-MM-DD"
```

**To make it fail again**, delete the entry. Do this as soon as the reason is gone.

## What does not loosen

- No rule is deleted and no planted violation changes; a notice is still printed on every run.
- `tools/quality/waiting.toml` still only shrinks (`waiting.grown`).
- The count of unenforced directive rows still only falls (`directives.count`).
- `canon/` still changes only by `./dev canon pull` (`canon.source`).
