"""Chapter 12 §5.2 outputs, refusal paths, stable ties, empty inputs and the pinned hash vector."""

import copy

import pytest

from mission_control.adapters.compute_runner import execute
from mission_control.domain.catalog.operator_item import operator_item
from mission_control.domain.engine.canonical_json import Hash, hash_canonical
from mission_control.domain.engine.operator_contracts import CONTRACTS, OperatorFailure
from mission_control.domain.engine.operators import cache_key

A = {"id": "a", "claim": "X", "position": "supports", "evidence_ids": ["E2", "E1", "E1"]}
B = {"id": "b", "claim": "X", "position": "supports", "evidence_ids": ["E1"]}
C = {"id": "c", "claim": "X", "position": "disputes", "evidence_ids": ["E3"]}
ROWS = {"rows": [A, B, C]}
SCHEMA = {"type": "object", "required": ["id"]}
PARAMS = {"claim_key": "claim", "evidence_key": "evidence_ids", "value_key": "position"}
CLAIMS = [
    {"claim": "X", "position": "disputes", "evidence_ids": ["E3"], "support": 1},
    {"claim": "X", "position": "supports", "evidence_ids": ["E1", "E2"], "support": 2},
]
ORDER = [{"field": "claim"}, {"field": "position", "direction": "desc"}]
CASES = [
    (
        "validate",
        {"rows": [A, {}]},
        {"schema": "schema:finding@1"},
        {
            "passed": False,
            "valid": [A],
            "failures": [{"index": 1, "path": "", "reason": "'id' is a required property"}],
        },
    ),
    ("assert", {"facts": {"ok": False}}, {"condition": "ok"}, {"passed": False}),
    (
        "coverage_check",
        ROWS,
        {"subject_key": "id", "subjects": ["b", "d"]},
        {"covered": ["b"], "missing": ["d"], "extra": ["a", "c"]},
    ),
    (
        "agreement_check",
        ROWS,
        {"fields": ["claim", "position"]},
        {"agree": False, "dissenting": [{"row": C, "fields": ["position"]}]},
    ),
    ("select", ROWS, {"fields": ["id"]}, {"rows": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}),
    ("filter", ROWS, {"where": "position == 'supports'"}, {"rows": [A, B]}),
    ("sort", {"rows": [B, C, A]}, {"by": ORDER}, {"rows": [B, A, C]}),
    ("top_k", {"rows": [B, C, A]}, {"by": ORDER, "k": 1}, {"rows": [B]}),
    (
        "template",
        {"values": {"x": False}},
        {"template": "Observed ${x}"},
        {"text": "Observed false"},
    ),
    ("concat", {"collections": [[A], [], [A, C]]}, {}, {"rows": [A, A, C]}),
    (
        "join",
        {"left": [{"a": "z"}, {"a": "x"}], "right": [{"b": "x"}, {"b": "x"}, {"b": "y"}]},
        {"left_key": "a", "right_key": "b", "mode": "outer"},
        {
            "rows": [
                {"left": {"a": "z"}, "right": None},
                {"left": {"a": "x"}, "right": {"b": "x"}},
                {"left": {"a": "x"}, "right": {"b": "x"}},
                {"left": None, "right": {"b": "y"}},
            ]
        },
    ),
    ("coalesce", {"values": [None, "", {}, [], False, 1]}, {}, {"value": False}),
    (
        "normalize",
        ROWS,
        {"field": "position", "vocabulary": {"supports": "yes"}},
        {"rows": [{**A, "position": "yes"}, {**B, "position": "yes"}, C], "unmapped": ["disputes"]},
    ),
    (
        "dedupe",
        {"rows": [A, A, {**A, "claim": "Y"}]},
        {"key": "id", "conflicts": "keep_distinct"},
        {"rows": [A, {**A, "claim": "Y"}], "conflicts": [{"key": "a", "indices": [0, 1, 2]}]},
    ),
    (
        "group_by",
        ROWS,
        {"key": "position"},
        {"groups": [{"key": "disputes", "rows": [C]}, {"key": "supports", "rows": [A, B]}]},
    ),
    ("count_support", ROWS, PARAMS, {"claims": CLAIMS}),
    (
        "vote",
        {"rows": [A, C]},
        {"field": "position", "mode": "plurality", "quorum": 1, "tie": "report"},
        {
            "winner": None,
            "counts": [{"key": "disputes", "count": 1}, {"key": "supports", "count": 1}],
            "ties": ["disputes", "supports"],
            "dissent": [A, C],
        },
    ),
    (
        "select_best",
        {"rows": [{"v": 2, "k": "b"}, {"v": 1}, {"v": 2, "k": "a"}]},
        {"score": "v"},
        {"best": {"v": 2, "k": "b"}, "ties": [{"v": 2, "k": "b"}, {"v": 2, "k": "a"}]},
    ),
    (
        "packetize",
        {"rows": [C, A, B]},
        {"key": "id", "size": 2},
        {"packets": [{"key": "a", "rows": [A, B]}, {"key": "c", "rows": [C]}]},
    ),
    (
        "diff",
        {"before": {"a/b": [0], "z": 1}, "after": {"a/b": [1], "b": None}},
        {},
        {
            "changes": [
                {"op": "replace", "path": "/a~1b", "before": [0], "after": [1]},
                {"op": "add", "path": "/b", "after": None},
                {"op": "remove", "path": "/z", "before": 1},
            ]
        },
    ),
    ("script", ROWS, {}, ROWS),
]


