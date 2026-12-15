"""`./dev review <issue>`: the briefs of a major commit's three reviews (02, A9 steps 2, 5 and 6;
5.10; 7.5; R-02-41, R-02-42, R-02-43).

    ./dev review MCB-6

It finds the issue file under `DEV_SPECS_DIR/issues/` (by MCB-n, GH-n or its historical OVE-n
line it carries), the ledger by `DEV_LEDGER_DIR` (default: the nearest folder `.ledger` above the
repository) and the side by `DEV_AGENT` (`claude` or `codex`). It writes into
`<ledger>/<side>/build/<issue>/` one brief for each review of the round: `brief-clean-code.md`,
`brief-completeness.md` and `brief-testing.md`. Each holds the issue; each specification section
the issue's "Specification" links, in full; each commit whose `Refs:` names the issue, as its own
patch, in order; the present text of every file they touched; the review's questions; the findings
and dispositions of earlier rounds; and the file its findings go into,
`findings-<review>-<round>.md`.

The round is the one after the last whose findings files exist. A later round is refused while a
finding of an earlier one has no line in `dispositions.md`, and is written only for the reviews
with a finding patched or declined; there is no fourth round (A9, step 6). It writes nothing in the
repository, and nothing on the other side of the ledger. Exit 0 with the briefs written; 2 when it
could not run or refuses.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from toolchain import run_git

ROOT = Path(__file__).resolve().parents[2]
REVIEWS = ("clean-code", "completeness", "testing")
SIDES = ("claude", "codex")
MOST_ROUNDS = 3
ISSUE_ID = re.compile(r"^(MCB|GH|OVE)-[0-9]+$")
SECTION_LINK = re.compile(r"\]\((?P<file>(?:\.\./)+mc/(?P<key>[^)#]+)\.md)#(?P<anchor>[^)]+)\)")
ANCHOR = re.compile(r'^<a id="(?P<id>[^"]+)"></a>\s*$')
HEADING = re.compile(r"^(?P<marks>#{1,6}) ")
FINDING = re.compile(r"^(?P<n>[0-9]+)\. ", re.MULTILINE)
# 5.10: `patched <commit>`, `issue <MCB-n>` (with its new issue file written) or `declined
# <reason>`; an `issue` without its id is no disposition (A9 step 5). While the commit waits (as in
# MCB-6, held by entry 28), "patched" may name the working tree instead of a commit.
DISPOSITION = re.compile(
    r"^- (?P<id>[a-z-]+-[0-9]+-[0-9]+): (?P<kind>patched|issue (?:MCB|GH|OVE)-[0-9]+|declined)\b",
    re.MULTILINE,
)

QUESTIONS = {
    "clean-code": (
        "It holds, beside the change, the layout and the naming rules of 02's section 7 "
        "(7.1, 7.2).",
        [
            "Is every new file in its module's home, under its canon name?",
            "Does every name follow its row of 7.2 marked R?",
            "Is there logic in a binder, a wrapper, an activity or a workflow?",
            "Is a name used that the canon lacks?",
            "Is there a second way to do one thing?",
            "Is a file doing two modules' work?",
            "Is the code in the codebase the four questions of R-02-3 give it?",
        ],
    ),
    "completeness": (
        "It holds, beside the change, the issue's specification sections, read line by line "
        "(R-02-42).",
        [
            "Does every field, state, transition, operation and refusal code the section names "
            "exist?",
            "Is each guard there, each idempotency key, the guard of each race the section lists?",
            "Is anything stubbed, skipped or left as a note?",
            "Does a new class stand in for a part built later, and is it in the list?",
            "Does the code do something the section does not ask for, or carry over a behaviour of "
            "today's code that the section does not state?",
        ],
    ),
    "testing": (
        "It holds, beside the change, the section's acceptance criteria and its tables.",
        [
            "Does each acceptance criterion of the issue pass on the real stack?",
            "Does each case of a table name the defect that would pass without it?",
            "Does a test replace a part of our own system?",
            "Is there a test with no named defect, or a case missing for a refusal the section "
            "lists?",
            "Does each enforcer the change touches still fire on its planted violation?",
        ],
    ),
}


class ReviewError(Exception):
    """`./dev review` could not run, or refuses: it exits 2 and writes nothing."""


@dataclass(frozen=True)
class Issue:
    id: str
    linear: str | None
    path: Path
    text: str
    github: str | None = None


def read_settings() -> tuple[Path, Path, str]:
    specs = os.environ.get("DEV_SPECS_DIR")
    if not specs or not Path(specs).is_dir():
        raise ReviewError(
            "DEV_SPECS_DIR is not set to the specifications' folder `specs`\n"
            '  fix: set DEV_SPECS_DIR (docs/BUILD.md, "Where things are")'
        )
    side = os.environ.get("DEV_AGENT", "")
    if side not in SIDES:
        raise ReviewError(f"DEV_AGENT is {side!r}, not claude or codex\n  fix: set DEV_AGENT")
    ledger = os.environ.get("DEV_LEDGER_DIR")
    found = Path(ledger) if ledger else find_ledger()
    if found is None or not found.is_dir():
        raise ReviewError("no ledger: DEV_LEDGER_DIR is not set and no folder .ledger is above the "
                          "repository\n  fix: set DEV_LEDGER_DIR")  # fmt: skip
    return Path(specs), found, side


def find_ledger() -> Path | None:
    return next((p / ".ledger" for p in ROOT.parents if (p / ".ledger").is_dir()), None)


def find_issue(specs: Path, wanted: str) -> Issue:
    for path in sorted((specs / "issues").glob("*/*.md")):
        name = path.name
        text = path.read_text(encoding="utf-8")
        own = name.split("-", 2)[:2]
        issue_id = "-".join(own) if len(own) == 2 and own[0] == "MCB" else None
        linear = re.search(r"^Linear: (OVE-[0-9]+)\s*$", text, re.MULTILINE)
        github = re.search(r"^GitHub: (GH-[0-9]+)\s*$", text, re.MULTILINE)
        tracker = github.group(1) if github else None
        ids = {issue_id, tracker, linear.group(1) if linear else None}
        if wanted in ids and issue_id:
            return Issue(issue_id, linear.group(1) if linear else None, path, text, tracker)
    raise ReviewError(f"no issue file {wanted} under {specs / 'issues'}")


def read_sections(issue: Issue) -> list[tuple[str, str]]:
    """Each section the issue's "Specification" links, in order: its title and its whole text."""
    flags = re.MULTILINE | re.DOTALL
    part = re.search(r"^## Specification\n(?P<body>.*?)(?=^## )", issue.text, flags)
    if not part:
        raise ReviewError(f'{issue.path.name} has no section "Specification"')
    sections: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for link in SECTION_LINK.finditer(part.group("body")):
        key, anchor = link.group("key"), link.group("anchor")
        if (key, anchor) in seen:
            continue
        seen.add((key, anchor))
        spec = (issue.path.parent / link.group("file")).resolve()
        if not spec.is_file():
            raise ReviewError(f"{issue.path.name} links {link.group('file')}, which does not exist")
        sections.append((f"{key}#{anchor}", cut_section(spec.read_text(encoding="utf-8"), anchor)))
    return sections


