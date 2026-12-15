"""Defect: invalid operation specs bind handlers or publish operations still waiting on SQL."""

from dataclasses import replace

import pytest

from mission_control.application.catalog.catalog_handlers import DOMAIN
from mission_control.application.domains import DOMAINS
from mission_control.application.edge.show_status import InstallationStatus, StatusSources
from mission_control.application.system import system_handlers
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.surface.materialize import SpecError, materialize, signed_operations


def test_invalid_declaration_reports_each_problem_before_binding() -> None:
    spec, *other_specs = DOMAIN.specs
    invalid = replace(spec, refuses=("INTERNAL_ERROR",), effect="writes", render=None)
    domain = replace(DOMAIN, specs=(invalid, *other_specs))
    registries = release_registries()
    with pytest.raises(SpecError) as refusal:
        materialize((domain,), registries, handlers={})
    assert refusal.value.reason == "bad_spec"
    for problem in ("edge code", "a read's effect", "no renderer"):
        assert problem in str(refusal.value)


def test_planned_operation_waits_for_its_contract_file() -> None:
    spec, *other_specs = DOMAIN.specs
    planned = replace(
        spec,
        status="planned",
        today=None,
        planned_stores=("functions.future_catalog_read",),
    )
    domain = replace(DOMAIN, specs=(planned, *other_specs))
    registries = release_registries()
    assert list(materialize((domain,), registries).by_name) == [
        published.name for published in other_specs
    ]
    with pytest.raises(SpecError, match="planned_stores"):
        materialize((domain,), registries, file_exists=lambda path: True)


def test_materialization_shares_published_facts_with_bound_operations() -> None:
    registries = release_registries()
    published = materialize(DOMAINS, registries)
    # 58 after `check` folded into workflow_compose (U16); the two provider reads (U19); import
    # and admit (U20), sponsor lookup for a held effect and the scoped subscription.
    assert len(published.by_name) == 66
    delegation = published.by_name["access_launch_delegation"].spec
    assert delegation.callers == {"person"} and delegation.person_only
    assert delegation.surfaces == {"page"} and delegation.signed_on_page
    assert delegation.needs == ("fresh_passkey",)
    grant = published.by_name["access_record_grant"].spec
    assert grant.name in signed_operations(DOMAINS)
    assert grant.person_only and grant.needs == ("self",) and not grant.signed_on_page
    assert grant.surfaces == {"api", "cli", "page"}
    subscription = published.by_name["run_subscription"].spec
    assert subscription.callers == {"person", "agent"} and not subscription.person_only
    assert subscription.mode == "read" and subscription.surfaces == {"api", "socketio"}
    assert published.by_name["control_retry_agent"].spec.person_only
    assert published.by_name["control_probe_effect"].spec.person_only
    assert published.by_name.keys() == published.snapshot.entries.keys()
    for name, operation in published.by_name.items():
        assert operation.handler is None
        assert operation.facts is published.snapshot.entries[name]

    async def unused_version() -> str | None:
        raise AssertionError("materialization must never call the status service")

    sources = StatusSources(published.snapshot, "dev", False, unused_version, {})
    handlers = system_handlers.SystemHandlers(InstallationStatus(sources))
    bound = materialize((system_handlers.DOMAIN,), registries, {"system": handlers}).by_name[
        "system_status"
    ]
    assert bound.handler == handlers.system_status
