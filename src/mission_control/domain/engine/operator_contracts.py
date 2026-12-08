"""Typed version-one contracts for the admitted operator catalog (12 §5.2)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

Schema = dict[str, Any]


def obj(properties: Schema, optional: tuple[str, ...] = ()) -> Schema:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": [name for name in properties if name not in optional],
    }


def array(items: Schema) -> Schema:
    return {"type": "array", "items": items}


def choice(*values: str) -> Schema:
    return {"enum": list(values)}


TEXT = {"type": "string"}
NAME = {"type": "string", "minLength": 1}
NUM = {"type": "number"}
BOOL = {"type": "boolean"}
ANY: Schema = {}
OBJECT = {"type": "object"}
ROWS = array(OBJECT)
STRINGS = array(TEXT)
NAMES = {**array(NAME), "uniqueItems": True, "minItems": 1}
BY = {
    **array(obj({"field": NAME, "direction": choice("asc", "desc")}, ("direction",))),
    "minItems": 1,
}
POSITIVE = {"type": "integer", "minimum": 1}
ROW_INPUT = obj({"rows": ROWS})
ROW_RESULT = obj({"rows": ROWS})
EMPTY = obj({})
CONTRACTS: dict[str, tuple[Schema, Schema, Schema]] = {
    "validate": (
        {
            **obj({"rows": array(ANY), "value": ANY}, ("rows", "value")),
            "minProperties": 1,
            "maxProperties": 1,
        },
        obj({"schema": NAME}),
        obj({"passed": BOOL, "valid": array(ANY), "failures": ROWS}),
    ),
    "assert": (obj({"facts": OBJECT}), obj({"condition": TEXT}), obj({"passed": BOOL})),
    "coverage_check": (
        ROW_INPUT,
        obj({"subject_key": NAME, "subjects": {**STRINGS, "uniqueItems": True}}),
        obj({"covered": STRINGS, "missing": STRINGS, "extra": STRINGS}),
    ),
    "agreement_check": (
        ROW_INPUT,
        obj({"fields": NAMES, "tolerance": {**NUM, "minimum": 0}}, ("tolerance",)),
        obj({"agree": BOOL, "dissenting": ROWS}),
    ),
    "select": (ROW_INPUT, obj({"fields": NAMES}), ROW_RESULT),
    "filter": (ROW_INPUT, obj({"where": TEXT}), ROW_RESULT),
    "sort": (ROW_INPUT, obj({"by": BY}), ROW_RESULT),
    "top_k": (ROW_INPUT, obj({"by": BY, "k": {"type": "integer", "minimum": 0}}), ROW_RESULT),
    "template": (obj({"values": OBJECT}), obj({"template": TEXT}), obj({"text": TEXT})),
    "concat": (obj({"collections": array(array(ANY))}), EMPTY, obj({"rows": array(ANY)})),
    "join": (
        obj({"left": ROWS, "right": ROWS}),
        obj(
            {"left_key": NAME, "right_key": NAME, "mode": choice("inner", "left", "outer")},
            ("mode",),
        ),
        ROW_RESULT,
    ),
    "coalesce": (obj({"values": array(ANY)}), EMPTY, obj({"value": ANY})),
    "normalize": (
        ROW_INPUT,
        obj({"field": NAME, "vocabulary": {"type": "object", "additionalProperties": TEXT}}),
        obj({"rows": ROWS, "unmapped": STRINGS}),
    ),
    "dedupe": (
        ROW_INPUT,
        obj({"key": NAME, "conflicts": choice("keep_distinct", "first", "error")}),
        obj({"rows": ROWS, "conflicts": ROWS}),
    ),
    "group_by": (ROW_INPUT, obj({"key": NAME}), obj({"groups": ROWS})),
    "count_support": (
        ROW_INPUT,
        obj(
            {
                "claim_key": NAME,
                "value_key": NAME,
                "evidence_key": NAME,
                "conflicts": choice("keep_distinct"),
            },
            ("value_key", "conflicts"),
        ),
        obj({"claims": ROWS}),
    ),
    "vote": (
        ROW_INPUT,
        obj(
            {
                "field": NAME,
                "quorum": POSITIVE,
                "tie": choice("report", "first_key"),
                "mode": choice("plurality", "majority"),
            }
        ),
        obj(
            {
                "winner": {"type": ["null", "string"]},
                "counts": ROWS,
                "ties": STRINGS,
                "dissent": ROWS,
            }
        ),
    ),
    "select_best": (
        ROW_INPUT,
        obj({"score": NAME, "direction": choice("min", "max")}, ("direction",)),
        obj({"best": {"type": ["null", "object"]}, "ties": ROWS}),
    ),
    "packetize": (ROW_INPUT, obj({"key": NAME, "size": POSITIVE}), obj({"packets": ROWS})),
    "diff": (obj({"before": ANY, "after": ANY}), EMPTY, obj({"changes": ROWS})),
    "script": (ROW_INPUT, EMPTY, ROW_RESULT),
}


class OperatorFailure(ValueError):
    def __init__(self, pointer: str, reason: str) -> None:
        self.pointer = pointer
        self.reason = reason
        super().__init__(f"{pointer}: {reason}")


def check_schema(schema: Mapping[str, Any], value: Any, prefix: str) -> None:
    from jsonschema import Draft202012Validator

    error = next(Draft202012Validator(schema).iter_errors(value), None)
    if error is not None:
        suffix = "".join(
            "/" + str(p).replace("~", "~0").replace("/", "~1") for p in error.absolute_path
        )
        raise OperatorFailure(prefix + suffix, error.message)