def cut_section(text: str, anchor: str) -> str:
    """The text an anchor starts: a heading's section to the next heading of its level or above;
    an anchor that starts no heading, to the next anchor or heading."""
    lines = text.splitlines()
    marks = [i for i, line in enumerate(lines) if (m := ANCHOR.match(line)) and m["id"] == anchor]
    start = marks[0] if marks else None
    if start is None:
        raise ReviewError(f"the anchor #{anchor} is not in its specification")
    heading = HEADING.match(lines[start + 1]) if start + 1 < len(lines) else None
    level = len(heading["marks"]) if heading else None
    end = len(lines)
    fenced = False
    for i in range(start + 2, len(lines)):
        if lines[i].lstrip().startswith("```"):
            fenced = not fenced  # a `#` inside a fenced block is a comment, not a heading
            continue
        if fenced:
            continue
        found = HEADING.match(lines[i])
        if level is not None and found and len(found["marks"]) <= level:
            end = i - 1 if i > 0 and ANCHOR.match(lines[i - 1]) else i
            break
        if level is None and (found or ANCHOR.match(lines[i])):
            end = i
            break
    return "\n".join(lines[start:end]).rstrip() + "\n"


def find_commits(issue: Issue) -> list[str]:
    """The commits whose `Refs:` trailer names the issue, oldest first."""
    refs = "%(trailers:key=Refs,valueonly,separator=%x2C)"
    log = run_git("log", "--reverse", f"--format=%H%x1f{refs}")
    if log is None:
        raise ReviewError("git log failed: run ./dev review in a clone of the repository")
    names = {name for name in (issue.id, issue.github, issue.linear) if name}
    commits = []
    for line in log.splitlines():
        commit, _, refs = line.partition("\x1f")
        if names & {ref.strip() for ref in refs.split(",")}:
            commits.append(commit)
    return commits


def read_patches(commits: list[str]) -> tuple[list[str], list[str]]:
    patches, touched = [], []
    for commit in commits:
        # The commit's id, date and message; no author address enters a brief.
        shown = run_git("show", "--no-color", "--format=commit %H%nDate: %aI%n%n%B", commit)
        patches.append(shown or "")
        names = run_git("show", "--no-color", "--format=", "--name-only", commit) or ""
        for path in names.splitlines():
            if path and path not in touched:
                touched.append(path)
    return patches, touched


def read_round(folder: Path) -> tuple[int, dict[str, list[str]]]:
    """The round to write, and each earlier round's finding ids by review."""
    findings: dict[str, list[str]] = {review: [] for review in REVIEWS}
    last = 0
    for file in sorted(folder.glob("findings-*-*.md")):
        match = re.match(r"^findings-(?P<review>[a-z-]+)-(?P<round>[0-9]+)\.md$", file.name)
        if not match or match["review"] not in REVIEWS:
            continue
        number = int(match["round"])
        last = max(last, number)
        text = file.read_text(encoding="utf-8").split("\n## Earlier findings", 1)[0]
        numbers = FINDING.findall(text)  # a finding starts a line; an earlier round's are below
        findings[match["review"]] += [f"{match['review']}-{number}-{n}" for n in numbers]
    return last + 1, findings


