"""The search index of one immutable catalog item: one row for each searchable thing in it.

Specification 21 with the owner's design of 2026-12-09. Every item gives a root row; each kind
adds the rows of its structure: a skill its files and examples, an MCP server its tools (each
served tool, marked enabled or not by the pin's allowlist), a provider its features and the
capabilities of its row in the provider table, a harness profile its features, a published
workflow its stages and examples. Rows carry facets (`uses`, `provider`, `collection`, `server`)
that the database filters on. Pure: the same item and table give the same rows.
"""

import json
import re
import unicodedata
from collections.abc import Iterator, Mapping
from hashlib import sha256

from mission_control.domain.agents.provider_features import PROVIDER_FEATURES
from mission_control.domain.engine.compiler.compile_types import CatalogItem
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document
from mission_control.domain.search.provider_table import ProviderTable

SEARCH_VERSION = 3
FAMILIES = ("component", "tool", "capability", "workflow", "example")
_REF = re.compile(r"^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]*@[0-9a-z][0-9a-z.]*$")
_FRONT = re.compile(r"\A---\r?\n(.*?)^---\r?\n", re.DOTALL | re.MULTILINE)
_BODY_LIMIT = 400_000
_TEXT_LIMIT = 20_000


def normalize(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def discoverable(row: CatalogItem | None) -> bool:
    return (
        row is not None and row.granted and row.state == "active" and row.admitted and row.runnable
    )


def stamp(tenant: str, caller: str, principal: str, release: str, provider: str, head: str) -> str:
    """The catalog generation includes the current visible item and definitions hashes."""
    data = json.dumps(
        ["catalog-search-v3", tenant, caller, principal, release, provider, head],
        separators=(",", ":"),
    )
    return sha256(data.encode()).hexdigest()


def _text(body: object, key: str) -> str:
    value = body.get(key) if isinstance(body, Mapping) else None
    return value if isinstance(value, str) else ""


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)


def _keyed(value: object, path: str = "") -> Iterator[str]:
    """A body as `key: value` lines, nested keys joined by dots (2026-12-10: a model's describe
    read "claude-opus / native / anthropic" with no keys)."""
    if isinstance(value, Mapping):
        for key, inner in value.items():
            yield from _keyed(inner, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        if value and all(isinstance(v, (str, int, float, bool)) for v in value):
            yield f"{path}: {', '.join(str(v) for v in value)}"
        else:
            for inner in value:
                yield from _keyed(inner, path)
    elif isinstance(value, (str, int, float, bool)):
        text = str(value).lower() if isinstance(value, bool) else str(value)
        yield f"{path}: {text}" if path else text


def _uses(item: CatalogItem) -> list[str]:
    found = {s for s in _strings(item.body) if _REF.match(s) and s != item.ref}
    return sorted(found)[:200]


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line
    return ""


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split()) if limit <= 2000 else text
    return text[:limit]


def _body_bytes(text: str) -> str:
    data = text.encode("utf-8")[:_BODY_LIMIT]
    return data.decode("utf-8", errors="ignore")


class _Docs:
    def __init__(self, item: CatalogItem) -> None:
        self.item = item
        self.rows: dict[str, dict[str, object]] = {}

    def add(
        self,
        doc_ref: str,
        family: str,
        kind: str,
        title: str,
        summary: str = "",
        body: str = "",
        keywords: str = "",
        facets: Mapping[str, object] | None = None,
        parent: str | None = None,
    ) -> None:
        if doc_ref in self.rows or len(doc_ref) > 600:
            return
        title = _clip(title, 300) or doc_ref[:300]
        row: dict[str, object] = {
            "doc_ref": doc_ref,
            "parent_ref": None if doc_ref == self.item.ref else (parent or self.item.ref),
            "family": family,
            "kind": kind,
            "title": title,
            "summary": _clip(summary, 2000),
            "body": _body_bytes(body),
            "keywords": _clip(keywords, 4000),
            "facets": {
                **{k: v for k, v in (facets or {}).items() if v is not None},
                "title_key": normalize(title),
            },
        }
        self.rows[doc_ref] = row


def _skill(docs: _Docs, name: str, facets: dict[str, object]) -> None:
    body = docs.item.body
    files = body.get("files") if isinstance(body.get("files"), Mapping) else {}
    assert isinstance(files, Mapping)
    skill = files.get("SKILL.md") if isinstance(files.get("SKILL.md"), str) else ""
    assert isinstance(skill, str)
    title, summary, text = name, "", skill
    match = _FRONT.match(skill)
    if match:
        text = skill[match.end() :]
        try:
            front = read_document(match[1].encode())
        except (ValueError, RecursionError):
            front = None
        if isinstance(front, ParsedDocument):
            title = _text(front.value, "name") or name
            summary = _text(front.value, "description")
    source = body.get("source")
    for key in ("collection", "repository", "commit", "license"):
        if value := _text(source, key):
            facets[key] = value
    paths = sorted(p for p in files if p != "SKILL.md")
    docs.add(docs.item.ref, "component", "skill", title, summary, text, " ".join(paths), facets)
    for path in paths:
        content = files[path] if isinstance(files[path], str) else ""
        assert isinstance(content, str)
        example = path.startswith("examples/") or "/examples/" in path
        docs.add(
            f"{docs.item.ref}#{'example' if example else 'file'}/{path}",
            "example" if example else "component",
            "example" if example else "file",
            path,
            _first_line(content),
            content,
            path.replace("/", " "),
            {k: v for k, v in facets.items() if k == "collection"},
        )


