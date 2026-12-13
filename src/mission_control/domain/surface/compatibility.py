"""Compare an earlier release's operations with the current snapshot.

The dispatcher reads changes to acts. The surface check uses the same rules to protect reads.

Spec: SD-172.
"""

from collections.abc import Mapping

from mission_control.domain.surface.edge_types import EntryFacts, JsonValue, RegistrySnapshot
from mission_control.domain.surface.operation_registry import version_triple
from mission_control.domain.surface.registry_json import canonical_json
from mission_control.release import CONTRACT_BELOW

# The first probe lacked the pending-stop fence. The first retry failed to
# supersede its own hold. Presence of a SQL function alone is insufficient.
RECOVERY_MINIMUM = {
    "control_probe_effect": (2, 1, 6),
    "control_retry_agent": (2, 1, 8),
}


def recovery_controls(contract: str | None) -> tuple[str, ...]:
    """Return schema-supported controls. Person, sponsor and target checks still apply."""
    version = version_triple(contract) if contract else None
    if version is None or version >= CONTRACT_BELOW:
        return ()
    return tuple(name for name, floor in RECOVERY_MINIMUM.items() if floor <= version)


def _properties(schema: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
    properties = schema.get("properties")
    return properties if isinstance(properties, dict) else {}


def _required(schema: Mapping[str, JsonValue]) -> frozenset[str]:
    required = schema.get("required")
    if not isinstance(required, list):
        return frozenset()
    return frozenset(item for item in required if isinstance(item, str))


def _field_changes(
    side: str, old: Mapping[str, JsonValue], new: Mapping[str, JsonValue]
) -> list[str]:
    old_fields, new_fields = _properties(old), _properties(new)
    old_required, new_required = _required(old), _required(new)
    changes: list[str] = []
    for field in sorted(set(old_fields) | set(new_fields)):
        if field not in old_fields:
            changes.append(f"{side}.{field}: added")
        elif field not in new_fields:
            changes.append(f"{side}.{field}: removed")
        elif canonical_json(old_fields[field]) != canonical_json(new_fields[field]):
            changes.append(f"{side}.{field}: changed")
        elif (field in old_required) != (field in new_required):
            requirement = "now required" if field in new_required else "now optional"
            changes.append(f"{side}.{field}: {requirement}")
    return changes


def changed_since(old: EntryFacts, new: EntryFacts) -> tuple[str, ...]:
    """List changes a client needs to know about for an operation.

    Args:
        old: The operation facts from the earlier release.
        new: The operation facts from the current release.

    Returns:
        A short description of each change.

    Spec: A2.
    """
    changes: list[str] = []
    if old.mode != new.mode:
        changes.append("mode")
    if old.principals != new.principals:
        changes.append("principals")
    if old.person_only != new.person_only:
        changes.append("personOnly")
    changes.extend(_field_changes("request", old.request_schema, new.request_schema))
    changes.extend(_field_changes("reply", old.reply_schema, new.reply_schema))
    if old.document_field != new.document_field:
        changes.append("document_field")
    if not changes and old.contract_hash != new.contract_hash:
        changes.append("contract")
    return tuple(changes)


def reads_compatible(old: RegistrySnapshot, new: RegistrySnapshot) -> tuple[str, ...]:
    """Find the changes that break reads from an earlier release.

    Args:
        old: The snapshot from the earlier release.
        new: The snapshot being checked.

    Returns:
        One description per breaking change.

    Spec: A2 and R-01-43.
    """
    breaks: list[str] = []
    for name in sorted(old.entries):
        before = old.entries[name]
        if before.mode != "read":
            continue
        after = new.entries.get(name)
        if after is None:
            breaks.append(f"{name}: removed")
            continue
        old_fields, new_fields = (
            _properties(before.request_schema),
            _properties(after.request_schema),
        )
        old_required, new_required = (
            _required(before.request_schema),
            _required(after.request_schema),
        )
        for field in sorted(set(old_fields) | set(new_fields)):
            if field not in new_fields:
                breaks.append(f"{name}: request.{field} removed")
            elif field not in old_fields:
                if field in new_required:
                    breaks.append(f"{name}: request.{field} added as required")
            elif field in new_required and field not in old_required:
                breaks.append(f"{name}: request.{field} now required")
        for field in sorted(_properties(before.reply_schema)):
            if field not in _properties(after.reply_schema):
                breaks.append(f"{name}: reply.{field} removed")
    return tuple(breaks)
