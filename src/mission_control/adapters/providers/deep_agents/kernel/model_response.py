"""Select bounded model identity fields from the SDK response metadata for the journal."""

from collections.abc import Mapping


def response_facts(metadata: Mapping[str, object]) -> dict[str, str]:
    model = metadata.get("model") or metadata.get("model_name")
    fields = {"response_model": model, "response_id": metadata.get("id")}
    return {
        key: value
        for key, value in fields.items()
        if isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable()
    }
