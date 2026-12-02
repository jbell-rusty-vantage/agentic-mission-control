"""Values transportable as JSON, shared by compiler edits and surface contracts."""

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
