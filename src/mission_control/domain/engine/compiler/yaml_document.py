"""One YAML 1.2 document, read by the manifest's rules (03, 5.1; R-03-9): at most 1,048,576 bytes,
the core schema, a mapping at the top, no anchor, alias, explicit tag or merge key, and no key twice
in one mapping, found on the event stream the parser composes.

    read_document(data, limit) -> ParsedDocument | YamlRefusal

The seed catalog's item files and the Provider table's files are read by the same rules (03,
section 2, rule 6). A plain scalar resolves by YAML 1.2's core schema: `yes` and `on` stay text,
and `0755` is the decimal integer 755 (an octal is written `0o755`). Pure.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

import yaml

MAX_MANIFEST_BYTES = 1_048_576  # a starting value (R-03-9)

YamlReason = Literal["too_large", "not_yaml", "duplicate_key"]
Path = tuple[str | int, ...]

_NULL = re.compile(r"^(~|null|Null|NULL|)$")
_BOOL_TRUE = re.compile(r"^(true|True|TRUE)$")
_BOOL_FALSE = re.compile(r"^(false|False|FALSE)$")
_INT10 = re.compile(r"^[-+]?[0-9]+$")
_INT8 = re.compile(r"^0o[0-7]+$")
_INT16 = re.compile(r"^0x[0-9a-fA-F]+$")
_FLOAT = re.compile(r"^[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?$")
_INF = re.compile(r"^[-+]?\.(inf|Inf|INF)$")
_NAN = re.compile(r"^\.(nan|NaN|NAN)$")


@dataclass(frozen=True)
class YamlRefusal:
    """Why the bytes are not one document by the manifest's rules. `path` is the mapping that
    repeats a key, for `duplicate_key`; `key` is the repeated key."""

    reason: YamlReason
    what: str
    path: Path = ()
    key: str = ""
    document: object = None  # for `duplicate_key`: the tree, to address the mapping


@dataclass(frozen=True)
class ParsedDocument:
    value: dict[str, object]
    # The line and column of each node, by its path of keys and positions: the manifest's order.
    positions: dict[Path, tuple[int, int]] = field(default_factory=dict)


def resolve_plain(text: str) -> object:
    """A plain scalar by YAML 1.2's core schema."""
    if _NULL.match(text):
        return None
    if _BOOL_TRUE.match(text):
        return True
    if _BOOL_FALSE.match(text):
        return False
    if _INT10.match(text):
        return int(text)
    if _INT8.match(text):
        return int(text, 0)
    if _INT16.match(text):
        return int(text, 0)
    if _FLOAT.match(text):
        return float(text)
    if _INF.match(text):
        return float("-inf") if text.startswith("-") else float("inf")
    if _NAN.match(text):
        return float("nan")
    return text


def _at(mark: yaml.Mark | None) -> str:
    if mark is None:
        return ""
    return f" at line {mark.line + 1}, column {mark.column + 1}"


class _NotOneDocument(Exception):
    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


@dataclass
class _Builder:
    positions: dict[Path, tuple[int, int]] = field(default_factory=dict)
    duplicate: tuple[Path, str] | None = None

    def build(self, events: Sequence[yaml.Event], index: int, path: Path) -> tuple[object, int]:
        event = events[index]
        mark = event.start_mark
        if mark is not None:
            self.positions[path] = (mark.line, mark.column)
        if isinstance(event, yaml.AliasEvent):
            raise _NotOneDocument(
                f"The text uses an alias, `*{event.anchor}`{_at(event.start_mark)}."
            )
        anchor = getattr(event, "anchor", None)
        if anchor is not None:
            raise _NotOneDocument(f"The text uses an anchor, `&{anchor}`{_at(event.start_mark)}.")
        tag = getattr(event, "tag", None)
        if tag is not None:
            raise _NotOneDocument(f"The text uses a tag, `{tag}`{_at(event.start_mark)}.")
        if isinstance(event, yaml.ScalarEvent):
            plain = not event.style  # plain: no style mark
            return (resolve_plain(event.value) if plain else event.value), index + 1
        if isinstance(event, yaml.SequenceStartEvent):
            items: list[object] = []
            index += 1
            while not isinstance(events[index], yaml.SequenceEndEvent):
                item, index = self.build(events, index, (*path, len(items)))
                items.append(item)
            return items, index + 1
        if isinstance(event, yaml.MappingStartEvent):
            mapping: dict[str, object] = {}
            index += 1
            while not isinstance(events[index], yaml.MappingEndEvent):
                key_event = events[index]
                if not isinstance(key_event, yaml.ScalarEvent):
                    where = _at(key_event.start_mark)
                    raise _NotOneDocument(f"A key is not a scalar{where}.")
                if key_event.anchor is not None or key_event.tag is not None:
                    where = _at(key_event.start_mark)
                    raise _NotOneDocument(f"A key carries an anchor or a tag{where}.")
                if not key_event.style and key_event.value == "<<":
                    where = _at(key_event.start_mark)
                    raise _NotOneDocument(f"The text uses a merge key, `<<`{where}.")
                key = key_event.value
                value, index = self.build(events, index + 1, (*path, key))
                if key in mapping:
                    if self.duplicate is None:
                        self.duplicate = (path, key)
                    continue
                mapping[key] = value
            return mapping, index + 1
        raise _NotOneDocument(f"The text holds an unexpected node{_at(event.start_mark)}.")


def read_document(data: bytes, limit: int = MAX_MANIFEST_BYTES) -> ParsedDocument | YamlRefusal:
    """The document the bytes hold, or why they do not hold one by the manifest's rules."""
    if len(data) > limit:
        return YamlRefusal(
            "too_large", f"The document is {len(data):,} bytes, more than {limit:,}."
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        return YamlRefusal("not_yaml", f"The bytes are not UTF-8 text, at byte {error.start}.")
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        events = list(yaml.parse(text, Loader=loader))
    except yaml.MarkedYAMLError as error:
        problem = error.problem or "it does not parse"
        return YamlRefusal("not_yaml", f"The text is not YAML: {problem}{_at(error.problem_mark)}.")
    except yaml.YAMLError as error:
        return YamlRefusal("not_yaml", f"The text is not YAML: {error}.")
    starts = [e for e in events if isinstance(e, yaml.DocumentStartEvent)]
    if len(starts) > 1:
        second = starts[1].start_mark
        return YamlRefusal("not_yaml", f"The text holds a second YAML document{_at(second)}.")
    if not starts or isinstance(events[2], yaml.DocumentEndEvent):
        return YamlRefusal("not_yaml", "The text holds no document.")
    builder = _Builder()
    try:
        value, _ = builder.build(events, 2, ())
    except _NotOneDocument as refusal:
        return YamlRefusal("not_yaml", refusal.what)
    if not isinstance(value, dict):
        return YamlRefusal("not_yaml", "The top of the document is not a mapping.")
    if builder.duplicate is not None:
        path, key = builder.duplicate
        return YamlRefusal(
            "duplicate_key", f"A mapping holds the key `{key}` twice.", path, key, value
        )
    return ParsedDocument(value, builder.positions)
