"""Apply Decisions constraints that the SDK's argument types alone cannot express."""

from . import Payload

MODEL = "gpt-6-luna"


def describe(shape: Payload) -> None:
    """Include service limits in discovery and validation using the same schema."""
    shape["properties"]["model"]["const"] = MODEL
    shape["properties"]["questions"].update(minItems=1, maxItems=400)
    definitions = shape["$defs"]
    for option in definitions.values():
        fields = option.get("properties", {})
        if "choices" in fields:
            fields["choices"].update(minItems=2, maxItems=255)
        if "levels" in fields:
            fields["levels"].update(minItems=2, maxItems=10)


def check_questions(questions: list[Payload]) -> str | None:
    """Check distinct typed values, including boolean vs text choices."""
    for index, question in enumerate(questions):
        if question["type"] == "choice":
            options = [choice["value"] for choice in question["choices"]]
            if len(set(options)) != len(options):
                return f"Question {index + 1} has duplicate choices."
    return None
