"""Catalog body schemas, reference extraction and field diagnostics (08, 7.2)."""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import fields
from typing import Literal, NoReturn, cast
from urllib.parse import urlsplit

from mission_control.domain.agents.agent_fragments import (
    MAX_CAPABILITIES,
    MAX_HOOKS,
    MAX_INSTRUCTION,
)
from mission_control.domain.agents.lifecycle_events import (
    LIFECYCLE_EVENTS,
    MAX_HOOK_SECONDS,
    MAX_MATCH,
    REFUSING_EVENTS,
)
from mission_control.domain.agents.provider_features import (
    PROVIDER_FEATURES,
    check_params,
    middleware_name,
)
from mission_control.domain.catalog.catalog_items import (
    CAPABILITY_KINDS,
    ItemFile,
    ItemRefused,
    parse_ref,
)
from mission_control.domain.engine.compiler.compile_types import CatalogItem
from mission_control.domain.engine.compiler.manifest_types import (
    GATED_TOOL_CLASSES,
    OutputContract,
    Ref,
)
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document
from mission_control.domain.json_value import JsonValue

MAX_INSTRUCTION_PARTS = 32
MAX_SKILL_FILES = 64
MAX_SKILL_PATH = 256
MAX_SERVER_ID = 24
MAX_MODEL_TOOL_NAME = 64
MAX_HEADERS = 8
MAX_HEADER_NAME = 64
MAX_MODEL_NAME = 128
MAX_SIGNAL_NAME = 64
MAX_HOOK_REASON = 500
MAX_SKILL_NAME = 64
MAX_SKILL_DESCRIPTION = 1_024
# Where a skill came from: the search reads each key as a facet (component_discovery), and
# `catalog_find --collection` selects on the first. All are optional.
SKILL_SOURCE_KEYS = "collection repository commit license"
# A source text is a name, a repository address or a commit id: 128 characters hold a repository
# URL and a 64-digit commit, and keep a facet short.
MAX_SOURCE_TEXT = 128
# A collection is lower-case words joined by `-`, e.g. knowledge-services.
_COLLECTION = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MODEL_FEATURES = ("tool_calling", "structured_output", "image_inputs", "reasoning_output")
ModelRoute = Literal["scripted", "vendor", "gateway"]
_SECRET = re.compile(r"[a-z][a-z0-9_]{0,63}")


def _fail(pointer: str, reason: str = "schema") -> NoReturn:
    raise ItemRefused("ITEM_BODY_INVALID", reason, {"pointer": pointer})


def _pointer(parent: str, key: str) -> str:
    return parent + "/" + key.replace("~", "~0").replace("/", "~1")


def _keys(
    body: Mapping[str, JsonValue], required: str = "", optional: str = "", parent: str = ""
) -> None:
    required_keys = required.split()
    allowed = {*required_keys, *optional.split()}
    for key in body:
        if key not in allowed:
            _fail(_pointer(parent, key))
    for key in required_keys:
        if key not in body:
            _fail(_pointer(parent, key))


def _int(value: object, pointer: str, maximum: int | None = None) -> None:
    if type(value) is not int or value < 1 or (maximum is not None and value > maximum):
        _fail(pointer)


def _ref(value: object, kinds: Collection[str], pointer: str) -> None:
    if not isinstance(value, str) or (parts := parse_ref(value)) is None:
        _fail(pointer)
    if parts.kind not in kinds:
        _fail(pointer, "ref_kind")


def _list(value: JsonValue, pointer: str, maximum: int) -> list[JsonValue]:
    if not isinstance(value, list) or len(value) > maximum:
        _fail(pointer)
    return value


