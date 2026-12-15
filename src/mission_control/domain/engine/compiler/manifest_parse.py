"""Pass 1, `parse_and_schema` (03, A1 steps 1.1 to 1.3): the bytes to one document, the document
against the manifest schema, and the document to the manifest's types of section 5.

    read_manifest(data) -> ParsedDocument | DraftFinding     1.1 and 1.2; a refusal ends the compile
    check_schema(document, schema, ...) -> [DraftFinding]  1.3, with what a schema cannot say
    to_manifest(document) -> Manifest                         the declared types, read leniently

`to_manifest` reads every value it can and leaves out what has the wrong shape, so that the later
passes run on a document that has findings (R-03-46); what pass 1 refused is not whole (A1).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

import jsonschema

from mission_control.domain.engine.compiler.edit_distance import nearest_one
from mission_control.domain.engine.compiler.findings import DraftFinding, Edit, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import (
    entry_name,
    join,
    make_pointer,
    split,
    walk_path,
)
from mission_control.domain.engine.compiler.manifest_types import (
    FACT_TYPES,
    INPUT_FORMS,
    JOIN_WORDS,
    PLACEMENTS,
    ROUTE_MODES,
    SEVERITIES,
    SOURCE_WORDS,
    CelKey,
    CheckUse,
    DeclaredFact,
    Environment,
    Group,
    JoinRule,
    JsonPointer,
    Key,
    Manifest,
    NeedDecl,
    OutputContract,
    Quorum,
    Ref,
    Route,
    RouteBranch,
    StageDecl,
    StageInputBinding,
    TransferDecl,
    Workflow,
    WorkflowInput,
)
from mission_control.domain.engine.compiler.refusal_texts import excerpt
from mission_control.domain.engine.compiler.yaml_document import (
    MAX_MANIFEST_BYTES,
    ParsedDocument,
    read_document,
)
from mission_control.domain.engine.expressions import CEL_RESERVED

SYSTEM_FACTS = (
    ("status", "string"),
    ("attempt", "integer"),
    ("iteration", "integer"),
    ("items_total", "integer"),
    ("items_accepted", "integer"),
    ("items_failed", "integer"),
    ("cost_used", "number"),
)
SYSTEM_FACT_NAMES = frozenset(name for name, _ in SYSTEM_FACTS)
SCHEMA_WHY = "One schema, the one compile reads."
STAGE_COMMON = frozenset(
    {
        "key",
        "kind",
        "title",
        "serves",
        "inputs",
        "outputs",
        "after",
        "join",
        "when",
        "routes",
        "attempts",
        "on_reject",
        "on_fail",
        "environment",
    }
)
FORMS_WITH_SCHEMA = ("structured", "collection")
FORMS_WITH_MEDIA_TYPE = ("file", "text")


def _invalid(
    reason: str,
    where: str,
    what: str,
    why: str = SCHEMA_WHY,
    edit: Edit | None = None,
    text: str | None = None,
) -> DraftFinding:
    text = text or _remedy_text(reason, where, edit)
    return DraftFinding("SCHEMA_INVALID", reason, JsonPointer(where), what, why, Remedy(text, edit))


def _listed(values: Sequence[object], limit: int = 12) -> str:
    shown = [f"`{v}`" for v in values[:limit]]
    return ", ".join(shown) + (f" and {len(values) - limit} more" if len(values) > limit else "")


def _options(schema: object, key: str) -> list[object]:
    """The values the schema allows for `key` of an object, when it lists them (enum or const)."""
    properties = schema.get("properties") if isinstance(schema, Mapping) else None
    prop = properties.get(key) if isinstance(properties, Mapping) else None
    if not isinstance(prop, Mapping):
        return []
    if isinstance(prop.get("enum"), list):
        return list(prop["enum"])
    if "const" in prop:
        return [prop["const"]]
    return []


def _remedy_text(reason: str, where: str, edit: Edit | None) -> str:
    if edit is not None and edit.op == "replace":
        return f"Write `{edit.value}` at `{where}`."
    if edit is not None and edit.op == "add":
        return f"Add `{split(where)[-1]}: {edit.value}`."
    return {
        "too_large": "Write a manifest of at most 1,048,576 bytes.",
        "not_yaml": "Write one YAML 1.2 document, a mapping at the top, with no anchor, alias, "
        "tag or merge key.",
        "duplicate_key": "Keep one of the two entries of the key.",
        "unknown_key": "Remove the key, or write it where the manifest schema has it.",
        "missing_key": "Add the key.",
        "wrong_type": "Write a value of the type the manifest schema gives.",
        "bad_value": "Write a value the manifest schema allows.",
        "reserved_name": "Choose another name.",
    }[reason]


def read_manifest(data: bytes) -> ParsedDocument | DraftFinding:
    """Steps 1.1 and 1.2: the document, or the one refusal that ends the compile."""
    parsed = read_document(data, MAX_MANIFEST_BYTES)
    if isinstance(parsed, ParsedDocument):
        return parsed
    if parsed.reason == "duplicate_key":
        by_position = parsed.path if parsed.key in ("key", "name") else None
        where = make_pointer(parsed.document, parsed.path, by_position)
        why = f"{SCHEMA_WHY} A mapping holds each key once (R-03-9)."
        return _invalid("duplicate_key", where, parsed.what, why)
    why = f"{SCHEMA_WHY} A manifest is one YAML 1.2 document of at most 1,048,576 bytes (R-03-9)."
    return _invalid(parsed.reason, "", parsed.what, why)


# --- 1.3: the schema, and what it cannot say ----------------------------------------------------


def check_schema(
    document: Mapping[str, object],
    schema: Mapping[str, object],
    kind_keys: Callable[[str], frozenset[str] | None],
) -> list[DraftFinding]:
    """Step 1.3, by the schema. `kind_keys(kind)` gives the keys a kind's fragment adds, or None
    when no fragment is registered for the kind, whose own fields are then not validated."""
    validator = jsonschema.Draft202012Validator(schema)
    found: list[DraftFinding] = []
    for error in validator.iter_errors(document):
        found += _from_error(document, error, kind_keys)
    return found


def _from_error(
    document: Mapping[str, object],
    error: jsonschema.ValidationError,
    kind_keys: Callable[[str], frozenset[str] | None],
) -> list[DraftFinding]:
    path = list(error.absolute_path)
    where = make_pointer(document, path)
    validator = error.validator
    instance = error.instance
    if validator in ("additionalProperties", "unevaluatedProperties"):
        allowed = _allowed_keys(error, kind_keys)
        extras = [k for k in instance if k not in allowed] if isinstance(instance, dict) else []
        found = []
        for key in extras:
            near = nearest_one(key, allowed)
            hint = (
                f"Rename `{key}` to `{near}`, or remove it."
                if near
                else f"Remove `{key}`; the keys here are {_listed(sorted(allowed))}."
            )
            found.append(
                _invalid(
                    "unknown_key",
                    join(where, key),
                    f"`{key}` is not a key the manifest schema has at `{where or '/'}`.",
                    text=hint,
                )
            )
        return found
    if validator == "required":
        missing = [k for k in cast(list[str], error.validator_value) if k not in instance]
        found = []
        for key in missing:
            edit = None
            if where == "" and key == "manifest_version":
                edit = Edit("add", JsonPointer("/manifest_version"), 1)
            what = f"`{where or '/'}` has no `{key}`, which the manifest schema requires there."
            # What the key may hold, from the schema itself, so the fix needs no second lookup.
            options = _options(error.schema, key)
            text = f"Add `{key}`: one of {_listed(options)}." if options and edit is None else None
            found.append(_invalid("missing_key", where, what, edit=edit, text=text))
        return found
    if validator == "type":
        expected = error.validator_value
        what = f"`{where}` holds {_show(instance)}, which is not of the type {expected}."
        return [_invalid("wrong_type", where, what)]
    if validator in ("enum", "const"):
        values: list[Any] = (
            list(error.validator_value) if validator == "enum" else [error.validator_value]
        )
        edit = None
        if isinstance(instance, str):
            near = nearest_one(instance, [a for a in values if isinstance(a, str)])
            if near is not None:
                edit = Edit("replace", where, near)
        shown = ", ".join(str(a) for a in values)
        what = f"`{where}` holds {_show(instance)}, which is not one of: {shown}."
        return [_invalid("bad_value", where, what, edit=edit)]
    if validator == "pattern":
        what = f"`{where}` holds {_show(instance)}, which does not match `{error.validator_value}`."
        return [_invalid("bad_value", where, what)]
    what = f"`{where}` holds {_show(instance)}: {excerpt(error.message)}."
    return [_invalid("bad_value", where, what)]


def _allowed_keys(
    error: jsonschema.ValidationError, kind_keys: Callable[[str], frozenset[str] | None]
) -> frozenset[str]:
    schema = error.schema if isinstance(error.schema, dict) else {}
    keys = set(schema.get("properties", {}))
    if error.validator == "unevaluatedProperties" and isinstance(error.instance, dict):
        kind = error.instance.get("kind")
        own = kind_keys(kind) if isinstance(kind, str) else None
        if own is None:  # no fragment: the kind's own fields are not validated
            return frozenset(error.instance)
        keys |= own
    return frozenset(keys)


def _show(value: object) -> str:
    if isinstance(value, str):
        return f"`{excerpt(value)}`"
    if isinstance(value, dict | list):
        return f"a {'mapping' if isinstance(value, dict) else 'list'}"
    return f"`{value}`"


def check_stage_fields(
    document: Mapping[str, object],
    paths: Sequence[Sequence[str | int]],
    standard_outputs: Callable[[str], frozenset[str]],
) -> list[DraftFinding]:
    """What the schema cannot say, for the stage at each path: reserved names, exactly one
    binding source, and a schema or a media type on a form that takes none."""
    found: list[DraftFinding] = []
    for path in paths:
        node = walk_path(document, path)
        if not isinstance(node, dict):
            continue
        stage = node
        base: list[str | int] = list(path)
        key = stage.get("key")
        if isinstance(key, str) and (key in CEL_RESERVED or key in SOURCE_WORDS):
            where = make_pointer(document, [*base, "key"])
            what = f"The stage key `{key}` is a reserved word: {_reserved_kind(key)}."
            found.append(_invalid("reserved_name", where, what))
        kind = stage.get("kind")
        reserved_outputs = standard_outputs(kind) if isinstance(kind, str) else frozenset()
        for b, binding in enumerate(_list(stage.get("inputs"))):
            if not isinstance(binding, dict):
                continue
            written = [f for f in ("from", "from_any", "collect") if f in binding]
            where = make_pointer(document, [*base, "inputs", b])
            if not written:
                what = f"The binding `{where}` has none of `from`, `from_any` and `collect`."
                found.append(_invalid("missing_key", where, what))
            elif len(written) > 1:
                what = f"The binding `{where}` has {' and '.join(written)}; it takes exactly one."
                found.append(_invalid("bad_value", where, what))
        for o, output in enumerate(_list(stage.get("outputs"))):
            if not isinstance(output, dict):
                continue
            name = output.get("name")
            if isinstance(name, str) and name in reserved_outputs:
                where = make_pointer(document, [*base, "outputs", o, "name"])
                what = f"`{name}` is a standard output of every `{kind}` stage."
                found.append(_invalid("reserved_name", where, what))
            form = output.get("form")
            if isinstance(form, str):
                if "schema" in output and form not in FORMS_WITH_SCHEMA:
                    where = make_pointer(document, [*base, "outputs", o, "schema"])
                    what = f"An output of the form `{form}` takes no `schema`."
                    found.append(_invalid("bad_value", where, what))
                if "media_type" in output and form not in FORMS_WITH_MEDIA_TYPE:
                    where = make_pointer(document, [*base, "outputs", o, "media_type"])
                    what = f"An output of the form `{form}` takes no `media_type`."
                    found.append(_invalid("bad_value", where, what))
            for f, fact in enumerate(_list(output.get("facts"))):
                fact_name = fact.get("name") if isinstance(fact, dict) else None
                if isinstance(fact_name, str) and (
                    fact_name in CEL_RESERVED or fact_name in SYSTEM_FACT_NAMES
                ):
                    where = make_pointer(document, [*base, "outputs", o, "facts", f, "name"])
                    what = (
                        f"The fact name `{fact_name}` is a reserved word: "
                        f"{_reserved_kind(fact_name)}."
                    )
                    found.append(_invalid("reserved_name", where, what))
    return found


def _reserved_kind(word: str) -> str:
    if word in CEL_RESERVED:
        return "a reserved word of CEL"
    if word in SYSTEM_FACT_NAMES:
        return "the name of a system fact"
    return "the first word of a binding source"


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


# --- the declared types, read leniently ----------------------------------------------------------


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _strs(value: object) -> tuple[str, ...]:
    return tuple(v for v in _list(value) if isinstance(v, str))


def _map(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _environment(value: object) -> Environment | None:
    if not isinstance(value, dict):
        return None
    return Environment(
        provider=cast(Ref | None, _str(value.get("provider"))),
        model=cast(Ref | None, _str(value.get("model"))),
        sandbox=_map(value["sandbox"]) if "sandbox" in value else None,
        capabilities=_map(value["capabilities"]) if "capabilities" in value else None,
        approval_policy=_map(value["approval_policy"]) if "approval_policy" in value else None,
        budget=_map(value["budget"]) if "budget" in value else None,
        max_sessions=_int(value.get("max_sessions")),
    )


def _join(value: object) -> JoinRule | None:
    if isinstance(value, str) and value in JOIN_WORDS:
        return cast(JoinRule, value)
    if isinstance(value, dict) and isinstance(value.get("quorum"), dict):
        q = value["quorum"]
        k = _int(q.get("k"))
        return None if k is None else Quorum(k, bool(_bool(q.get("cancel_rest"))))
    if isinstance(value, dict) and isinstance(value.get("group"), dict):
        g = value["group"]
        threshold = _int(g.get("threshold"))
        members = tuple(CelKey(m) for m in _strs(g.get("members")))
        if threshold is None:
            return None
        return Group(members, threshold, _strs(g.get("subjects")))
    return None


def _on_outcome(value: object) -> str | Mapping[str, str] | None:
    if value == "fail":
        return "fail"
    if isinstance(value, dict) and isinstance(value.get("route"), str):
        return {"route": value["route"]}
    return None


def _binding(value: dict[str, Any], position: int) -> StageInputBinding:
    needs = value.get("needs")
    need = None
    if isinstance(needs, dict):
        need = NeedDecl(
            fields=_strs(needs.get("fields")),
            form=cast(Any, _str(needs.get("form"))),
            facts=_strs(needs.get("facts")),
            max_bytes=_int(needs.get("max_bytes")),
            opened=_bool(needs.get("opened")),
            all_pages=_bool(needs.get("all_pages")),
            registered_by=_str(needs.get("registered_by")),
            sections=_strs(needs.get("sections")),
        )
    name = _str(value.get("name")) or str(position)
    placement = value.get("placement")
    return StageInputBinding(
        name=Key(name),
        from_=_str(value.get("from")),
        from_any=_strs(value.get("from_any")),
        collect=_strs(value.get("collect")),
        select=cast(JsonPointer | None, _str(value.get("select"))),
        placement=cast(Any, placement if placement in PLACEMENTS else None),
        required=_bool(value.get("required")),
        needs=need,
        owned={k: v for k, v in value.items() if k not in _BINDING_KEYS},
    )


_BINDING_KEYS = frozenset(
    {"name", "from", "from_any", "collect", "select", "placement", "required", "needs"}
)


def _output(value: dict[str, Any], position: int) -> OutputContract:
    checks = None
    if "checks" in value:
        checks = tuple(
            CheckUse(
                use=Ref(c["use"]),
                params=_map(c.get("params")) if "params" in c else None,
                severity=cast(Any, c.get("severity") if c.get("severity") in SEVERITIES else None),
            )
            for c in _list(value.get("checks"))
            if isinstance(c, dict) and isinstance(c.get("use"), str)
        )
    facts = None
    if "facts" in value:
        facts = tuple(
            DeclaredFact(CelKey(f["name"]), JsonPointer(f["pointer"]), f["type"])
            for f in _list(value.get("facts"))
            if isinstance(f, dict)
            and isinstance(f.get("name"), str)
            and isinstance(f.get("pointer"), str)
            and f.get("type") in FACT_TYPES
        )
    return OutputContract(
        name=Key(_str(value.get("name")) or str(position)),
        profile=cast(Ref | None, _str(value.get("profile"))),
        content_type=_str(value.get("content_type")),
        form=cast(Any, _str(value.get("form"))),
        schema=cast(Ref | None, _str(value.get("schema"))),
        media_type=_str(value.get("media_type")),
        required=_bool(value.get("required")),
        max_bytes=_int(value.get("max_bytes")),
        checks=checks,
        digest=_map(value["digest"]) if "digest" in value else None,
        facts=facts,
        requires=tuple(_map(r) for r in _list(value["requires"])) if "requires" in value else None,
    )


def to_stage(value: dict[str, Any], position: int) -> StageDecl:
    """One stage, read leniently."""
    routes = []
    for r in _list(value.get("routes")):
        if not isinstance(r, dict):
            continue
        branches = tuple(
            RouteBranch(
                _str(b.get("when")) or "", tuple(CelKey(k) for k in _strs(b.get("release")))
            )
            for b in _list(r.get("branches"))
            if isinstance(b, dict)
        )
        mode = r.get("mode") if r.get("mode") in ROUTE_MODES else "exclusive"
        routes.append(
            Route(cast(Any, mode), branches, tuple(CelKey(k) for k in _strs(r.get("else"))))
        )
    return StageDecl(
        key=CelKey(_str(value.get("key")) or str(position)),
        kind=_str(value.get("kind")) or "",
        title=_str(value.get("title")),
        serves=_strs(value.get("serves")),
        inputs=tuple(
            _binding(b, i) for i, b in enumerate(_list(value.get("inputs"))) if isinstance(b, dict)
        ),
        outputs=tuple(
            _output(o, i) for i, o in enumerate(_list(value.get("outputs"))) if isinstance(o, dict)
        ),
        after=tuple(CelKey(k) for k in _strs(value.get("after"))),
        join=_join(value.get("join")),
        when=_str(value.get("when")),
        routes=tuple(routes),
        attempts=_int(value.get("attempts")),
        on_reject=_on_outcome(value.get("on_reject")),
        on_fail=_on_outcome(value.get("on_fail")),
        environment=_environment(value.get("environment")),
        kind_fields={
            k: v
            for k, v in value.items()
            if k not in STAGE_COMMON
            or (k == "routes" and value.get("kind") == "knowledge" and isinstance(v, str))
        },
    )


def to_stages(value: object) -> tuple[StageDecl, ...]:
    return tuple(to_stage(s, i) for i, s in enumerate(_list(value)) if isinstance(s, dict))


def to_manifest(document: Mapping[str, object]) -> Manifest:
    """The manifest's declared types, read leniently from a document that parsed."""
    workflow = _map(document.get("workflow"))
    inputs = []
    for i, w in enumerate(_list(workflow.get("inputs"))):
        if not isinstance(w, dict):
            continue
        form = w.get("form")
        inputs.append(
            WorkflowInput(
                name=Key(_str(w.get("name")) or str(i)),
                form=cast(Any, form if form in INPUT_FORMS else None),
                schema=cast(Ref | None, _str(w.get("schema"))),
                media_type=_str(w.get("media_type")),
                max_bytes=_int(w.get("max_bytes")),
                from_=_str(w.get("from")),
                required=_bool(w.get("required")),
            )
        )
    transfer = workflow.get("transfer")
    purpose = workflow.get("purpose")
    return Manifest(
        manifest_version=_int(document.get("manifest_version")) or 0,
        workflow=Workflow(
            key=Key(_str(workflow.get("key")) or ""),
            stages=to_stages(workflow.get("stages")),
            title=_str(workflow.get("title")),
            inputs=tuple(inputs),
            environment=_environment(workflow.get("environment")),
            transfer=(
                TransferDecl(cast(Ref | None, _str(transfer.get("profile"))))
                if isinstance(transfer, dict)
                else None
            ),
            fail_fast=_bool(workflow.get("fail_fast")),
            gated_tool_classes=cast(Any, _strs(workflow.get("gated_tool_classes"))),
            owned={k: v for k, v in workflow.items() if k not in Workflow.__dataclass_fields__},
            purpose="analysis" if purpose == "analysis" else None,
        ),
    )


__all__ = [
    "SYSTEM_FACTS",
    "check_schema",
    "entry_name",
    "read_manifest",
    "to_manifest",
    "to_stage",
    "to_stages",
]
