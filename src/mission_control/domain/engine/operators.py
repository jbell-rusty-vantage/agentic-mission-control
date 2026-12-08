"""Deterministic operations on pinned, ordered JSON values (12 §5.2)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from mission_control.domain.engine.canonical_json import Hash, hash_canonical, write_canonical
from mission_control.domain.engine.expressions import (
    CelExpressionEvaluator,
    ExpressionError,
    ExpressionFault,
    FactName,
    FactType,
    FactTypes,
)
from mission_control.domain.engine.operator_contracts import (
    CONTRACTS,
    OperatorFailure,
    check_schema,
)

JsonMap = dict[str, Any]
Rows = list[JsonMap]


def cache_key(pin: Hash, inputs: Sequence[Hash], params: Mapping[str, Any]) -> Hash:
    return hash_canonical(["operator-result-v1", pin, list(inputs), hash_canonical(params)])


def _escape(part: str) -> str:
    return part.replace("~", "~0").replace("/", "~1")


def _tokens(path: str) -> list[str]:
    if not path.startswith("/"):
        return [path]
    if re.search("~(?![01])", path):
        raise OperatorFailure("/params", f"invalid JSON pointer {path}")
    return [s.replace("~1", "/").replace("~0", "~") for s in path[1:].split("/")]


def _get(row: Any, path: str, location: str) -> Any:
    value = row
    for token in _tokens(path):
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif (
            isinstance(value, list)
            and re.fullmatch("0|[1-9][0-9]*", token)
            and int(token) < len(value)
        ):
            value = value[int(token)]
        else:
            raise OperatorFailure(location + "/" + _escape(token), "missing field")
        location += "/" + _escape(token)
    return value


def _type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return type(value).__name__


def _keys(
    rows: Rows, path: str, location: str = "/inputs/rows", *, ordered: bool = True
) -> list[Any]:
    keys = []  # type: list[Any]
    for i, row in enumerate(rows):
        key = _get(row, path, f"{location}/{i}")
        if key is None or isinstance(key, (list, dict)):
            raise OperatorFailure(f"{location}/{i}", f"{path} must be a non-null scalar")
        if ordered and keys and _type(keys[0]) != _type(key):
            raise OperatorFailure(f"{location}/{i}", f"mixed types for {path}")
        keys.append(key)
    return keys


def _predicate(text: str, row: JsonMap, pointer: str) -> bool:
    types = {}
    facts = {}
    for key, value in row.items():
        name = FactName(key)
        kind = {bool: "boolean", int: "integer", float: "number", str: "string"}.get(type(value))
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            kind = "list_of_string"
        if kind:
            types[name] = cast(FactType, kind)
            facts[name] = value
    evaluator = CelExpressionEvaluator()
    program = evaluator.compile(text, FactTypes(types))
    if isinstance(program, ExpressionError):
        raise OperatorFailure(pointer, program.message)
    try:
        value = evaluator.eval(program, facts)
    except ExpressionFault as error:
        raise OperatorFailure(pointer, str(error)) from error
    if value is None:
        raise OperatorFailure(pointer, "unknown predicate")
    return value


def _diff(before: Any, after: Any, path: str = "") -> Rows:
    if write_canonical(before) == write_canonical(after):
        return []
    if not isinstance(before, dict) or not isinstance(after, dict):
        return [{"op": "replace", "path": path, "before": before, "after": after}]
    changes = []
    for name in sorted(before.keys() | after.keys()):
        child = path + "/" + _escape(name)
        if name not in before:
            changes.append({"op": "add", "path": child, "after": after[name]})
        elif name not in after:
            changes.append({"op": "remove", "path": child, "before": before[name]})
        else:
            changes.extend(_diff(before[name], after[name], child))
    return changes


def _count(rows: Rows, p: JsonMap) -> JsonMap:
    claim, evidence, assertion = p["claim_key"], p["evidence_key"], p.get("value_key")
    claims = _keys(rows, claim)
    values = _keys(rows, assertion) if assertion else [None] * len(rows)
    grouped: dict[tuple[Any, Any], set[str]] = defaultdict(set)
    for i, (row, key, value) in enumerate(zip(rows, claims, values, strict=True)):
        ids = _get(row, evidence, f"/inputs/rows/{i}")
        if not isinstance(ids, list) or not all(isinstance(k, str) and k for k in ids):
            raise OperatorFailure(f"/inputs/rows/{i}", f"{evidence} must be a list of nonempty IDs")
        grouped[key, value].update(ids)
    output = []
    for (key, value), ids_set in sorted(grouped.items()):
        record = {
            _tokens(claim)[-1]: key,
            _tokens(evidence)[-1]: sorted(ids_set),
            "support": len(ids_set),
        }
        if assertion:
            record[_tokens(assertion)[-1]] = value
        output.append(record)
    return {"claims": output}


def _dedupe(rows: Rows, p: JsonMap) -> JsonMap:
    history: dict[bytes, dict[bytes, list[int]]] = {}
    keys: dict[bytes, Any] = {}
    kept = []
    for i, key in enumerate(_keys(rows, p["key"], ordered=False)):
        identity = write_canonical(key)
        keys[identity] = key
        forms = history.setdefault(identity, {})
        data = write_canonical(rows[i])
        if data not in forms:
            if forms and p["conflicts"] == "error":
                raise OperatorFailure(f"/inputs/rows/{i}", "conflicting key")
            if not forms or p["conflicts"] == "keep_distinct":
                kept.append(rows[i])
            forms[data] = []
        forms[data].append(i)
    return {
        "rows": kept,
        "conflicts": [
            {"key": keys[k], "indices": sorted(i for indices in forms.values() for i in indices)}
            for k, forms in history.items()
            if len(forms) > 1
        ],
    }


def _join(inputs: JsonMap, p: JsonMap, output_limit: int) -> JsonMap:
    left, right = inputs["left"], inputs["right"]
    mode = p.get("mode", "inner")
    right_ids: dict[bytes, list[int]] = defaultdict(list)
    for i, key in enumerate(_keys(right, p["right_key"], "/inputs/right", ordered=False)):
        right_ids[write_canonical(key)].append(i)
    matched: set[int] = set()
    rows: Rows = []
    size = len(b'{"rows":[]}')

    def emit(lhs: Any, rhs: Any) -> None:
        nonlocal size
        pair = {"left": lhs, "right": rhs}
        size += len(write_canonical(pair)) + bool(rows)
        if size > output_limit:
            raise OperatorFailure("/result/rows", "output limit")
        rows.append(pair)

    for i, key in enumerate(_keys(left, p["left_key"], "/inputs/left", ordered=False)):
        found = right_ids.get(write_canonical(key), [])
        for j in found:
            emit(left[i], right[j])
            matched.add(j)
        if not found and mode != "inner":
            emit(left[i], None)
    if mode == "outer":
        for j, row in enumerate(right):
            if j not in matched:
                emit(None, row)
    return {"rows": rows}


def _validate(inputs: JsonMap, schema: JsonMap | None) -> JsonMap:
    if schema is None:
        raise OperatorFailure("/params/schema", "schema absent from lock")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise OperatorFailure("/params/schema", exc.message) from exc
    validator = Draft202012Validator(schema)
    rows = inputs["rows"] if "rows" in inputs else [inputs["value"]]
    valid, failures = [], []
    for i, row in enumerate(rows):
        errors = list(validator.iter_errors(row))
        if not errors:
            valid.append(row)
        for error in errors:
            failures.append(
                {
                    "index": i,
                    "path": "".join("/" + _escape(str(k)) for k in error.absolute_path),
                    "reason": error.message,
                }
            )
    return {"passed": not failures, "valid": valid, "failures": failures}


def _template(text: str, values: JsonMap) -> str:
    pattern = re.compile(r"\$\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
    pieces = []
    offset = 0
    for match in pattern.finditer(text):
        literal = text[offset : match.start()]
        if "${" in literal or "}" in literal:
            raise OperatorFailure("/params/template", "malformed placeholder")
        pieces.append(literal)
        name = match.group(1)
        value = _get(values, name, "/inputs/values")
        if value is None or isinstance(value, (dict, list)):
            raise OperatorFailure("/inputs/values/" + name, "expected a scalar")
        pieces.append(value if isinstance(value, str) else write_canonical(value).decode())
        offset = match.end()
    suffix = text[offset:]
    if "${" in suffix or "}" in suffix:
        raise OperatorFailure("/params/template", "malformed placeholder")
    return "".join(pieces) + suffix


def _apply(name: str, inputs: JsonMap, p: JsonMap, schema: JsonMap | None, limit: int) -> JsonMap:
    rows = inputs.get("rows", [])
    match name:
        case "validate":
            return _validate(inputs, schema)
        case "assert":
            return {"passed": _predicate(p["condition"], inputs["facts"], "/params/condition")}
        case "coverage_check":
            actual = set(_keys(rows, p["subject_key"]))
            if not all(isinstance(key, str) for key in actual):
                raise OperatorFailure("/inputs/rows", "expected string subjects")
            expected = set(p["subjects"])
            return {
                "covered": sorted(actual & expected),
                "missing": sorted(expected - actual),
                "extra": sorted(actual - expected),
            }
        case "agreement_check":
            dissent = []
            baseline = (
                [_get(rows[0], field, "/inputs/rows/0") for field in p["fields"]] if rows else []
            )
            for i, row in enumerate(rows[1:], 1):
                fields = []
                for field, first in zip(p["fields"], baseline, strict=True):
                    current = _get(row, field, f"/inputs/rows/{i}")
                    agree = (
                        abs(current - first) <= p.get("tolerance", 0)
                        if _type(first) == _type(current) == "number"
                        else write_canonical(first) == write_canonical(current)
                    )
                    if not agree:
                        fields.append(field)
                if fields:
                    dissent.append({"row": row, "fields": fields})
            return {"agree": not dissent, "dissenting": dissent}
        case "select":
            selected = []
            for i, row in enumerate(rows):
                for name_ in p["fields"]:
                    if name_ not in row:
                        raise OperatorFailure(
                            f"/inputs/rows/{i}/" + _escape(name_), "missing field"
                        )
                selected.append({key: row[key] for key in p["fields"]})
            return {"rows": selected}
        case "filter":
            return {"rows": [r for r in rows if _predicate(p["where"], r, "/params/where")]}
        case "sort" | "top_k":
            indices = list(range(len(rows)))
            for order in reversed(p["by"]):
                values = _keys(rows, order["field"])
                indices.sort(key=values.__getitem__, reverse=order.get("direction") == "desc")
            return {"rows": [rows[i] for i in indices[: p.get("k")]]}
        case "template":
            return {"text": _template(p["template"], inputs["values"])}
        case "concat":
            values = [v for group in inputs["collections"] for v in group]
            if len({_type(v) for v in values}) > 1:
                raise OperatorFailure("/inputs/collections", "incompatible item types")
            return {"rows": values}
        case "join":
            return _join(inputs, p, limit)
        case "coalesce":
            return {
                "value": next((v for v in inputs["values"] if v not in (None, "", [], {})), None)
            }
        case "normalize":
            result, unmapped = [], set()
            field, vocab = p["field"], p["vocabulary"]
            for i, row in enumerate(rows):
                val = row.get(field)
                if not isinstance(val, str):
                    raise OperatorFailure(
                        f"/inputs/rows/{i}/" + _escape(field), "expected a string"
                    )
                if val not in vocab:
                    unmapped.add(val)
                result.append({**row, field: vocab.get(val, val)})
            return {"rows": result, "unmapped": sorted(unmapped)}
        case "dedupe":
            return _dedupe(rows, p)
        case "group_by":
            groups: dict[Any, Rows] = defaultdict(list)
            for key, row in zip(_keys(rows, p["key"]), rows, strict=True):
                groups[key].append(row)
            return {"groups": [{"key": key, "rows": groups[key]} for key in sorted(groups)]}
        case "count_support":
            return _count(rows, p)
        case "vote":
            votes = _keys(rows, p["field"])
            if not all(isinstance(v, str) for v in votes):
                raise OperatorFailure("/inputs/rows", "expected string ballots")
            counts = Counter(votes)
            top = max(counts.values(), default=0)
            leaders = sorted(k for k, n in counts.items() if n == top)
            winner = None
            if len(votes) >= p["quorum"] and (p["mode"] == "plurality" or 2 * top > len(votes)):
                if len(leaders) == 1 or p["tie"] == "first_key":
                    winner = leaders[0]
            return {
                "winner": winner,
                "counts": [{"key": k, "count": counts[k]} for k in sorted(counts)],
                "ties": leaders if len(leaders) > 1 else [],
                "dissent": [r for r, v in zip(rows, votes, strict=True) if v != winner],
            }
        case "select_best":
            scores = _keys(rows, p["score"])
            if any(_type(v) != "number" for v in scores):
                raise OperatorFailure("/inputs/rows", "expected a numeric score")
            best = (min if p.get("direction") == "min" else max)(scores, default=None)
            ties = [row for row, score in zip(rows, scores, strict=True) if score == best]
            return {"best": ties[0] if ties else None, "ties": ties}
        case "packetize":
            keys = _keys(rows, p["key"])
            if len(set(keys)) != len(keys):
                raise OperatorFailure("/inputs/rows", "duplicate item key")
            order = sorted(range(len(rows)), key=keys.__getitem__)
            size = p["size"]
            return {
                "packets": [
                    {"key": keys[order[i]], "rows": [rows[j] for j in order[i : i + size]]}
                    for i in range(0, len(rows), size)
                ]
            }
        case "diff":
            return {"changes": _diff(inputs["before"], inputs["after"])}
        case _:
            raise OperatorFailure("/operator", "unavailable implementation")


def evaluate(
    name: str,
    inputs: JsonMap,
    params: JsonMap,
    *,
    schema: JsonMap | None = None,
    output_limit: int = 1_048_576,
) -> JsonMap:
    if name not in CONTRACTS:
        raise OperatorFailure("/operator", "unknown implementation")
    input_schema, param_schema, result_schema = CONTRACTS[name]
    check_schema(input_schema, inputs, "/inputs")
    check_schema(param_schema, params, "/params")
    result = _apply(name, inputs, params, schema, output_limit)
    check_schema(result_schema, result, "/result")
    if len(write_canonical(result)) > output_limit:
        raise OperatorFailure("/result", "output limit")
    return result
