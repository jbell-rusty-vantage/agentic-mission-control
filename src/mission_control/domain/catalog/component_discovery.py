"""Visible immutable catalog components and their deterministic lexical ordering."""

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256

from mission_control.domain.agents.provider_features import PROVIDER_FEATURES
from mission_control.domain.engine.compiler.compile_types import CatalogItem
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document


@dataclass(frozen=True)
class Component:
    ref: str
    kind: str
    item: str
    hash: str
    title: str
    purpose: str
    provider: str
    definitions_hash: str | None


def normalize(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def _text(body: Mapping[str, object], key: str) -> str:
    value = body.get(key)
    return value if isinstance(value, str) else ""


def discoverable(row: CatalogItem | None) -> bool:
    return (
        row is not None and row.granted and row.state == "active" and row.admitted and row.runnable
    )


def components(rows: Iterable[CatalogItem]) -> tuple[Component, ...]:
    result = []
    for row in rows:
        if not discoverable(row):
            continue
        kind, _, item = row.ref.partition(":")
        title = _text(row.body, "title") or item.rsplit("@", 1)[0]
        purpose = _text(row.body, "description") or _text(row.body, "purpose")
        if kind == "schema" and isinstance(schema := row.body.get("document"), dict):
            title = _text(schema, "title") or title
            purpose = _text(schema, "description") or purpose
        if kind == "skill" and isinstance(files := row.body.get("files"), dict):
            skill = _text(files, "SKILL.md")
            metadata = re.match(r"\A---\r?\n(.*?)^---\r?\n", skill, re.DOTALL | re.MULTILINE)
            if metadata and isinstance(
                front := read_document(metadata[1].encode()), ParsedDocument
            ):
                purpose = _text(front.value, "description")
        settings = row.body.get("settings")
        provider = _text(settings, "provider") if isinstance(settings, dict) else ""
        definitions = row.tool_definitions or {}
        pin = _text(definitions, "hash") or None

        candidates: list[tuple[str, str, str, str]] = [(row.ref, kind, title, purpose)]

        allowed = row.body.get("tools")
        tools = definitions.get("tools")
        if isinstance(tools, list):
            for tool in tools:
                if isinstance(tool, dict) and (name := _text(tool, "name")):
                    if isinstance(allowed, list) and name not in allowed:
                        continue
                    candidates.append(
                        (f"{row.ref}#tool/{name}", "tool", name, _text(tool, "description"))
                    )
        features = row.body.get("features")
        if kind == "harness_profile" and isinstance(features, list):
            for feature in features:
                if isinstance(feature, dict) and (key := _text(feature, "key")):
                    package = provider.removeprefix("provider:").partition("@")[0]
                    spec = PROVIDER_FEATURES.get(package, {}).get(key)
                    purpose = spec.description if spec else key.replace("_", " ")
                    candidates.append((f"{row.ref}#feature/{key}", "feature", key, purpose))
        for ref, category, name, description in dict.fromkeys(candidates):
            result.append(
                Component(
                    ref,
                    category,
                    row.ref,
                    row.hash,
                    name[:160],
                    " ".join(description.split())[:160],
                    provider,
                    pin,
                )
            )

    return tuple(sorted(result, key=lambda entry: entry.ref))


def stamp(tenant: str, caller: str, principal: str, release: str, provider: str, head: str) -> str:
    """The catalog generation includes the current visible item and definitions hashes."""
    data = json.dumps(
        ["catalog-navigation-v2", tenant, caller, principal, release, provider, head],
        separators=(",", ":"),
    )
    return sha256(data.encode()).hexdigest()


def ranked(
    entries: tuple[Component, ...], query: str, kind: str | None, provider: str | None = None
) -> list[tuple[Component, str]]:
    terms = set(normalize(query).split())
    scores = []
    for entry in entries:
        if kind is not None and kind != entry.kind:
            continue
        if provider is not None and normalize(provider) != normalize(entry.provider):
            continue
        overlap = terms.intersection(normalize(" ".join((entry.title, entry.purpose))).split())
        if query.casefold() == entry.ref.casefold():
            score, basis = 4, "exact ref"
        elif terms and normalize(query) == normalize(entry.title):
            score, basis = 3, "exact title"
        elif terms and normalize(query) == normalize(entry.provider):
            score, basis = 2, "provider"
        elif overlap or not query.strip():
            score, basis = 1, " ".join(sorted(overlap)) or "browse"
        else:
            continue
        scores.append((-score, -len(overlap), entry.ref, entry, basis))
    return [(entry, basis) for _, _, _, entry, basis in sorted(scores, key=lambda x: x[:3])]


def projection(item: CatalogItem) -> list[dict[str, object]]:
    """Project an immutable document once, retaining the offline ranker's Unicode and YAML rules."""
    entries: list[dict[str, object]] = []
    for component in components([item]):
        detail: object = item.body
        if component.kind == "tool":
            tools = (item.tool_definitions or {}).get("tools")
            if isinstance(tools, list):
                detail = next(
                    tool for tool in tools if tool["name"] == component.ref.split("#tool/", 1)[1]
                )
        elif component.kind == "feature":
            features = item.body.get("features")
            if isinstance(features, list):
                instances = [
                    feature
                    for feature in features
                    if isinstance(feature, dict)
                    and feature.get("key") == component.ref.split("#feature/", 1)[1]
                ]
                detail = instances[0] if len(instances) == 1 else instances
        entries.append(
            {
                "component": asdict(component),
                "fold_ref": component.ref.casefold(),
                "title": normalize(component.title),
                "provider": normalize(component.provider),
                "terms": sorted(set(normalize(component.title + " " + component.purpose).split())),
                "body": json.dumps(
                    detail, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ),
            }
        )
    return entries
