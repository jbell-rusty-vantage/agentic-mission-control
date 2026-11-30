# Where provenance is

<a id="start"></a>
## 1. Start here

This page says where the reason for anything in this repository is written, what you are given with an issue, how
an id is read, what you may open, and what you never read.

<a id="authority"></a>
## 2. The order of authority

The order of authority is answers, then specifications, then code: today's code is evidence for the gap and never
a limit on the target, and where code and an accepted answer disagree, the code changes.

The words are the canon's, in `canon/`: a name in code is a name of the canon, in the canon's spelling.

<a id="given"></a>
## 3. What you are given

With an issue you are given the issue, the specification section it names, the canon's data files, the page that
says where provenance is, which is this page, and the ledger.

You can build the issue from these without opening the interview.

The directive table, `directives.toml`, is a file of the repository, which you find as you find any other.

<a id="ids"></a>
## 4. How an id is read

These are the forms of id that `./dev why <id>` opens.

| Form | Example | What it names | Where it resolves |
| --- | --- | --- | --- |
| `FV-D<n>` | FV-D130 | A decision of John's, with his words | `sessions/FV-S1/ANSWERS.md#decisions` |
| `ST-<n>` | ST-91 | A statement of John's, kept whole | `sessions/FV-S1/ANSWERS.md#statements` |
| `SD-<n>` | SD-158 | A directive of the register | `sessions/FV-S1/DIRECTIVES.md#register` |
| `<FAMILY>-<n>`, the family one of `EX`, `SG`, `SN`, `TO`, `CP`, `EH`, `RT`, `EM`, `PG`, `KS`, `LV`, `OF`, `RQ` | EX-7 | A question of an accepted proposal, and the decision that answered it | `sessions/FV-S1/*-PROPOSAL.md`, `FINAL-QUESTIONS.md` |
| `<SHARD>-D<n>` | T2-D5 | A ruling of the synthesis | `sessions/FV-S1/synthesis/RULINGS.md` |
| `R-<kk>-<n>` | R-02-15 | A requirement of specification `kk` | `specs/mc/<kk>-<slug>.md`, section 4 |
| `O-<kk>-<n>` | O-02-1 | An open item of specification `kk` | its section 19 |
| `<kk>:AC-<n>` | 01:AC-5 | An acceptance criterion of specification `kk` | its section 18 |
| `<kk>:A<n>` | 02:A7 | An algorithm of specification `kk` | its section 7 |
| `<kk>:<ruling id>` | 01:R-B | A ruling of specification `kk` itself | its section 3 |
| `MCB-<n>` | the id of an issue | An issue of the build | `specs/issues/<specification key>/MCB-<n>-<slug>.md` |

A criterion, an algorithm and a ruling of one specification are written with that specification's number, as
01:AC-5, 02:A7 and 01:R-B; written bare, `./dev why` refuses them and says how to write them, as it does any id of
a family the table does not name.

A bare `D-<n>` is a decision of a session, read with that session named beside it, as law 8 writes VER-S1, D-116;
`./dev why` does not open it. `SD-<n>` is always a directive of the register; the system design's own decisions
are written as the system design's decision n.

<a id="open"></a>
## 5. What you may open

You may open any id of these forms that a specification or your issue cites, with `./dev why <id>`, which prints
the row the id names and nothing else.

Find a word, and the row of the canon that holds it with the ids that decided it, with `./dev search <words>`.

You do not browse the sources.

<a id="never"></a>
## 6. What you never read

You never read the interview's working material: research notes, gather notes, working outlines, checks, rulings
files, change lists, packets and drafts.

You never read today's hand-written documents.

You never read a copy of the canon but `canon/`.

<a id="short"></a>
## 7. When the canon or a section falls short

When your code needs a name the canon lacks, stop that part, write the name and why in your side of the ledger, and
go on with the rest. Never add the name yourself, and never edit `canon/`.

When the specification's section cannot answer, write the question in the specification's `BUILD-QUESTIONS.md`, go
on with what it does not touch, and do not guess.
