"""Responses tools, continuation and explicit server-side delegation."""

from . import Payload

MULTI_AGENT = "responses_multi_agent=v1"


def check_settings(args: Payload) -> str | None:
    """Enforce mutually exclusive context and required beta opt-in."""
    if not args.get("model") and not args.get("prompt"):
        return "Choose a model or a saved prompt."
    if args.get("conversation") and args.get("previous_response_id"):
        return "Choose conversation or previous_response_id."
    if args.get("multi_agent") and MULTI_AGENT not in args.get("betas", []):
        return "Include responses_multi_agent=v1 in betas."
    return None


def tools(shape: Payload) -> Payload:
    """Map each SDK tool discriminator to its schema, including new tools after upgrades."""
    options = shape["properties"].get("tools", {}).get("items", {}).get("anyOf", [])
    result = {}
    for option in options:
        node = shape.get("$defs", {}).get(option.get("$ref", "").split("/")[-1], {})
        field = node.get("properties", {}).get("type", {})
        for name in field.get("enum", [field.get("const")]):
            if name:
                result[name] = node
    return result
