"""Choose a supported opening block from the stage's pinned model and file media type."""

from collections.abc import Mapping
from typing import Literal

# Bound the bytes encoded into a single opening and copied through graph checkpoints.
MAX_MEDIA_BYTES = 5 * 1024 * 1024
DOCUMENT_SUFFIX = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.oasis.opendocument.text": "odt",
    "application/vnd.apple.pages": "pages",
    "application/vnd.apple.keynote": "key",
    "application/msword": "doc",
    "application/vnd.ms-excel": "xls",
    "application/vnd.ms-powerpoint": "ppt",
    "application/rtf": "rtf",
}
IMAGES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
AUDIO = {"audio/wav", "audio/mpeg", "audio/mp3"}
TEXT = {
    "application/json",
    "application/xml",
    "application/csv",
    "application/yaml",
    "application/toml",
    "application/javascript",
    "application/sql",
    "application/graphql",
    "application/x-yaml",
    "application/x-ndjson",
    "application/json5",
    "message/rfc822",
}

Block = Literal["text", "image", "file", "audio"]


def block_type(media: str, model: Mapping[str, object]) -> Block | None:
    """Return the common LangChain block the configured transport can encode."""
    if media.startswith("text/") or media.endswith(("+json", "+xml")) or media in TEXT:
        return "text"
    scripted = model.get("kind") == "scripted"
    vendor = model.get("vendor") if model.get("kind") == "vendor" else None
    chat = model.get("kind") == "gateway" or (
        vendor == "openai" and model.get("api") != "responses"
    )
    responses = vendor == "openai" and model.get("api") == "responses"
    features = model.get("features")
    native = features if isinstance(features, Mapping) else {}
    if scripted or native.get("image_inputs") == "native":
        if media in IMAGES:
            return "image"
        if media == "application/pdf":
            return "file"
    if media in DOCUMENT_SUFFIX and media != "application/pdf" and (scripted or responses):
        return "file"
    if media in AUDIO and (scripted or (chat and native.get("audio_inputs") == "native")):
        return "audio"
    return None
