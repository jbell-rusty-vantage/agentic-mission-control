"""Defect: missionctl, which rebuilds a reply from its JSON, prints other text than MCP sends,
or a reply suggests an operation that is not published.

The server renders MCP text from the handler's typed reply; `missionctl` receives the reply as
JSON, rebuilds it with `reply_from_json` and runs the same renderer (U17). For every example reply
(`test_example_replies.CASES`) the two texts must be equal. Each `next` line whose first word has
the grammar of an operation name must name a published operation. An example whose values do not
fit its types (a placeholder in a UUID field) is fixed in its spec, not skipped.
"""

import re

import pytest
from tests.checks.test_example_replies import CASES

from mission_control.application.domains import DOMAINS
from mission_control.application.edge.request_parse import reply_from_json
from mission_control.domain.surface.edge_types import DispatchResult
from mission_control.domain.surface.operation_spec import Example, OperationSpec
from mission_control.domain.surface.rendered_reply import result_text
from mission_control.domain.surface.surface_generator import to_json

PUBLISHED = frozenset(spec.name for domain in DOMAINS for spec in domain.specs)
# `<domain>_<verb...>`: the grammar of a published name (U16).
OPERATION_NAME = re.compile(r"[a-z]+(?:_[a-z]+)+")


def _texts(spec: OperationSpec, example: Example) -> tuple[str, str]:
    """The MCP text from the typed reply, and from the reply rebuilt from its JSON."""
    assert example.reply is not None and spec.render is not None
    typed = example.reply()
    rebuilt = reply_from_json(spec.reply, to_json(typed))
    texts = tuple(
        result_text(DispatchResult("u17", reply, ()), spec.title, spec.render, "mcp", {})
        for reply in (typed, rebuilt)
    )
    return texts[0], texts[1]


@pytest.mark.parametrize(("spec", "example"), CASES)
def test_the_rebuilt_reply_renders_the_same_text(spec: OperationSpec, example: Example) -> None:
    typed, rebuilt = _texts(spec, example)
    assert rebuilt == typed


@pytest.mark.parametrize(("spec", "example"), CASES)
def test_each_next_line_names_a_published_operation(spec: OperationSpec, example: Example) -> None:
    assert example.reply is not None and spec.render is not None
    for line in spec.render(example.reply()).next:
        first = line.split(maxsplit=1)[0] if line.strip() else ""
        if OPERATION_NAME.fullmatch(first):
            assert first in PUBLISHED, f"{spec.name}: `next` names {first}, which is not published"
