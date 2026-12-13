"""Defect: an agent tool profile names an operation an agent cannot call over MCP, expands to
other names than the snapshot publishes, or a tool's description lists every refusal code or
names the command line.

U18: the rule that holds the profiles to the specs, their expansion to operation names, and the
description a tool item carries. The ceilings each profile is held to are the surface
generator's table (`ceilings_*`) and `./dev check surfaces`; the grant written at install is
proved on the stack.
"""

from __future__ import annotations

from dataclasses import replace

from mission_control.application.access.access_surface import ACCESS_SECRET_PUT
from mission_control.application.catalog.catalog_surface import CATALOG_PUT, CATALOG_RETIRE
from mission_control.application.domains import DOMAINS, PROFILES
from mission_control.application.launch.launch_surface import LAUNCH_APPROVE, LAUNCH_SUBMIT
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.surface.materialize import materialize, profile_operations
from mission_control.domain.surface.operation_registry import tool_description
from mission_control.domain.surface.operation_rules import check_domain, check_profiles
from mission_control.domain.surface.operation_spec import ToolProfile


def test_the_profiles_hold_to_the_specs() -> None:
    assert check_profiles(PROFILES, DOMAINS) == []
    assert sorted(PROFILES) == ["composer", "operator", "watcher"]


def test_the_rule_names_each_mistake() -> None:
    wrong = ToolProfile(
        name="wrong",
        purpose="every mistake the rule finds",
        domains={
            "nowhere": "*",
            "launch": (LAUNCH_SUBMIT.name, LAUNCH_APPROVE.name, "launch_nothing"),
            "access": (ACCESS_SECRET_PUT.name,),
            "catalog": (CATALOG_RETIRE.name,),
            "run": (),
        },
    )
    assert check_profiles({"filed": wrong}, DOMAINS) == [
        "profile filed: is filed under another name than its own",
        "profile filed: names the domain nowhere, which does not exist",
        "profile filed: names launch_approve, which is not on MCP",
        "profile filed: names launch_nothing, not a published operation of launch",
        "profile filed: names access_secret_put, which is not on MCP",
        "profile filed: names catalog_retire, which an agent may not call",
        "profile filed: lists no operation of run; leave the domain out",
    ]


def test_a_whole_domain_holds_only_what_an_agent_may_call_over_mcp() -> None:
    operations = materialize(DOMAINS, release_registries()).by_name
    catalog = profile_operations(
        ToolProfile(name="catalog", purpose="the catalog", domains={"catalog": "*"}), operations
    )
    assert CATALOG_PUT.name in catalog
    assert CATALOG_RETIRE.name not in catalog  # a person's act
    assert all(name.startswith("catalog_") for name in catalog)
    assert list(catalog) == sorted(catalog)


def test_the_snapshot_publishes_each_profile_expanded() -> None:
    operations = materialize(DOMAINS, release_registries(), profiles=PROFILES)
    published = operations.snapshot.profiles
    assert {name: len(held) for name, held in published.items()} == {
        "composer": 17,  # with catalog_providers and catalog_provider_show (U19)
        "watcher": 8,
        "operator": 17,
    }
    for name, profile in PROFILES.items():
        assert published[name] == profile_operations(profile, operations.by_name)


def test_a_description_names_at_most_six_refusals() -> None:
    many = replace(CATALOG_PUT, refuses=tuple(f"CODE_{number}" for number in range(8)))
    text = tool_description(many)
    assert text.startswith(CATALOG_PUT.summary)
    assert text.endswith("Refusals: CODE_0, CODE_1, CODE_2, CODE_3, CODE_4, CODE_5 and 2 more.")
    none = replace(CATALOG_PUT, refuses=(), use_when=None)
    assert tool_description(none) == CATALOG_PUT.summary


def test_no_tool_description_names_the_command_line() -> None:
    workflow = next(domain for domain in DOMAINS if domain.name == "workflow")
    assert not [problem for problem in check_domain(workflow, set()) if "missionctl" in problem]
    named = replace(workflow.specs[0], use_when="Runs inside missionctl.")
    broken = replace(workflow, specs=(named, *workflow.specs[1:]))
    problems = check_domain(broken, set())
    expected = "the summary or use_when names missionctl, which MCP never shows"
    assert f"workflow/{named.name}: {expected}" in problems
