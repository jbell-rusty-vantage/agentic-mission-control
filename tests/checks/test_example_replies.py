"""Defect: an operation's example reply no longer builds as its reply type, or is built at import.

An example reply is built on demand (`Example.reply`), so a reply type that loses a field leaves
every domain importable and the release cut reports the lost field (walk 02 AC-13, R-02-24). This
test is where such a stale example fails instead: each one builds, as its operation's reply type.
"""

import pytest

from mission_control.application.domains import DOMAINS
from mission_control.domain.surface.operation_spec import Example, OperationSpec

CASES = [
    pytest.param(spec, example, id=f"{spec.name}: {example.title}")
    for domain in DOMAINS
    for spec in domain.specs
    for example in spec.examples
    if example.reply is not None
]


def test_some_examples_carry_a_reply() -> None:
    assert CASES


@pytest.mark.parametrize(("spec", "example"), CASES)
def test_each_example_reply_builds_as_its_operations_reply(
    spec: OperationSpec, example: Example
) -> None:
    assert example.reply is not None
    assert callable(example.reply), "build the example reply on demand: reply=lambda: Reply(...)"
    assert isinstance(example.reply(), spec.reply)