def choose_reviews(folder: Path, round_number: int, findings: dict[str, list[str]]) -> list[str]:
    if round_number == 1:
        return list(REVIEWS)
    if round_number > MOST_ROUNDS:
        raise ReviewError("three rounds have run: a fourth does not exist; what is open goes to "
                          "John (02, A9 step 6)")  # fmt: skip
    dispositions_file = folder / "dispositions.md"
    text = dispositions_file.read_text(encoding="utf-8") if dispositions_file.is_file() else ""
    given = {m["id"]: m["kind"] for m in DISPOSITION.finditer(text)}
    missing = [f for ids in findings.values() for f in ids if f not in given]
    if missing:
        raise ReviewError(
            f"findings with no line in dispositions.md: {', '.join(missing)}\n"
            "  fix: give each one disposition, patched, issue or declined (A9 step 5)"
        )
    previous = round_number - 1
    chosen = [
        review for review in REVIEWS
        if any(given[f] in ("patched", "declined") for f in findings[review]
               if f.startswith(f"{review}-{previous}-"))
    ]  # fmt: skip
    if not chosen:
        raise ReviewError(f"no finding of round {previous} was patched or declined: no round "
                          f"{round_number} to write")  # fmt: skip
    return chosen


def write_brief(
    review: str,
    round_number: int,
    issue: Issue,
    sections: list[tuple[str, str]],
    commits: list[str],
    patches: list[str],
    touched: list[str],
    folder: Path,
) -> Path:
    holds, questions = QUESTIONS[review]
    parts = [
        f"# Brief: the {review} review of {issue.id}, round {round_number}",
        "",
        f"Written by `./dev review {issue.id}` (02, A9 step 2). You did not write this change. "
        "Verify the brief against the cited revisions. Write your findings into "
        f"`{folder / f'findings-{review}-{round_number}.md'}`: one numbered item each, "
        "`<n>. <path>:<line>: <what is wrong>` (5.10)."
        + (
            ' From round 2, a section "Earlier findings" says of each earlier finding '
            "`<finding id>: closed` or `<finding id>: open`."
            if round_number > 1
            else ""
        ),
        "",
        (Path(__file__).resolve().parents[1] / "hooks/review_criteria.md")
        .read_text(encoding="utf-8")
        .strip(),
        "",
        f"{holds}",
        "",
        "## The review's questions",
        "",
        *[f"- {q}" for q in questions],
        "",
        f"## The issue: {issue.path.name}",
        "",
        issue.text.rstrip(),
        "",
        "## The specification sections it builds, in full",
    ]
    for title, text in sections:
        parts += ["", f"### {title}", "", text.rstrip()]
    parts += ["", "## The commits of the issue, each as its own patch, in order", ""]
    if not commits:
        parts.append("None: no commit's `Refs:` names the issue yet.")
    for commit, patch in zip(commits, patches, strict=True):
        parts += [f"### {commit}", "", "```diff", patch.rstrip(), "```", ""]
    parts += ["## The present text of every file they touched", ""]
    for path in touched:
        file = ROOT / path
        if not file.is_file():
            parts += [f"### {path}", "", "Deleted.", ""]
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            parts += [f"### {path}", "", "Not text.", ""]
            continue
        parts += [f"### {path}", "", "````", text.rstrip(), "````", ""]
    parts += ["## Earlier rounds", ""]
    earlier = [*sorted(folder.glob(f"findings-{review}-*.md")), folder / "dispositions.md"]
    shown = [f for f in earlier if f.is_file()]
    if not shown:
        parts.append("None: this is the first round.")
    for file in shown:
        parts += [f"### {file.name}", "", file.read_text(encoding="utf-8").rstrip(), ""]
    brief = folder / f"brief-{review}.md"
    brief.write_text("\n".join(parts).rstrip() + "\n", encoding="utf-8", newline="\n")
    return brief


def review(wanted: str) -> int:
    try:
        if not ISSUE_ID.match(wanted):
            raise ReviewError(f"{wanted!r} is not an issue id such as MCB-6 or GH-194")
        specs, ledger, side = read_settings()
        issue = find_issue(specs, wanted)
        sections = read_sections(issue)
        folder = ledger / side / "build" / issue.id
        folder.mkdir(parents=True, exist_ok=True)
        round_number, findings = read_round(folder)
        reviews = choose_reviews(folder, round_number, findings)
        commits = find_commits(issue)
        patches, touched = read_patches(commits)
    except ReviewError as error:
        print(f"dev: review {wanted}: {error}", file=sys.stderr)
        return 2
    for name in reviews:
        brief = write_brief(name, round_number, issue, sections, commits, patches, touched, folder)
        print(f"dev: wrote {brief}", file=sys.stderr)
    return 0
