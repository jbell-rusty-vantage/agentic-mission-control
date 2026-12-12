"""Defect: workflow_compose's `validate` part exceeds the check's 8,000-character budget, or the
cut hides a finding without saying where to read it whole.

A 9,000-character stage key made the part 66,093 characters (2026-12-12; plan STATE.md, U16,
owed item 3). `fit_validate_result` holds it to `REPLY_CHARS` with the check's cutter; walk 03
AC-12 proves the same on the stack.
"""

import json
from pathlib import Path

import yaml

from mission_control.application.workflow.check_reply import (
    CUT_REMEDY,
    REPLY_CHARS,
    SUMMARY_LINE_CHARS,
    fit_validate_result,
)
from mission_control.application.workflow.workflow_composer import next_steps
from mission_control.domain.engine.canonical_json import encode_value
from mission_control.domain.engine.compiler.authoring_requests import (
    ValidateRequest,
    validate_offline,
)

F0 = Path(__file__).resolve().parents[1] / "tables/compiler/fixtures/manifests/f0.yaml"


def _validated(document: dict) -> object:
    return validate_offline(ValidateRequest(manifest=yaml.safe_dump(document).encode()))


def _size(value: object) -> int:
    return len(json.dumps(encode_value(value), ensure_ascii=False))


def test_an_oversized_key_is_cut_to_the_budget_and_names_where_to_read_it() -> None:
    document = yaml.safe_load(F0.read_bytes())
    document["workflow"]["stages"][0].update(key="s" + "a" * 9000, kind="agnet")
    whole = _validated(document)
    assert _size(whole) > REPLY_CHARS
    fitted = fit_validate_result(whole)
    assert _size(fitted.result) <= REPLY_CHARS
    assert fitted.cut >= 1
    codes = [refusal.code for refusal in fitted.result.refusals]
    assert codes == [refusal.code for refusal in whole.refusals][: len(codes)]
    first = fitted.result.refusals[0]
    assert len(first.where) <= SUMMARY_LINE_CHARS
    assert first.remedy.edit is None and first.remedy.text == CUT_REMEDY
    shown = {finding.where for finding in (*fitted.result.refusals, *fitted.result.open_items)}
    assert {location.pointer for location in fitted.result.locations} <= shown
    assert "workflow_validate returns them whole" in next_steps("refused", None, fitted.cut)[0]


def test_a_reply_within_the_budget_is_unchanged() -> None:
    document = yaml.safe_load(F0.read_bytes())
    document["workflow"]["stages"][0]["kind"] = "agnet"
    whole = _validated(document)
    fitted = fit_validate_result(whole)
    assert fitted.result == whole and fitted.cut == 0
    assert next_steps("refused", None, fitted.cut)[0].startswith("Fix each refusal")
