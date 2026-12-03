"""Choose storage and excerpt on the redacted bytes (07 A2)."""

from dataclasses import dataclass

from mission_control.domain.engine.canonical_json import Hash, hash_bytes
from mission_control.domain.record.entry_types import Content
from mission_control.domain.record.redaction import RedactionPatterns, redact

INLINE_LIMIT = 8192
EXCERPT_LIMIT = 500


@dataclass(frozen=True)
class PreparedBody:
    stored: bytes
    hash: Hash
    size: int
    media_type: str
    excerpt: str | None
    inline: bool


def is_text(media_type: str, data: bytes) -> bool:
    mime = media_type.partition(";")[0].lower()
    if not (
        mime.startswith("text/")
        or mime in {"application/json", "application/x-ndjson", "application/yaml"}
        or (mime.startswith("application/") and mime.endswith("+json"))
    ):
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def excerpt_of(text: str) -> str:
    return text[:EXCERPT_LIMIT]


def decide_body(content: Content, patterns: RedactionPatterns) -> PreparedBody:
    mime = content.media_type.lower()
    data = content.data
    excerpt = None
    if is_text(mime, data):
        text = redact(data.decode("utf-8"), patterns)
        data = text.encode("utf-8")
        excerpt = excerpt_of(text)
    return PreparedBody(data, hash_bytes(data), len(data), mime, excerpt, len(data) <= INLINE_LIMIT)
