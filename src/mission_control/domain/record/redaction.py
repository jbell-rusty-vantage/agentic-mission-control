"""Ordered redaction of text and of free-text facts (07 section 7.1)."""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_kinds import ENTRY_KINDS


@dataclass(frozen=True)
class RedactionPattern:
    name: str
    regex: re.Pattern[str]


@dataclass(frozen=True)
class RedactionPatterns:
    version: str
    patterns: tuple[RedactionPattern, ...]
    # The values a session's activity resolved, replaced before the patterns (07; 10, R-10-44).
    exact: tuple[str, ...] = ()


class RedactionFileError(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def load_redaction_patterns(path: Path) -> RedactionPatterns:
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise RedactionFileError("missing") from exc
    try:
        rows = tomllib.loads(data.decode("utf-8"))["pattern"]
        if not isinstance(rows, list):
            raise ValueError
        patterns = {}
        for row in rows:
            name, regex = row["name"], row["regex"]
            if not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9_]*", name):
                raise RedactionFileError("name")
            if name in patterns:
                raise RedactionFileError("name_twice")
            try:
                patterns[name] = RedactionPattern(name, re.compile(regex))
            except (re.error, TypeError) as exc:
                raise RedactionFileError("regex") from exc
    except RedactionFileError:
        raise
    except (ValueError, TypeError, KeyError) as exc:
        raise RedactionFileError("toml") from exc
    return RedactionPatterns(hash_bytes(data), tuple(patterns.values()))


def redact(text: str, patterns: RedactionPatterns) -> str:
    for value in sorted(patterns.exact, key=len, reverse=True):
        if len(value) >= 8:
            text = text.replace(value, "[redacted]")
    for pattern in patterns.patterns:
        text = pattern.regex.sub(f"[redacted:{pattern.name}]", text)
    return text


def _redact_value(value: JsonValue, patterns: RedactionPatterns) -> JsonValue:
    if isinstance(value, str):
        return redact(value, patterns)
    if isinstance(value, list):
        return [_redact_value(item, patterns) for item in value]
    if isinstance(value, dict):
        return {k: _redact_value(v, patterns) for k, v in value.items()}
    return value


def redact_facts(
    kind: str, facts: Mapping[str, JsonValue], patterns: RedactionPatterns
) -> dict[str, JsonValue]:
    free = {f.name for f in ENTRY_KINDS[kind].facts if not f.exact}
    return {k: _redact_value(v, patterns) if k in free else v for k, v in facts.items()}
