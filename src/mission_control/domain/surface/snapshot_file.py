"""Read and write the JSON representation of registry snapshots.

The API, missionctl and development tools pass registry facts to these functions.
They use edge types for the facts and canonical JSON to compute the registry hash.

Spec: 01, 5.6 and A2.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from mission_control.domain.surface.edge_types import (
    CodeFacts,
    EntryFacts,
    FailureKind,
    Hash,
    JsonValue,
    OperationMode,
    PrincipalKind,
    RegistrySnapshot,
    Surface,
    ToolGroup,
)
from mission_control.domain.surface.registry_json import hash_json


def entry_facts_json(facts: EntryFacts) -> dict[str, JsonValue]:
    """Encode an operation's published facts as a JSON object.

    Args:
        facts: The operation's published facts.

    Returns:
        The operation's snapshot representation.

    Spec: 01, 5.6.
    """
    return {
        "name": facts.name,
        "mode": facts.mode,
        "principals": list(facts.principals),
        "personOnly": facts.person_only,
        "features": list(facts.features),
        "owner": facts.owner,
        "request_schema": dict(facts.request_schema),
        "reply_schema": dict(facts.reply_schema),
        "summary": facts.summary,
        "group": facts.group,
        "surfaces": list(facts.surfaces),
        "document_field": facts.document_field,
        "local": facts.local,
        "contract_hash": facts.contract_hash,
    }


def code_facts_json(facts: CodeFacts) -> dict[str, JsonValue]:
    """Encode a refusal code's published facts as a JSON object.

    Args:
        facts: The refusal code's published facts.

    Returns:
        The refusal code's snapshot representation.

    Spec: 01, 5.6.
    """
    return {
        "code": facts.code,
        "owner": facts.owner,
        "kind": facts.kind,
        "retry_safe": facts.retry_safe,
        "status": facts.status,
        "exit": facts.exit,
        "meaning": facts.meaning,
        "remedy": facts.remedy,
    }


def _hashed_json(
    entries: Mapping[str, EntryFacts], codes: Mapping[str, CodeFacts]
) -> dict[str, JsonValue]:
    """What the registry hash is taken over: `entries` and `codes`, each as 5.6 publishes it."""
    return {
        "entries": {name: entry_facts_json(facts) for name, facts in entries.items()},
        "codes": {code: code_facts_json(facts) for code, facts in codes.items()},
    }


def registry_hash(entries: Mapping[str, EntryFacts], codes: Mapping[str, CodeFacts]) -> Hash:
    """Hash the published entries and refusal codes.

    Args:
        entries: The operation facts keyed by operation name.
        codes: The refusal facts keyed by refusal code.

    Returns:
        The hash of both mappings in their published form.

    Spec: A2.
    """
    return hash_json(_hashed_json(entries, codes))


def snapshot_json(snapshot: RegistrySnapshot) -> dict[str, JsonValue]:
    """Encode a registry snapshot as a JSON object.

    Args:
        snapshot: The registry snapshot to publish.

    Returns:
        The release, entry and refusal facts, and the registry hash as a JSON object.

    Spec: 01, 5.6.
    """
    return {
        "release": snapshot.release,
        **_hashed_json(snapshot.entries, snapshot.codes),
        "registry_hash": snapshot.registry_hash,
    }


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("a list of strings was expected")
    return tuple(value)


def _schema(value: object) -> Mapping[str, JsonValue]:
    if not isinstance(value, dict):
        raise ValueError("a schema object was expected")
    return cast(Mapping[str, JsonValue], value)


# Any at the JSON boundary keeps decoder access to the field types in the file.
def _decode_entry(item: Mapping[str, Any]) -> EntryFacts:
    return EntryFacts(
        name=item["name"],
        mode=cast(OperationMode, item["mode"]),
        principals=cast(tuple[PrincipalKind, ...], _strings(item["principals"])),
        person_only=bool(item["personOnly"]),
        features=_strings(item["features"]),
        owner=item["owner"],
        request_schema=_schema(item["request_schema"]),
        reply_schema=_schema(item["reply_schema"]),
        summary=item["summary"],
        group=cast(ToolGroup | None, item["group"]),
        surfaces=cast(tuple[Surface, ...], _strings(item["surfaces"])),
        document_field=item["document_field"],
        local=bool(item["local"]),
        contract_hash=Hash(item["contract_hash"]),
    )


def _decode_code(item: Mapping[str, Any]) -> CodeFacts:
    return CodeFacts(
        code=item["code"],
        owner=item["owner"],
        kind=cast(FailureKind, item["kind"]),
        retry_safe=bool(item["retry_safe"]),
        status=int(item["status"]),
        exit=int(item["exit"]),
        meaning=item["meaning"],
        remedy=item["remedy"],
    )


def snapshot_from_json(document: object) -> RegistrySnapshot:
    """Read a published snapshot and verify its registry hash.

    Args:
        document: The decoded contents of registry.json.

    Returns:
        The registry snapshot.

    Raises:
        ValueError: The document has the wrong form or its hash does not match its facts.

    Spec: 01, 5.6.
    """
    if not isinstance(document, dict):
        raise ValueError("registry.json is not an object")
    try:
        entries = {name: _decode_entry(item) for name, item in document["entries"].items()}
        codes = {code: _decode_code(item) for code, item in document["codes"].items()}
        release, stated_hash = str(document["release"]), Hash(document["registry_hash"])
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"registry.json does not have the form of 5.6: {error!r}") from error
    if registry_hash(entries, codes) != stated_hash:
        raise ValueError("registry.json: registry_hash is not the hash of its entries and codes")
    return RegistrySnapshot(
        release=release, entries=entries, codes=codes, registry_hash=stated_hash
    )
