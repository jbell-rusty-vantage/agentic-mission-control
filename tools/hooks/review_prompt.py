"""Instructions supplied to both automatic review backends and the direct commit reviewer."""

from pathlib import Path


def review_context() -> str:
    hooks = Path(__file__).resolve().parent
    skill = hooks.parents[1] / ".agents/skills/retrieval-testing/references/commit-review.md"
    return (
        hooks.joinpath("review_criteria.md").read_text(encoding="utf-8")
        + "\n"
        + skill.read_text(encoding="utf-8")
    )
