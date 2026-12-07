"""Features supported by the pinned provider package (08, 7.7)."""

from collections.abc import Mapping
from dataclasses import dataclass

from jsonschema import Draft202012Validator

from mission_control.domain.json_value import JsonValue


@dataclass(frozen=True)
class FeatureSpec:
    key: str
    provider: str
    description: str
    params_schema: Mapping[str, JsonValue]
    tools: tuple[str, ...]


_LIMIT: dict[str, JsonValue] = {"type": "integer", "minimum": 1}
_LIMITS: dict[str, JsonValue] = {"thread_limit": _LIMIT, "run_limit": _LIMIT}


def _spec(
    key: str, description: str, properties: dict[str, JsonValue], tools: tuple[str, ...] = ()
) -> FeatureSpec:
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if properties:
        schema["anyOf"] = [{"required": ["thread_limit"]}, {"required": ["run_limit"]}]
    return FeatureSpec(key, "deep_agents", description, schema, tools)


PROVIDER_FEATURES = {
    "deep_agents": {
        feature.key: feature
        for feature in (
            _spec(
                "todo_list",
                "Plan work and track progress with a task checklist.",
                {},
                ("write_todos",),
            ),
            _spec("model_call_limit", "Cap model requests per run or thread.", _LIMITS),
            _spec(
                "tool_call_limit",
                "Limit tool calls per run or thread, optionally for a named tool.",
                {
                    **_LIMITS,
                    "tool_name": {"type": "string", "minLength": 1, "maxLength": 64},
                    "exit_behavior": {"enum": ["continue", "end"]},
                },
            ),
        )
    }
}


def check_params(spec: FeatureSpec, params: Mapping[str, JsonValue]) -> str | None:
    error = next(Draft202012Validator(spec.params_schema).iter_errors(dict(params)), None)
    if error is not None:
        return str(error.message)
    thread, run = params.get("thread_limit"), params.get("run_limit")
    if any(isinstance(n, float) for n in (thread, run)):
        return "A call limit must be an integer."
    if (
        spec.key == "tool_call_limit"
        and isinstance(thread, int)
        and isinstance(run, int)
        and run > thread
    ):
        return "The run limit exceeds the thread limit."
    return None


def middleware_name(spec: FeatureSpec, params: Mapping[str, JsonValue]) -> str:
    name = {
        "todo_list": "TodoListMiddleware",
        "model_call_limit": "ModelCallLimitMiddleware",
        "tool_call_limit": "ToolCallLimitMiddleware",
    }[spec.key]
    return (
        f"{name}[{params['tool_name']}]"
        if spec.key == "tool_call_limit" and "tool_name" in params
        else name
    )