def _text(value: object, maximum: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= maximum


def _url(value: JsonValue, pointer: str) -> str:
    if isinstance(value, str):
        try:
            if any(char.isspace() or ord(char) < 32 for char in value):
                _fail(pointer, "url")
            parts = urlsplit(value)
            _ = parts.port  # Validate port syntax and range before a probe.
            if (
                parts.hostname
                and parts.username is None
                and (
                    parts.scheme == "https"
                    or (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1"))
                )
            ):
                return value
        except ValueError:
            pass
    _fail(pointer, "url")


def _model(file: ItemFile, production: bool) -> None:
    b = file.body
    route = b.get("kind")
    if route == "scripted":
        if production:
            raise ItemRefused("SCRIPTED_MODEL_REFUSED", "scripted", {"ref": file.ref})
        if "key" in b:  # a scripted model has no key and asks for none (10, 7.12, row 08)
            _fail("/key")
        return
    if route not in ("vendor", "gateway"):
        _fail("/kind")
    _keys(
        b,
        "kind model features max_input_tokens key "
        + ("vendor" if route == "vendor" else "base_url"),
        "family cache_prefix_min_bytes api"
        if route == "vendor"
        else "vendor family cache_prefix_min_bytes",
    )
    for label in ("vendor", "family"):
        if label in b and not _text(b[label], MAX_MODEL_NAME):
            _fail("/" + label)
    if route == "vendor" and b["vendor"] not in ("openai", "anthropic"):
        _fail("/vendor")
    if "api" in b and (
        b.get("vendor") != "openai" or b["api"] not in ("responses", "chat_completions")
    ):
        _fail("/api")
    if not _text(b["model"], MAX_MODEL_NAME) or ":" in str(b["model"]):
        _fail("/model")
    if route == "gateway":
        _url(b["base_url"], "/base_url")
    key = b.get("key")
    if "key" in b and (not isinstance(key, str) or not _SECRET.fullmatch(key)):
        _fail("/key")
    _int(b["max_input_tokens"], "/max_input_tokens")
    if "cache_prefix_min_bytes" in b:
        _int(b["cache_prefix_min_bytes"], "/cache_prefix_min_bytes")
    features = b["features"]
    if not isinstance(features, dict):
        _fail("/features")
    _keys(features, " ".join(MODEL_FEATURES), "audio_inputs", parent="/features")
    for name in features:
        if features[name] not in ("native", "emulated", "absent"):
            _fail("/features/" + name)


def server_address(file: ItemFile) -> tuple[str, dict[str, str]]:
    try:
        return _server_address(file)
    except ItemRefused as error:
        raise ItemRefused(
            error.code, error.reason, {"ref": file.ref, "kind": file.kind, **error.detail}
        ) from error


def _server_address(file: ItemFile) -> tuple[str, dict[str, str]]:
    b = file.body
    if "url" not in b:
        _fail("/url")
    url = _url(b["url"], "/url")
    headers = b.get("headers", {})
    if not isinstance(headers, dict) or len(headers) > MAX_HEADERS:
        _fail("/headers")
    for name, key in headers.items():
        if (
            not _text(name, MAX_HEADER_NAME)
            or not re.fullmatch(r"[A-Za-z0-9-]+", name)
            or not isinstance(key, str)
            or not _SECRET.fullmatch(key)
        ):
            _fail(_pointer("/headers", name))
    return url, cast(dict[str, str], headers)


def _server(file: ItemFile) -> None:
    b = file.body
    _keys(b, "transport url", "headers tools metering")
    if b["transport"] != "http":
        _fail("/transport")
    _server_address(file)
    names = [t.name for t in file.tool_definitions or ()]
    if "tools" in b:
        tools = b["tools"]
        if not isinstance(tools, list):
            _fail("/tools")
        for i, name in enumerate(tools):
            if not isinstance(name, str) or name in tools[:i]:
                _fail(f"/tools/{i}")
            if name not in names:
                _fail(f"/tools/{i}", "tool_name")
    if "metering" in b:
        meter = b["metering"]
        if not isinstance(meter, dict) or set(meter) != {
            "tool",
            "service",
            "price_ref",
            "usd_per_unit",
        }:
            _fail("/metering")
        if (
            meter["tool"] not in cast(list[str], b.get("tools", names))
            or not all(
                isinstance(meter[k], str)
                and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", cast(str, meter[k]))
                for k in ("service", "price_ref")
            )
            or not isinstance(meter["usd_per_unit"], str)
            or not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?", meter["usd_per_unit"])
        ):
            _fail("/metering")
    model_names = {re.sub(r"[^A-Za-z0-9_-]", "_", f"mcp__{file.item}__{name}") for name in names}
    if (
        len(file.item) > MAX_SERVER_ID
        or len(names) != len(model_names)
        or any(len(n) > MAX_MODEL_TOOL_NAME for n in model_names)
    ):
        _fail("", "tool_name")


def _skill_source(source: JsonValue) -> None:
    """Check a skill's optional `source`: known keys, each a short text, a collection's grammar."""
    if not isinstance(source, dict):
        _fail("/source")
    _keys(source, optional=SKILL_SOURCE_KEYS, parent="/source")
    for key, value in source.items():
        if not _text(value, MAX_SOURCE_TEXT):
            _fail(_pointer("/source", key))
    collection = source.get("collection")
    if isinstance(collection, str) and not _COLLECTION.fullmatch(collection):
        _fail("/source/collection")


def _skill(file: ItemFile) -> None:
    _keys(file.body, "files", "source")
    if "source" in file.body:
        _skill_source(file.body["source"])
    files = file.body["files"]
    if not isinstance(files, dict):
        _fail("/files")
    if len(files) > MAX_SKILL_FILES:
        _fail("/files", "too_many_files")
    for path, content in files.items():
        if not _text(path, MAX_SKILL_PATH) or any(
            segment in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]+", segment)
            for segment in path.split("/")
        ):
            _fail(_pointer("/files", path), "skill_file")
        if not isinstance(content, str):
            _fail(_pointer("/files", path))
    if not _text(file.item, MAX_SKILL_NAME) or not re.fullmatch(
        r"[a-z0-9]+(?:-[a-z0-9]+)*", file.item
    ):
        _fail("", "skill_name")
    content = files.get("SKILL.md")
    if not isinstance(content, str):
        _fail("/files/SKILL.md", "skill_file")
    match = re.match(r"\A---\r?\n(.*?)^---\r?\n", content, re.DOTALL | re.MULTILINE)
    try:
        front = read_document(match[1].encode()) if match else None
    except (ValueError, RecursionError):
        _fail("/files/SKILL.md", "skill_file")
    if not isinstance(front, ParsedDocument):
        _fail("/files/SKILL.md", "skill_file")
    if front.value.get("name") != file.item:
        _fail("/files/SKILL.md", "skill_name")
    if not _text(front.value.get("description"), MAX_SKILL_DESCRIPTION):
        _fail("/files/SKILL.md", "skill_file")


def _hook(b: Mapping[str, JsonValue]) -> None:
    _keys(b, "events action", "reason patch time_bound_seconds")
    events = _list(b["events"], "/events", len(LIFECYCLE_EVENTS))
    if not events:
        _fail("/events")
    for i, event in enumerate(events):
        if event not in LIFECYCLE_EVENTS:
            _fail(f"/events/{i}", "event_unknown")
        if event in events[:i]:
            _fail(f"/events/{i}")
    action = b["action"]
    if action not in ("observe", "refuse", "rewrite"):
        _fail("/action")
    if action != "observe" and any(event not in REFUSING_EVENTS for event in events):
        _fail("/action", "action_not_allowed")
    reason = b.get("reason")
    if ("reason" in b) != (action == "refuse") or (
        action == "refuse"
        and (
            not _text(reason, MAX_HOOK_REASON)
            or len(str(reason).splitlines()) != 1
            or str(reason).endswith(("\n", "\r"))
        )
    ):
        _fail("/reason")
    if ("patch" in b) != (action == "rewrite") or (
        action == "rewrite" and (not isinstance(b.get("patch"), dict) or not b["patch"])
    ):
        _fail("/patch")
    if "time_bound_seconds" in b:
        _int(b["time_bound_seconds"], "/time_bound_seconds", MAX_HOOK_SECONDS)


def _attachment(value: JsonValue, p: str) -> None:
    if not isinstance(value, dict):
        _fail(p)
    _keys(value, "use on", "match emit required", p)
    _ref(value["use"], ("hook",), p + "/use")
    if value["on"] not in LIFECYCLE_EVENTS:
        _fail(p + "/on", "event_unknown")
    if "match" in value and not _text(value["match"], MAX_MATCH):
        _fail(p + "/match")
    emit = value.get("emit")
    if "emit" in value and (
        not isinstance(emit, str)
        or not _text(emit, MAX_SIGNAL_NAME)
        or not re.fullmatch(r"[a-z0-9_-]+", emit)
    ):
        _fail(p + "/emit")
    if "required" in value and not isinstance(value["required"], bool):
        _fail(p + "/required")


def _settings(kind: str, settings: dict[str, JsonValue]) -> None:
    from jsonschema import Draft202012Validator

    from mission_control.domain.sandbox.sandbox_fragments import PROFILE_SETTINGS

    for key, value in settings.items():
        p = _pointer("/settings", key)
        if key in PROFILE_SETTINGS:  # 10, 7.2: the six sandbox settings
            schema, kinds = PROFILE_SETTINGS[key]
            if kind not in kinds or not Draft202012Validator(dict(schema)).is_valid(value):
                _fail(p)
            continue
        if key not in (
            "provider",
            "model",
            "capabilities",
            "hooks",
            "gated_tool_classes",
            "max_sessions",
            "transfer.profile",
        ):
            _fail(p, "unknown_setting")
        if (key == "provider" and kind == "agent_profile") or (
            key in ("gated_tool_classes", "max_sessions", "transfer.profile")
            and kind != "workflow_profile"
        ):
            _fail(p)
        if key in ("provider", "model", "transfer.profile"):
            _ref(value, ("transfer_profile" if key == "transfer.profile" else key,), p)
        elif key == "max_sessions":
            _int(value, p)
        elif key == "hooks":
            for i, attachment in enumerate(_list(value, p, MAX_HOOKS)):
                _attachment(attachment, f"{p}/{i}")
        else:
            values = _list(
                value, p, MAX_CAPABILITIES if key == "capabilities" else len(GATED_TOOL_CLASSES)
            )
            for i, entry in enumerate(values):
                if entry in values[:i]:
                    _fail(f"{p}/{i}")
                if key == "capabilities":
                    _ref(entry, CAPABILITY_KINDS, f"{p}/{i}")
                elif entry not in GATED_TOOL_CLASSES:
                    _fail(f"{p}/{i}")


def _features(features: JsonValue, provider: JsonValue) -> None:
    if not isinstance(features, list):
        _fail("/features")
    if not features:
        return
    if not isinstance(provider, str) or (parts := parse_ref(provider)) is None:
        _fail("/settings/provider")
    specs = PROVIDER_FEATURES.get(parts.item, {})
    names = set()
    for i, feature in enumerate(features):
        p = f"/features/{i}"
        if not isinstance(feature, dict):
            _fail(p)
        _keys(feature, "key", "params", p)
        key = feature["key"]
        if not isinstance(key, str):
            _fail(p + "/key")
        if key not in specs:
            _fail(p + "/key", "feature_unknown")
        params = feature.get("params", {})
        if not isinstance(params, dict) or check_params(specs[key], params) is not None:
            _fail(p + "/params", "feature_params")
        name = middleware_name(specs[key], params)
        if name in names:
            _fail(p, "feature_twice")
        names.add(name)


def _profile(file: ItemFile) -> None:
    b = file.body
    _keys(
        b,
        optional={
            "agent_profile": "instructions settings",
            "harness_profile": "features settings session_graph",
            "workflow_profile": "settings",
        }[file.kind],
    )
    if "session_graph" in b and b["session_graph"] not in ("root", "subgraph"):
        _fail("/session_graph")
    instructions = _list(b.get("instructions", []), "/instructions", MAX_INSTRUCTION_PARTS)
    for i, entry in enumerate(instructions):
        _ref(entry, ("instruction_part",), f"/instructions/{i}")
        if entry in instructions[:i]:
            _fail(f"/instructions/{i}")
    settings = b.get("settings", {})
    if not isinstance(settings, dict):
        _fail("/settings")
    _settings(file.kind, settings)
    _features(b.get("features", []), settings.get("provider"))


def validate_body(file: ItemFile, production: bool) -> None:
    try:
        _validate(file, production)
    except ItemRefused as error:
        raise ItemRefused(
            error.code, error.reason, {"ref": file.ref, "kind": file.kind, **error.detail}
        ) from error


def _validate(file: ItemFile, production: bool) -> None:
    b = file.body
    match file.kind:
        case "rubric":
            _keys(b, "acceptance_version dimensions")
            _int(b["acceptance_version"], "/acceptance_version")
            dims = _list(b["dimensions"], "/dimensions", 32)
            if (
                not dims
                or any(not _text(value, 128) for value in dims)
                or len(set(map(str, dims))) != len(dims)
            ):
                _fail("/dimensions")
        case "effect":
            _keys(b, "transport target", "result status_probe")
            if b["transport"] != "http_idempotent" or not _text(b["target"], 128):
                _fail("/target")
            if "result" in b and b["result"] != "receipt":
                _fail("/result")
            if "status_probe" in b and not isinstance(b["status_probe"], bool):
                _fail("/status_probe")
        case "operator":
            from mission_control.domain.catalog.operator_item import validate_operator_body
            from mission_control.domain.engine.operator_contracts import OperatorFailure

            try:
                validate_operator_body(dict(b))
            except OperatorFailure as error:
                _fail(error.pointer)
        case "model":
            _model(file, production)
        case "schema":
            _keys(b, "document")
            if not isinstance(b["document"], dict):
                _fail("/document")
        case "provider":
            _keys(b)
        case "transfer_profile":
            _keys(b, "inline_limit_bytes largest_digest_bytes largest_index_line_bytes")
            for k, v in b.items():
                _int(v, "/" + k)
        case "instruction_part":
            _keys(b, "text")
            if not _text(b["text"], MAX_INSTRUCTION):
                _fail("/text")
        case "contract_profile":
            _keys(b, "fields", "candidate_registration")
            if "candidate_registration" in b:
                registration = b["candidate_registration"]
                if not isinstance(registration, dict):
                    _fail("/candidate_registration")
                _keys(registration, "target audience", parent="/candidate_registration")
                _ref(registration["target"], ("effect",), "/candidate_registration/target")
                if registration["audience"] != "named_judges":
                    _fail("/candidate_registration/audience")
            value = b["fields"]
            if not isinstance(value, dict):
                _fail("/fields")
            _keys(
                value,
                optional=" ".join(
                    f.name for f in fields(OutputContract) if f.name not in ("name", "profile")
                ),
                parent="/fields",
            )
        case "check":
            _keys(b, optional="runner samples params_schema")
            if b.get("runner") is not None and not isinstance(b["runner"], str):
                _fail("/runner")
            samples = b.get("samples")
            if samples is not None:
                if not isinstance(samples, dict):
                    _fail("/samples")
                _keys(samples, "good bad", parent="/samples")
            if "params_schema" in b and not isinstance(b["params_schema"], dict):
                _fail("/params_schema")
        case "skill":
            _skill(file)
        case "mcp_server":
            _server(file)
        case "hook":
            _hook(b)
        case "agent_profile" | "harness_profile" | "workflow_profile":
            _profile(file)


def named_refs(item: CatalogItem) -> Sequence[Ref]:
    kind = item.ref.partition(":")[0]
    refs: list[object] = []

    def list_values(value: object) -> list[object]:
        return value if isinstance(value, list) else []

    if kind == "workflow":
        if item.body.get("configuration_run_id"):
            refs.extend(list_values(item.body.get("calls")))
        for side in ("inputs", "exports"):
            refs.extend(
                row.get("schema")
                for row in list_values(item.body.get(side))
                if isinstance(row, dict)
            )
    elif kind == "contract_profile":
        output = item.body.get("fields")
        if isinstance(output, dict):
            refs.append(output.get("schema"))
            refs.extend(
                row.get("use") for row in list_values(output.get("checks")) if isinstance(row, dict)
            )
    elif kind in ("agent_profile", "harness_profile", "workflow_profile"):
        refs.extend(list_values(item.body.get("instructions")))
        settings = item.body.get("settings")
        if isinstance(settings, dict):
            refs.extend((settings.get("provider"), settings.get("model")))
            refs.extend(list_values(settings.get("capabilities")))
            refs.extend(
                row.get("use")
                for row in list_values(settings.get("hooks"))
                if isinstance(row, dict)
            )
            refs.append(settings.get("transfer.profile"))
    return tuple(dict.fromkeys(Ref(ref) for ref in refs if isinstance(ref, str)))
