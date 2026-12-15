"""The record's 32 kinds, their entry keys and phase-specific payloads (07 section 7.3, A5)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from mission_control.domain.engine.canonical_json import Hash, hash_canonical, write_canonical
from mission_control.domain.record.entry_fact_types import fact_matches
from mission_control.domain.record.entry_types import (
    ActorKind,
    BodyForm,
    CloseBody,
    EntryKey,
    FactType,
    Family,
    Phase,
)
from mission_control.domain.record.entry_types import (
    Content as Content,
)
from mission_control.domain.record.entry_types import (
    EntryShapeError as EntryShapeError,
)
from mission_control.domain.record.entry_types import (
    FactSpec as FactSpec,
)
from mission_control.domain.record.entry_types import (
    KindSpec as KindSpec,
)
from mission_control.domain.record.entry_types import (
    StoredBody as StoredBody,
)
from mission_control.domain.surface.edge_types import JsonValue

FACT_STRING_LIMIT = 1_000
FACTS_LIMIT = 16_384
KEY_LIMIT = 1_000


def _facts(phase: Phase, **types: FactType) -> tuple[FactSpec, ...]:
    return tuple(
        FactSpec(name.removesuffix("_"), typ, phase, True, True) for name, typ in types.items()
    )


def _kind(
    kind: str,
    family: Family,
    actor: ActorKind,
    parts: tuple[str, ...],
    facts: tuple[FactSpec, ...],
    *,
    body_open: BodyForm = "none",
    body_close: CloseBody = "none",
    key_family: str | None = None,
    other_parts: tuple[str, ...] = (),
    owner: str = "07",
) -> KindSpec:
    forms = (parts, other_parts) if other_parts else (parts,)
    return KindSpec(
        kind, family, 1, key_family or kind, True, owner, forms, facts, body_open, body_close, actor
    )


relay = _kind(
    "relay",
    "context",
    "engine",
    ("attempt", "session"),
    (
        *_facts("open", to_session="integer"),
        FactSpec("reason", "string", "open", False, True, True),
        FactSpec("occupancy", "integer", "open", False, True, True),
    ),
    body_open="optional_stored",
    owner="11",
)

_BUILT = (
    _kind(
        "artifact",
        "artifacts",
        "engine",
        ("path_hash",),
        _facts("open", path="string", size="integer", hash="hash", status="string"),
        body_open="stored",
        owner="13",
    ),
    _kind(
        "addition",
        "people",
        "engine",
        ("request_position",),
        _facts(
            "open",
            received="integer",
            sender="string",
            digest="hash",
            files="object",
            boundary="string",
        ),
        owner="11",
    ),
    _kind(
        "input_opened",
        "context",
        "agent",
        ("call_id",),
        (
            *_facts(
                "open",
                binding="string",
                placement="string",
                path="string",
                hash="hash",
                revision_id="string_or_null",
                plan_hash="hash",
                call_id="string",
                workspace_generation="string",
            ),
            FactSpec("page", "object", "open", False, True, optional=True),
        ),
        owner="13",
    ),
    _kind(
        "skill_loaded",
        "context",
        "agent",
        ("call_id",),
        _facts("open", skill="string", call_id="string"),
        owner="08",
    ),
    _kind(
        "reasoning",
        "talk",
        "agent",
        ("message_id",),
        _facts("open", message_id="string") + _facts("close", chars="integer"),
        body_close="content",
        owner="08",
    ),
    _kind(
        "session_started",
        "lifecycle",
        "engine",
        ("attempt", "session"),
        (
            *_facts(
                "open",
                provider="string",
                pin="string",
                model="string",
                configuration_hash="hash",
                instruction_hash="hash",
                tools_hash="hash",
                composition_hash="hash",
            ),
            FactSpec("sandbox", "object", "open", False, True, optional=True),  # 10, R-10-65
        ),
        body_open="content",
    ),
    _kind(
        "workspace_snapshot",
        "context",
        "engine",
        ("attempt", "session"),
        _facts("open", size="integer"),
        body_open="stored",
    ),
    _kind(
        "plan_delivered",
        "context",
        "engine",
        ("attempt", "session", "delivery_hash"),
        _facts("open", items="integer"),
        body_open="stored",
    ),
    _kind(
        "model_call",
        "model",
        "agent",
        ("session", "namespace", "step", "ordinal"),
        _facts(
            "open",
            namespace="string",
            step="integer",
            ordinal="integer",
            model="string",
            tools_hash="hash",
            history_count="integer",
            history_last="string_or_null",
        )
        + _facts(
            "close",
            input_tokens="integer",
            output_tokens="integer",
            cache_read_tokens="integer",
            cache_write_tokens="integer",
            reasoning_tokens="integer",
            tokens_by_source="object",
            finish_reason="string_or_null",
            duration_ms="integer",
        )
        + (
            FactSpec("usage_observed", "boolean", "close", False, True, optional=True),
            FactSpec("response_model", "string", "close", False, True, optional=True),
            FactSpec("response_id", "string", "close", False, True, optional=True),
        ),
        body_close="optional_stored",
    ),
    _kind(
        "message",
        "talk",
        "agent",
        ("message_id",),
        _facts("open", message_id="string", role="string") + _facts("close", chars="integer"),
        body_close="content_or_stored",
    ),
    _kind(
        "tool_call",
        "tools",
        "agent",
        ("call_id",),
        _facts("open", call_id="string", tool="string")
        + _facts("close", status="string")
        + (
            FactSpec("duration_ms", "integer", "close", False, True),
            FactSpec("external_usage", "object", "close", False, True, optional=True),
        ),
        body_close="content",
    ),
    _kind(
        "memory_opened",
        "context",
        "engine",
        ("session", "version"),
        _facts("open", source_session="integer", version="integer", hash="hash"),
        body_open="stored",
        owner="13",
    ),
    _kind(
        "subagent_call",
        "delegation",
        "agent",
        ("call_id",),
        _facts("open", call_id="string", tool="string")
        + _facts("close", status="string")
        + (FactSpec("duration_ms", "integer", "close", False, True),),
        body_close="content",
        owner="09",
    ),
    _kind(
        "point",
        "lifecycle",
        "provider",
        ("namespace", "checkpoint_id"),
        _facts("open", kind="string", handle="object", step="integer", snapshot="hash_or_null"),
    ),
    _kind(
        "turn_ended",
        "lifecycle",
        "agent",
        ("session", "namespace", "step"),
        _facts("open", namespace="string", step="integer", usage="object"),
    ),
    _kind(
        "provider_status",
        "lifecycle",
        "provider",
        ("session", "step", "ordinal", "try"),
        _facts(
            "open",
            status="string",
            try_="integer",
            error="string",
            wait_s="number_or_null",
        )
        + _facts("close", cleared="boolean", duration_ms="integer"),
    ),
    _kind(
        "fault",
        "lifecycle",
        "engine",
        ("session", "kind"),
        _facts(
            "open",
            kind="string",
            code="string_or_null",
            reason="string_or_null",
            fingerprint="hash",
        ),
        other_parts=("session", "namespace", "step", "kind"),
    ),
    _kind(
        "output_submitted",
        "results",
        "agent",
        ("call_id",),
        (
            *_facts("open", name="string", facts="object"),
            FactSpec("request_hash", "hash", "open", False, True, optional=True),
            FactSpec("contract", "object", "open", False, True, optional=True),
        ),
        body_open="stored",
        key_family="submission",
    ),
    _kind(
        "output_refused",
        "results",
        "engine",
        ("call_id",),
        (
            *_facts("open", name="string", count="integer"),
            FactSpec("request_hash", "hash", "open", False, True, optional=True),
        ),
        body_open="content",
        key_family="submission",
    ),
    _kind(
        "session_ended",
        "lifecycle",
        "engine",
        ("attempt", "session"),
        _facts(
            "open",
            complete="boolean",
            gap="array",
            gap_count="integer",
            settlement="string",
            owed="array",
        ),
    ),
    _kind(
        "hook_ran",
        "lifecycle",
        "hook",
        ("scope", "event", "hook", "index"),
        (
            *_facts(
                "open",
                scope="string",
                index="integer",
                event="string",
                hook="string",
                outcome="string",
            ),
            FactSpec("subject", "string_or_null", "open", True, False),
            FactSpec("reason", "string_or_null", "open", True, False),
        ),
        body_open="content",
        owner="08-agent-configuration",
    ),
    _kind(
        "compaction",
        "context",
        "engine",
        ("attempt", "session", "n"),
        _facts(
            "open",
            n="integer",
            occupancy="integer",
            cut="string",
            before="object",
            after="object",
            input_tokens="integer",
            output_tokens="integer",
        ),
        body_open="stored",
        owner="11",
    ),
    relay,
    _kind(  # 10, 7.11: one for each command run in a sandbox
        "shell",
        "tools",
        "agent",
        ("call_id",),
        _facts("open", call_id="string", sandbox="string", timeout_seconds="integer")
        + _facts("close", exit_code="integer_or_null", truncated="boolean"),
        body_open="content",
        body_close="content_or_stored",
        owner="10",
    ),
)

_UNBUILT: tuple[tuple[Family, str, str], ...] = (
    ("tools", "10", "file_read file_edit"),
    ("tools", "08", "web_search web_read"),
    ("tools", "23", "knowledge_read knowledge_write"),
    ("people", "14", "request approval"),
    ("context", "11", "checklist"),
)
ENTRY_KINDS: Mapping[str, KindSpec] = MappingProxyType(
    {
        **{entry.kind: entry for entry in _BUILT},
        **{
            name: KindSpec(name, family, 1, name, False, owner, (), (), "none", "none", "engine")
            for family, owner, names in _UNBUILT
            for name in names.split()
        },
    }
)


def _built(kind: str) -> KindSpec:
    spec = ENTRY_KINDS.get(kind)
    if spec is None or not spec.built:
        raise EntryShapeError("KIND_NOT_BUILT")
    return spec


def key_text(kind: str, key: EntryKey) -> str:
    spec = _built(kind)
    if not any(len(parts) == len(key) for parts in spec.key_parts) or any(
        type(p) not in (str, int) for p in key
    ):
        raise EntryShapeError("key_parts")
    text = (
        spec.key_family
        + ":"
        + "/".join(str(p).replace("%", "%25").replace("/", "%2F") for p in key)
    )
    if len(text) > KEY_LIMIT:
        raise EntryShapeError("key_too_long")
    return text


def check_payload(
    kind: str,
    phase: Phase,
    facts: Mapping[str, JsonValue],
    body: Content | StoredBody | None,
    filled_in: bool = False,
    *,
    open_facts: Mapping[str, JsonValue] | None = None,
) -> None:
    """Validate phase fields and count stored open facts toward the whole-entry byte limit."""
    spec = _built(kind)
    expected = {f.name: f for f in spec.facts if f.phase == phase}
    for name, fact in expected.items():
        if name not in facts and not fact.optional and (fact.required or not filled_in):
            raise EntryShapeError("fact_missing")
    if facts.keys() - expected.keys():
        raise EntryShapeError("fact_unknown")
    for name, value in facts.items():
        if not fact_matches(kind, name, expected[name].type, value):
            raise EntryShapeError("fact_type")
        if isinstance(value, str) and len(value) > FACT_STRING_LIMIT:
            raise EntryShapeError("string_too_long")
    if len(write_canonical({**(open_facts or {}), **facts})) > FACTS_LIMIT:
        raise EntryShapeError("facts_too_large")
    allowed = spec.body_open if phase == "open" else spec.body_close
    if body is None:
        valid = allowed in ("none", "optional_stored")
    elif isinstance(body, Content):
        valid = allowed in ("content", "content_or_stored")
    else:
        valid = isinstance(body, StoredBody) and allowed in (
            "stored",
            "content_or_stored",
            "optional_stored",
        )
    if not valid:
        raise EntryShapeError("body_form")


def fault_fingerprint(kind: str, code: str | None, reason: str | None) -> Hash:
    return hash_canonical({"kind": kind, "code": code, "reason": reason})
