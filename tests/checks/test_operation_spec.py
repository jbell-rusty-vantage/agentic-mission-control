"""Defect: invalid operation specs bind handlers or publish operations still waiting on SQL."""

from dataclasses import replace

import pytest

from mission_control.application.authoring.authoring_operations import compiler_code_facts
from mission_control.application.catalog.catalog_handlers import DOMAIN
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.surface.materialize import SpecError, materialize


def test_invalid_declaration_reports_each_problem_before_binding() -> None:
    spec, *other_specs = DOMAIN.specs
    invalid = replace(spec, refuses=("INTERNAL_ERROR",), effect="writes", render=None)
    domain = replace(DOMAIN, specs=(invalid, *other_specs))
    codes = {fact.code for fact in compiler_code_facts(release_registries())}
    with pytest.raises(SpecError) as refusal:
        materialize((domain,), codes, handlers={})
    assert refusal.value.reason == "bad_spec"
    for problem in ("edge code", "a read's effect", "no renderer"):
        assert problem in str(refusal.value)


def test_planned_operation_waits_for_its_contract_file() -> None:
    spec, *other_specs = DOMAIN.specs
    planned = replace(
        spec,
        status="planned",
        today=None,
        today_facts=None,
        planned_stores=("functions.future_catalog_read",),
    )
    domain = replace(DOMAIN, specs=(planned, *other_specs))
    codes = {fact.code for fact in compiler_code_facts(release_registries())}
    assert [entry.name for entry in materialize((domain,), codes)] == [
        published.today for published in other_specs
    ]
    with pytest.raises(SpecError, match="planned_stores"):
        materialize((domain,), codes, file_exists=lambda path: True)
