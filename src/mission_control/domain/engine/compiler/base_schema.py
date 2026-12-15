"""The base manifest schema: one JSON Schema 2020-12 document written from 03's section 5 (R-03-11).

`base_schema()` returns a fresh copy. `Registries.manifest_schema()` joins every registered fragment
into it at its place (7.3, 7.4): a kind's fragment under `$defs/stage` as `if kind == <kind> then
<its document>`, and the fragment of one of the seven places into that place's `properties`. A key
another specification owns exists here only through its owner's fragment, so before that it is
`SCHEMA_INVALID`, `unknown_key` (5's "How to read this section").

What a schema cannot say well is the compiler's own code in pass 1 (`manifest_parse`): a reserved
word, exactly one of `from`, `from_any` and `collect`, and a `schema` or `media_type` on a form that
takes none.
"""

from __future__ import annotations

import copy
from typing import Any

from mission_control.domain.engine.compiler.manifest_types import (
    FACT_TYPES,
    FORMS,
    GATED_TOOL_CLASSES,
    INPUT_FORMS,
    JOIN_WORDS,
    PLACEMENTS,
    ROUTE_MODES,
    SEVERITIES,
)

REF_PATTERN = r"^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]*@([0-9][0-9a-z.]*|latest)$"
KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
CEL_KEY_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
POINTER_PATTERN = r"^(/([^~/]|~[01])*)*$"
MEDIA_TYPE_PATTERN = (
    r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}$"
)

_REF = {"type": "string", "pattern": REF_PATTERN}
_KEY = {"type": "string", "pattern": KEY_PATTERN}
_CEL_KEY = {"type": "string", "pattern": CEL_KEY_PATTERN}
_POINTER = {"type": "string", "pattern": POINTER_PATTERN}
_CEL_KEYS = {"type": "array", "items": _CEL_KEY}
_STRINGS = {"type": "array", "items": {"type": "string"}}
_POSITIVE = {"type": "integer", "minimum": 1}

_ON_OUTCOME = {
    "if": {"type": "string"},
    "then": {"const": "fail"},
    "else": {
        "type": "object",
        "required": ["route"],
        "additionalProperties": False,
        "properties": {"route": _CEL_KEY},
    },
}

_JOIN = {
    "if": {"type": "string"},
    "then": {"enum": list(JOIN_WORDS)},
    "else": {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 1,
        "additionalProperties": False,
        "properties": {
            "quorum": {
                "type": "object",
                "required": ["k"],
                "additionalProperties": False,
                "properties": {"k": _POSITIVE, "cancel_rest": {"type": "boolean"}},
            },
            "group": {
                "type": "object",
                "required": ["members", "threshold", "subjects"],
                "additionalProperties": False,
                "properties": {
                    "members": {**_CEL_KEYS, "minItems": 1, "uniqueItems": True},
                    "threshold": _POSITIVE,
                    "subjects": {
                        "type": "array",
                        "uniqueItems": True,
                        "items": {"type": "string", "minLength": 1},
                    },
                },
            },
        },
    },
}

