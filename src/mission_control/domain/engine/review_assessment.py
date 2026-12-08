"""A judge cites only sealed evidence and earns score from the rubric's scored dimensions."""

from collections.abc import Mapping

from mission_control.domain.agents.agent_configuration import WorkerConfiguration
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.json_value import JsonValue


def judge_brief(config: WorkerConfiguration, plan: SealedPlan) -> dict[str, JsonValue] | None:
    rubric = getattr(config, "rubric", None)
    if rubric is None:
        return None
    subjects: list[JsonValue] = []
    for entry in plan.entries:
        if entry.binding == "subject":
            for source in entry.sources:
                if source.hash:
                    subjects.append(
                        {
                            "hash": source.hash,
                            "revision": source.revision_id,
                            "address": source.unit,
                            "output": source.output,
                        }
                    )
    return {
        "rubric": rubric.ref,
        "rubric_hash": rubric.hash,
        "evaluator": config.model.ref,
        "evaluator_hash": getattr(config.model, "hash", None),
        "acceptance_version": rubric.body["acceptance_version"],
        "dimensions": rubric.body["dimensions"],
        "subjects": subjects,
    }


def check_assessment(
    brief: Mapping[str, JsonValue], stated: Mapping[str, JsonValue], output: JsonValue
) -> str | None:
    assessment = stated.get("assessment")
    if not isinstance(assessment, dict) or set(assessment) != {
        "rubric",
        "evaluator",
        "decision",
        "findings",
        "progress",
    }:
        return "Supply rubric, evaluator, decision, findings and progress in stated.assessment."
    if (
        assessment["rubric"] != brief["rubric_hash"]
        or assessment["evaluator"] != brief["evaluator_hash"]
    ):
        return "Assessment does not identify the pinned rubric and evaluator."
    subjects = brief.get("subjects")
    allowed = (
        {s.get("revision") or s.get("hash") for s in subjects if isinstance(s, dict)}
        if isinstance(subjects, list)
        else set()
    )
    findings = assessment["findings"]
    if not allowed or not isinstance(findings, list) or not findings:
        return "An assessment requires sealed subjects and findings."
    dimensions = []
    assessed_texts: set[str] = set()
    scoreable = yes = 0
    for row in findings:
        if not isinstance(row, dict) or set(row) != {
            "dimension",
            "result",
            "text",
            "evidence_refs",
        }:
            return "Each finding requires a dimension, result, text and evidence references."
        result = row["result"]
        refs = row["evidence_refs"]
        if (
            result not in ("yes", "no", "unknown")
            or not isinstance(row["text"], str)
            or not row["text"].strip()
            or not isinstance(refs, list)
            or not refs
            or any(not isinstance(ref, str) or ref not in allowed for ref in refs)
        ):
            return "The finding needs a supported result, text and citations to its sealed subject."
        dimensions.append(row["dimension"])
        assessed_texts.add(row["text"])
        scoreable += int(result != "unknown")
        yes += int(result == "yes")
    if dimensions != brief["dimensions"] or not scoreable:
        return "Score each dimension in rubric order. All-unknown assessments need person review."
    if assessment["decision"] not in ("accept", "reject") or not isinstance(
        assessment["progress"], bool
    ):
        return "An unusable verdict cannot accept the subject."
    expected = {
        "accepted": assessment["decision"] == "accept",
        "score": (100 * yes) // scoreable,
        "progress": assessment["progress"],
    }
    if not isinstance(output, dict) or "accepted" not in output:
        return "Submit the accepted decision for the assessed revision."
    # The sealed output schema determines which derived metrics are published.
    # Some verdicts expose accepted and findings without publishing score or progress.
    if any(
        type(output[key]) is not type(value) or output[key] != value
        for key, value in expected.items()
        if key in output
    ):
        return "Submitted verdict fields must match the rubric assessment."
    if "findings" in output:
        reported = output["findings"]
        if not isinstance(reported, list) or any(
            not isinstance(text, str) or text not in assessed_texts for text in reported
        ):
            return "Published findings must cite the text of an assessed dimension."
    return None
