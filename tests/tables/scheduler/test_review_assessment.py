import copy

import pytest

from mission_control.domain.engine.review_assessment import check_assessment


@pytest.mark.parametrize("invalid", ["citation", "unknown", "rubric", "score", "missing", None])
def test_verdict_requires_usable_findings_on_the_pinned_subject(invalid):
    brief = {
        "rubric_hash": "rubric-v1",
        "evaluator_hash": "judge-v1",
        "dimensions": ["example", "citation"],
        "subjects": [{"revision": "current", "hash": "sha256:subject"}],
    }
    findings = [
        {
            "dimension": dim,
            "result": "yes" if i == 0 else "unknown",
            "text": "Checked the lesson",
            "evidence_refs": ["current"],
        }
        for i, dim in enumerate(brief["dimensions"])
    ]
    review = {
        "rubric": "rubric-v1",
        "evaluator": "judge-v1",
        "decision": "accept",
        "progress": True,
        "findings": copy.deepcopy(findings),
    }
    output = {"accepted": True, "progress": True, "score": 100}
    if invalid == "citation":
        review["findings"][0]["evidence_refs"] = ["earlier"]
    if invalid == "unknown":
        review["findings"][0]["result"] = "unknown"
    if invalid == "rubric":
        review["rubric"] = "old-rubric"
    if invalid == "score":
        output["score"] = 50
    if invalid == "missing":
        review["findings"].pop()
    assert (check_assessment(brief, {"assessment": review}, output) is None) == (invalid is None)
    if invalid is None:
        published = {"accepted": True, "findings": ["Checked the lesson"]}
        assert check_assessment(brief, {"assessment": review}, published) is None
        assert check_assessment(brief, {"assessment": review}, {**published, "findings": ["new"]})