_BASE: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://mission-control.local/schemas/manifest/1",
    "title": "Mission Control workflow manifest",
    "type": "object",
    "required": ["manifest_version", "workflow"],
    "additionalProperties": False,
    "properties": {
        "manifest_version": {"type": "integer", "const": 1},
        "workflow": {"$ref": "#/$defs/workflow"},
    },
    "$defs": {
        "workflow": {
            "type": "object",
            "required": ["key", "stages"],
            "additionalProperties": False,
            "properties": {
                "key": _KEY,
                "title": {"type": "string"},
                "inputs": {"type": "array", "items": {"$ref": "#/$defs/workflow_input"}},
                "environment": {"$ref": "#/$defs/environment"},
                "transfer": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"profile": _REF},
                },
                "fail_fast": {"type": "boolean"},
                "gated_tool_classes": {
                    "type": "array",
                    "items": {"enum": list(GATED_TOOL_CLASSES)},
                },
                "purpose": {"enum": ["analysis"]},
                "stages": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"$ref": "#/$defs/stage"},
                },
            },
        },
        "workflow_input": {
            "type": "object",
            "required": ["name"],
            "additionalProperties": False,
            "if": {"required": ["media_type"]},
            "then": {
                "required": ["form"],
                "properties": {"form": {"const": "file"}, "schema": False, "from": False},
            },
            "properties": {
                "name": _KEY,
                "form": {"enum": list(INPUT_FORMS)},
                "media_type": {"type": "string", "pattern": MEDIA_TYPE_PATTERN},
                "schema": _REF,
                "max_bytes": _POSITIVE,
                "from": {"type": "string"},
                "required": {"type": "boolean"},
            },
        },
        "environment": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"provider": _REF, "model": _REF, "max_sessions": _POSITIVE},
        },
        "stage_environment": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"provider": _REF, "model": _REF},
        },
        "stage": {
            "type": "object",
            "required": ["key", "kind"],
            "properties": {
                "key": _CEL_KEY,
                "kind": {"type": "string"},
                "title": {"type": "string"},
                "serves": _STRINGS,
                "inputs": {"type": "array", "items": {"$ref": "#/$defs/binding"}},
                "outputs": {"type": "array", "items": {"$ref": "#/$defs/output"}},
                "after": _CEL_KEYS,
                "join": _JOIN,
                "when": {"type": "string"},
                "routes": {"type": "array", "items": {"$ref": "#/$defs/route"}},
                "attempts": {"type": "integer", "minimum": 0},
                "on_reject": _ON_OUTCOME,
                "on_fail": _ON_OUTCOME,
                "environment": {"$ref": "#/$defs/stage_environment"},
            },
            # The kinds' fragments are joined here by `Registries.manifest_schema()`.
            "allOf": [],
            "unevaluatedProperties": False,
        },
        "binding": {
            "type": "object",
            "required": ["name"],
            "additionalProperties": False,
            "allOf": [
                {
                    "if": {"required": ["scope"]},
                    "then": {"required": ["from"], "properties": {"from": {"const": "navigation"}}},
                },
                {
                    "if": {"required": ["from"], "properties": {"from": {"const": "navigation"}}},
                    "then": {
                        "required": ["scope", "placement"],
                        "properties": {"placement": {"const": "file"}},
                    },
                },
            ],
            "properties": {
                "name": _KEY,
                "scope": {"const": "workflow_model"},
                "from": {"type": "string"},
                "from_any": _STRINGS,
                "collect": _STRINGS,
                "select": _POINTER,
                "placement": {"enum": list(PLACEMENTS)},
                "required": {"type": "boolean"},
                "needs": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "fields": _STRINGS,
                        "form": {"enum": list(FORMS)},
                        "facts": _STRINGS,
                        "opened": {"type": "boolean"},
                        "all_pages": {"type": "boolean"},
                        "registered_by": _KEY,
                        "sections": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 4,
                            "uniqueItems": True,
                            "items": {**_POINTER, "minLength": 1, "maxLength": 120},
                        },
                        "max_bytes": _POSITIVE,
                    },
                },
            },
        },
        "output": {
            "type": "object",
            "required": ["name"],
            "additionalProperties": False,
            "properties": {
                "name": _KEY,
                "profile": _REF,
                "content_type": {
                    "type": "string",
                    "pattern": "^[a-z][a-z0-9-]{0,63}:[a-z][a-z0-9_]{0,63}@[1-9][0-9]*$",
                },
                "form": {"enum": list(FORMS)},
                "schema": _REF,
                "media_type": {"type": "string", "pattern": MEDIA_TYPE_PATTERN},
                "required": {"type": "boolean"},
                "max_bytes": _POSITIVE,
                "checks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["use"],
                        "additionalProperties": False,
                        "properties": {
                            "use": _REF,
                            "params": {"type": "object"},
                            "severity": {"enum": list(SEVERITIES)},
                        },
                    },
                },
                "facts": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["name", "pointer", "type"],
                        "additionalProperties": False,
                        "properties": {
                            "name": _CEL_KEY,
                            "pointer": _POINTER,
                            "type": {"enum": list(FACT_TYPES)},
                        },
                    },
                },
            },
        },
        "route": {
            "type": "object",
            "required": ["mode", "branches"],
            "additionalProperties": False,
            "properties": {
                "mode": {"enum": list(ROUTE_MODES)},
                "branches": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "required": ["when", "release"],
                        "additionalProperties": False,
                        "properties": {"when": {"type": "string"}, "release": _CEL_KEYS},
                    },
                },
                "else": _CEL_KEYS,
            },
        },
    },
}

# The seven places a fragment applies to (7.4), besides `kind:<a registered kind>`: the one
# closed set registration checks `applies_to` against.
FRAGMENT_PLACES = (
    "manifest",
    "workflow",
    "workflow_input",
    "workflow_environment",
    "stage",
    "environment",
    "binding",
    "output",
)
KIND_PLACE = "kind:"  # `kind:<kind>`: a stage of that kind

# Where each place but `manifest` (the document itself) lives in the base schema's `$defs`.
PLACE_DEFS = {
    "workflow": ("workflow",),
    "workflow_input": ("workflow_input",),
    "workflow_environment": ("environment",),
    "stage": ("stage",),
    "environment": ("environment", "stage_environment"),
    "binding": ("binding",),
    "output": ("output",),
}


def base_schema() -> dict[str, Any]:
    """A fresh copy of the base schema."""
    return copy.deepcopy(_BASE)