@pytest.mark.parametrize(
    ("name", "inputs", "params", "expected"), CASES, ids=[row[0] for row in CASES]
)
def test_output(name, inputs, params, expected):
    body = operator_item(name)["body"]
    assert execute(body, inputs, params, SCHEMA) == expected
    assert execute(body, copy.deepcopy(inputs), params, SCHEMA) == expected


@pytest.mark.parametrize(("name", "inputs", "params", "expected"), CASES, ids=[r[0] for r in CASES])
def test_refuses_undeclared_input(name, inputs, params, expected):
    with pytest.raises(OperatorFailure, match="/inputs"):
        execute(operator_item(name)["body"], {**inputs, "extra_field": {}}, params, SCHEMA)


EMPTY = {
    "validate": ({"rows": []}, {"passed": True, "valid": [], "failures": []}),
    "assert": ({"facts": {}}, {"passed": True}),
    "coverage_check": ({"rows": []}, {"covered": [], "missing": ["b", "d"], "extra": []}),
    "agreement_check": ({"rows": []}, {"agree": True, "dissenting": []}),
    "template": ({"values": {}}, {"text": ""}),
    "concat": ({"collections": []}, {"rows": []}),
    "join": ({"left": [], "right": []}, {"rows": []}),
    "coalesce": ({"values": []}, {"value": None}),
    "normalize": ({"rows": []}, {"rows": [], "unmapped": []}),
    "dedupe": ({"rows": []}, {"rows": [], "conflicts": []}),
    "group_by": ({"rows": []}, {"groups": []}),
    "count_support": ({"rows": []}, {"claims": []}),
    "vote": ({"rows": []}, {"winner": None, "counts": [], "ties": [], "dissent": []}),
    "select_best": ({"rows": []}, {"best": None, "ties": []}),
    "packetize": ({"rows": []}, {"packets": []}),
    "diff": ({"before": None, "after": None}, {"changes": []}),
}


@pytest.mark.parametrize(("name", "inputs", "params", "expected"), CASES, ids=[r[0] for r in CASES])
def test_empty(name, inputs, params, expected):
    empty, value = EMPTY.get(name, ({"rows": []}, {"rows": []}))
    if name == "assert":
        params = {"condition": "true"}
    if name == "template":
        params = {"template": ""}
    assert execute(operator_item(name)["body"], empty, params, SCHEMA) == value


def test_catalog_vector_and_script_limits():
    assert set(CONTRACTS) == {r[0] for r in CASES}
    assert (
        cache_key(Hash("sha256:" + 64 * "0"), [], {})
        == "sha256:52fa6ff643d68f62182e9c2fbdf5589665ddd965c9e4900de024f94f6bed234d"
    )
    body = operator_item("script")["body"]
    body["script"].update(program=[{"op": "jump", "address": 0}], max_steps=3)
    body["script"]["executable_hash"] = hash_canonical(body["script"]["program"])
    with pytest.raises(OperatorFailure, match="execution limit"):
        execute(body, ROWS, {}, None)


@pytest.mark.parametrize(
    ("name", "inputs", "params"),
    [
        ("sort", {"rows": [{"v": 2}, {"v": "2"}]}, {"by": [{"field": "v"}]}),
        ("assert", {"facts": {}}, {"condition": "unknown_fact"}),
        ("count_support", {"rows": [{**A, "evidence_ids": [""]}]}, PARAMS),
        ("packetize", {"rows": [A, A]}, {"key": "/id", "size": 2}),
        ("diff", {"before": None}, {}),
        ("template", {"values": {"x": 2}}, {"template": "${${x}}"}),
        ("select", {"rows": [{}]}, {"fields": ["missing"]}),
    ],
)
def test_malformed(name, inputs, params):
    with pytest.raises(OperatorFailure):
        execute(operator_item(name)["body"], inputs, params, None)


def test_executable_pin_excludes_only_real_type_comments():
    from mission_control.domain.catalog.operator_item import executable_source

    previous = b'rows = []\ntext = "# type: list[int]"\n'
    typed = b'rows = []  # type: list[int]\r\ntext = "# type: list[int]"\r\n'
    assert executable_source(typed) == previous
    assert compile(typed, "pinned", "exec") == compile(previous, "pinned", "exec")
    assert executable_source(typed.replace(b"rows = []", b"rows = [1]")) != previous
