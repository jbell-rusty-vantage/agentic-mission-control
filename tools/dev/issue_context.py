"""An offline briefing for the coding agent, drawn from the issue and its cited answers."""

import os
import re
import sys
from pathlib import Path

from dev_review import SECTION_LINK, ReviewError, find_issue

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "canon"))
from why import CanonUnreadable, Refusal, why


def section(text: str, name: str) -> str:
    match = re.search(rf"^## {name}\s*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    return match[1].strip() if match else ""


def briefing(specs: Path, wanted: str) -> str:
    issue = find_issue(specs, wanted)
    lines = [issue.text.splitlines()[0], str(issue.path)]
    if issue.github:
        number = issue.github.removeprefix("GH-")
        lines.append(
            f"{issue.github} https://github.com/jbell-rusty-vantage/belllabs-design/issues/{number}"
        )
    lines += [
        section(issue.text, "Goal"),
        "Acceptance",
        section(issue.text, "Done when") or "See issue for acceptance.",
    ]
    links = dict.fromkeys(
        (m["file"], m["anchor"])
        for m in SECTION_LINK.finditer(section(issue.text, "Specification"))
    )
    lines += ["Specification sections" if links else section(issue.text, "Specification")]
    lines += [f"{(issue.path.parent / path).resolve()}#{anchor}" for path, anchor in links]
    decisions = section(issue.text, "Decisions")
    lines += ["Governing decisions", decisions]
    for ident in dict.fromkeys(re.findall(r"\b(?:FV-D|SD-)\d+\b", decisions)):
        rows = why(ident, specs)
        for row in rows:
            extract = next(
                (
                    line
                    for line in row.text.splitlines()
                    if line.startswith(("Answer (verbatim):", "Answer:", "Directive:"))
                ),
                row.text.splitlines()[0],
            )
            if len(extract) < 55:
                question = next(
                    (line for line in row.text.splitlines() if line.startswith("Question:")), ""
                )
                if question:
                    extract = extract + "\n" + question
            lines.append(
                row.format_first_line()
                + "\n"
                + (extract[:300] + "…" if len(extract) > 300 else extract)
            )
        if not rows:
            lines.append(f"{ident}: unresolved in this checkout")
    return "\n\n".join(lines)


def main(wanted: str) -> int:
    directory = os.environ.get("DEV_SPECS_DIR")
    if not directory:
        print(
            "dev: set DEV_SPECS_DIR to the specifications checkout's shared/interviews/specs",
            file=sys.stderr,
        )
        return 2
    try:
        print(briefing(Path(directory), wanted))
    except (OSError, ReviewError, Refusal, CanonUnreadable) as error:
        print(f"dev: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