def _server(docs: _Docs, name: str, facets: dict[str, object]) -> None:
    body = docs.item.body
    definitions = docs.item.tool_definitions or {}
    served = definitions.get("tools") if isinstance(definitions.get("tools"), list) else []
    assert isinstance(served, list)
    listed = body.get("tools")
    allowed = [t for t in listed if isinstance(t, str)] if isinstance(listed, list) else None
    tools = [t for t in served if isinstance(t, Mapping) and _text(t, "name")]
    facets["transport"] = _text(body, "transport") or None
    summary = _text(body, "description") or (
        f"MCP server over {_text(body, 'transport') or 'an unknown transport'} "
        f"serving {len(tools)} tools"
    )
    lines = [f"{_text(t, 'name')}: {_first_line(_text(t, 'description'))}" for t in tools]
    docs.add(
        docs.item.ref,
        "component",
        "mcp_server",
        _text(body, "title") or name,
        summary,
        "\n".join(lines),
        " ".join(_text(t, "name") for t in tools),
        facets,
    )
    for tool in tools:
        tool_name = _text(tool, "name")
        schema = tool.get("inputSchema") or tool.get("input_schema") or {}
        params = schema.get("properties") if isinstance(schema, Mapping) else None
        param_lines = [
            f"{key}: {_text(value, 'description')}"
            for key, value in (params.items() if isinstance(params, Mapping) else ())
        ]
        description = _text(tool, "description")
        docs.add(
            f"{docs.item.ref}#tool/{tool_name}",
            "tool",
            "tool",
            tool_name,
            _first_line(description)[:2000],
            "\n".join([description, *param_lines]),
            " ".join(params) if isinstance(params, Mapping) else "",
            {
                "server": docs.item.ref,
                "enabled": allowed is None or tool_name in allowed,
                "provider": facets.get("provider"),
            },
        )


def _features(
    docs: _Docs,
    package: str,
    keys: list[str],
    provider: str,
    instances: Mapping[str, list[object]] | None = None,
) -> None:
    """A feature's row: the package's description, and the item's own settings when it has any."""
    specs = PROVIDER_FEATURES.get(package, {})
    for key in keys:
        spec = specs.get(key)
        tools = " ".join(spec.tools) if spec else ""
        own = (instances or {}).get(key)
        if own:
            detail = json.dumps(own if len(own) > 1 else own[0], ensure_ascii=False, sort_keys=True)
        else:
            detail = json.dumps(spec.params_schema, sort_keys=True) if spec else ""
        docs.add(
            f"{docs.item.ref}#feature/{key}",
            "component",
            "feature",
            key,
            spec.description if spec else key.replace("_", " "),
            detail,
            f"{key.replace('_', ' ')} {tools}",
            {"provider": provider},
        )


def _provider(
    docs: _Docs, name: str, facets: dict[str, object], table: ProviderTable | None
) -> None:
    key = docs.item.ref.rsplit("@", 1)[0]
    facets["provider"] = docs.item.ref
    row = table.row(key) if table is not None else None
    summary = _text(docs.item.body, "description") or (
        f"Agent provider {name}" + (f", {row.session_class} sessions" if row else "")
    )
    docs.add(docs.item.ref, "component", "provider", name, summary, "", name, facets)
    _features(docs, name, sorted(PROVIDER_FEATURES.get(name, {})), docs.item.ref)
    if row is None or table is None:
        return
    for capability in table.capabilities():
        cell = row.cells.get(capability.key)
        if cell is None:
            continue
        words = [capability.group, capability.klass, cell.level, cell.stability, cell.proof_state]
        docs.add(
            f"{docs.item.ref}#capability/{capability.key}",
            "capability",
            "capability",
            capability.key,
            cell.detail or f"{capability.key.replace('_', ' ')}: {cell.level}",
            json.dumps(
                {
                    "level": cell.level,
                    "limit": cell.limit,
                    "route": cell.route,
                    "suite": cell.suite,
                    "at": cell.at,
                },
                sort_keys=True,
            ),
            " ".join([capability.key.replace("_", " "), *words]),
            {
                "provider": docs.item.ref,
                "group": capability.group,
                "level": cell.level,
                "stability": cell.stability,
                "proof_state": cell.proof_state,
            },
        )


