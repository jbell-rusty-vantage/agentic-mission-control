---
name: grill-with-answers
description: A relentless interview of the owner about a plan, proposal, specification or issue that records every decision separately, in the owner's words, in the specifications repository's answers file, with where it becomes (a specification section, a build question, an MCB issue) and where it was folded; the Mission Control form of grill-with-docs.
disable-model-invocation: true
---

# Grill with answers

The interview is `grilling`; the language and decisions are `domain-modeling`; this skill adds the
**record**. Mission Control's decisions live in the specifications repository
(`ai-eng-mc-ks-specifications`, `DEV_CANON_DIR` on the owner's machine), not in this one: the order
of authority is the owner's answers, then the specifications, then the code (FV-D130). Its session
protocol is `interviews/SESSION.md` there; follow it, and this skill's house rules on top.

## 1. Open the record first

Nothing is asked before the file exists. Copy the template `interviews/templates/ANSWERS.md` of the
specifications repository to `interviews/sessions/<session>/ANSWERS.md` (a new session, `FV-S<n>`),
or append a sitting to the session's open answers file. Decision ids come from the counter in that
repository's `state.json`, one id each (`FV-D<n>`); never invent a family. Issues and commits cite
the session (`Session:` in an issue's `## Provenance`) and the ids (`Decisions:` in a commit).

**Done when:** the file exists, and the next decision id is known.

## 2. Read, then re-verify

Facts are the agent's job. Before the first question: the words in the canon (`./dev search
<words>`, the canon's rows), the reason for anything already decided (`./dev why <id>`), the
specification the topic belongs to (`interviews/specs/mc/<key>.md`) and its `BUILD-QUESTIONS.md`,
the code map (`docs/CODE-MAP.md`) and the feature maps (`features/`), then the code. Every fact a
question rests on is cited `file:line` and checked against `main`.

**Done when:** no question on the frontier needs a fact the owner would have to supply.

## 3. Run the rounds

Call the Skill tool twice, for `grilling` and `domain-modeling`, and hold these house rules on top:

- **One question at a time**, the recommendation first, and what each option changes later (a
  contract shape, a default, a refusal rule, a step, a spend). Never a batch to accept.
- Ask only what changes what gets built. What the code or a specification already answers is read
  and cited.
- Use the harness's question tool when it has one, so the answer is recorded verbatim.
- After each round, **restate the mental model** in the owner's terms: a manifest fragment, a
  command, what they will see. Record the owner's correction if they give one.
- Challenge terms against the canon and say at once when a word is retired (the canon's
  `retired.yaml`, which `./dev search` reads); record the resolved term.

**Done when:** the frontier is empty and the owner confirms the restated model.

## 4. Record as you go

One row per decision in the answers file's table, in the order asked: ID, Source (what the sitting
serves), Question, **Answer (verbatim)**, Date, What it changes (the agent's reading), Becomes (a
specification section, a `BUILD-QUESTIONS.md` entry, an `MCB-<n>` issue, a directive `SD-<n>`, or
`none (reason)`), Folded (the link to the document edited to carry it). A question asked and not
answered is an assumption with its risk; what belongs to another sitting goes to the parking lot.

**Done when:** every decision the owner voiced is a row, and no row's Answer holds agent words.

## 5. Convert before closing

1. Fold each decision into the document that carries it: the specification's section, its
   `BUILD-QUESTIONS.md` entry ("Answered by John, <date>"), an issue file under
   `interviews/specs/issues/`; link it in **Folded**.
2. GitHub Issues (private belllabs-design): publish or sync an issue a decision creates or changes with
   `shared/interviews/specs/tools/issues_to_github.py --publish --issue MCB-<n>` or `--sync --issue MCB-<n>`.
3. Commit the specifications repository with `Decisions:` naming every id, and push `main`.

**Done when:** every row has both **Becomes** and **Folded**, or the final message names which rows
still lack a destination and why.

## 6. End

The final message carries the decision log (id, the owner's words, destination), the assumptions
taken, the parking lot, and where the next session starts. Building does not begin in the same
sitting unless the owner says so; a build session starts from `docs/BUILD.md`.