def _workflow(docs: _Docs, name: str, facets: dict[str, object]) -> None:
    body = docs.item.body

    def ports(side: str) -> list[Mapping[str, object]]:
        rows = body.get(side)
        return [r for r in rows if isinstance(r, Mapping)] if isinstance(rows, list) else []

    inputs, exports = ports("inputs"), ports("exports")

    def rows(key: str) -> list[Mapping[str, object]]:
        value = body.get(key)
        return [r for r in value if isinstance(r, Mapping)] if isinstance(value, list) else []

    stages, examples = rows("stages"), rows("examples")
    listed = body.get("patterns")
    patterns = [p for p in listed if isinstance(p, str)] if isinstance(listed, list) else []
    facets["stage_kinds"] = sorted({_text(s, "kind") for s in stages if _text(s, "kind")})
    facets["patterns"] = patterns
    facets["content_types"] = sorted(
        {_text(p, "schema") or _text(p, "media_type") for p in exports} - {""}
    )
    lines = [f"input {_text(p, 'name')}: {_text(p, 'schema') or _text(p, 'form')}" for p in inputs]
    lines += [f"export {_text(p, 'name')} from {_text(p, 'from')}" for p in exports]
    lines += [
        f"stage {_text(s, 'address') or _text(s, 'key')} ({_text(s, 'kind')}): "
        f"{_text(s, 'summary')}"
        for s in stages
    ]
    if patterns:
        lines.append("patterns: " + ", ".join(patterns))
    # The body is the outline, then the sealed manifest itself when the publisher gave it: a
    # describe of the workflow is a worked example to copy from.
    if manifest := _text(body, "manifest"):
        lines += ["", "manifest:", manifest]
    summary = _text(body, "description") or (
        f"Published workflow: {len(inputs)} inputs, {len(exports)} exports, {len(stages)} stages"
    )
    docs.add(
        docs.item.ref,
        "workflow",
        "workflow",
        _text(body, "title") or name,
        summary,
        "\n".join(lines),
        " ".join([*(_text(p, "name") for p in (*inputs, *exports)), *patterns]),
        facets,
    )
    for stage in stages:
        address = _text(stage, "address") or _text(stage, "key")
        if not address:
            continue
        own = stage.get("patterns")
        words = [p for p in own if isinstance(p, str)] if isinstance(own, list) else []
        detail = {
            k: stage[k] for k in ("activation", "inputs", "contracts", "fields") if stage.get(k)
        }
        docs.add(
            f"{docs.item.ref}#stage/{address}",
            "workflow",
            "stage",
            address,
            _text(stage, "summary") or f"{_text(stage, 'kind')} stage",
            json.dumps(detail, ensure_ascii=False, sort_keys=True, indent=1)
            if detail
            else "\n".join(_strings(stage)),
            " ".join([*words, *_strings(stage.get("outputs"))]),
            {"stage_kind": _text(stage, "kind"), "patterns": words, "workflow": docs.item.ref},
        )
    for example in examples:
        key = _text(example, "name")
        if not key:
            continue
        docs.add(
            f"{docs.item.ref}#example/{key}",
            "example",
            "example",
            _text(example, "title") or key,
            _text(example, "description"),
            json.dumps(example, ensure_ascii=False, sort_keys=True, indent=1),
            key.replace("-", " "),
            {"workflow": docs.item.ref, "launchable": isinstance(example.get("inputs"), Mapping)},
        )


def _generic(docs: _Docs, kind: str, name: str, facets: dict[str, object]) -> None:
    body = docs.item.body
    document = body.get("document")
    title = _text(document, "title") or _text(body, "title") or name
    summary = _text(document, "description") or _text(body, "description") or _text(body, "purpose")
    text = "\n".join(
        line for line in _keyed(body) if not _REF.match(line.partition(": ")[2] or line)
    )[:_TEXT_LIMIT]
    docs.add(docs.item.ref, "component", kind, title, summary, text, name.replace("-", " "), facets)
    if kind == "harness_profile":
        features = body.get("features")
        instances: dict[str, list[object]] = {}
        for feature in features if isinstance(features, list) else []:
            if isinstance(feature, Mapping) and (key := _text(feature, "key")):
                instances.setdefault(key, []).append(feature)
        provider = str(facets.get("provider") or "")
        package = provider.removeprefix("provider:").partition("@")[0]
        _features(docs, package, sorted(instances), provider, instances)


def search_docs(item: CatalogItem, table: ProviderTable | None = None) -> list[dict[str, object]]:
    """The index rows of one item, the root first, then in ref order."""
    kind, _, rest = item.ref.partition(":")
    name = rest.rsplit("@", 1)[0]
    docs = _Docs(item)
    settings = item.body.get("settings")
    facets: dict[str, object] = {"uses": _uses(item)}
    if provider := _text(settings, "provider"):
        facets["provider"] = provider
    match kind:
        case "skill":
            _skill(docs, name, facets)
        case "mcp_server":
            _server(docs, name, facets)
        case "provider":
            _provider(docs, name, facets, table)
        case "workflow":
            _workflow(docs, name, facets)
        case _:
            _generic(docs, kind, name, facets)
    root = docs.rows.pop(item.ref)
    return [root, *(docs.rows[ref] for ref in sorted(docs.rows))]
