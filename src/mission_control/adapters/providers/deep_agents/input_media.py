"""Render sealed input bytes for Deep Agents and keep media out of transcript text."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from io import BytesIO
from typing import Any
from zipfile import BadZipFile, ZipFile

from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.compiler.media_blocks import (
    DOCUMENT_SUFFIX,
    MAX_MEDIA_BYTES,
    Block,
    block_type,
)

# Message content follows the LangChain JSON boundary.
type Content = str | list[str | dict[str, Any]]

# Check the container directory without unpacking files or resolving any document links.
_PACKAGE_PARTS = {
    "docx": "word/document.xml",
    "pptx": "ppt/presentation.xml",
    "xlsx": "xl/workbook.xml",
    "odt": "content.xml",
}
_MAX_PACKAGE_PARTS = 4096  # Bound work even for archives of empty members.
_MAX_PACKAGE_BYTES = 64 * 1024 * 1024  # Refuse excessive declared expansion.


def _package_matches(data: bytes, suffix: str) -> bool:
    if not data.startswith(b"PK\x03\x04") or data.count(b"PK\x01\x02") > _MAX_PACKAGE_PARTS:
        return False
    try:
        with ZipFile(BytesIO(data)) as package:
            names = set(package.namelist())
            parts = package.infolist()
            if (
                not names
                or len(names) != len(parts)
                or sum(part.file_size for part in parts) > _MAX_PACKAGE_BYTES
                or any(part.flag_bits & 1 for part in parts)
            ):
                return False
            if suffix in _PACKAGE_PARTS:
                return _PACKAGE_PARTS[suffix] in names
            return any(name.startswith("Index/") for name in names)
    except (BadZipFile, ValueError, NotImplementedError):
        return False


def _signature_matches(media: str, data: bytes) -> bool:
    match media:
        case "image/png":
            return data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR"
        case "image/jpeg":
            return data.startswith(b"\xff\xd8\xff") and b"\xff\xd9" in data
        case "image/gif":
            return data.startswith((b"GIF87a", b"GIF89a"))
        case "image/webp":
            return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
        case "audio/wav":
            return data.startswith(b"RIFF") and data[8:12] == b"WAVE"
        case "audio/mp3" | "audio/mpeg":
            return data.startswith(b"ID3") or (len(data) > 2 and data[0] == 255 and data[1] >= 224)
        case "application/pdf":
            return data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:]
        case "application/rtf":
            return data.startswith(b"{\\rtf")
        case "application/msword" | "application/vnd.ms-excel" | "application/vnd.ms-powerpoint":
            return data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
        case _:
            return _package_matches(data, DOCUMENT_SUFFIX[media])


def validate_inline(
    data: bytes, media_type: str | None, model: Mapping[str, object], remaining: int
) -> Block:
    """Check the sealed model, remaining media budget and signature before opening a stage."""
    media = (media_type or "text/plain").partition(";")[0].lower()
    kind = block_type(media, model)
    if not kind:
        raise ProviderRefused("INPUT_MEDIA_INVALID", "unsupported")
    if kind == "text":
        try:
            data.decode()
        except UnicodeDecodeError as error:
            raise ProviderRefused("INPUT_MEDIA_INVALID", "utf8") from error
    elif len(data) > min(remaining, MAX_MEDIA_BYTES):
        raise ProviderRefused("INPUT_MEDIA_INVALID", "size")
    elif not _signature_matches(media, data):
        raise ProviderRefused("INPUT_MEDIA_INVALID", "signature")
    return kind


def media_block(item: Mapping[str, Any], data: bytes) -> dict[str, Any]:
    """Encode one tested block in the shared LangChain format for the pinned adapters."""
    media = item["media_type"].partition(";")[0].lower()
    block = {
        "type": item["block"],
        "mime_type": "audio/mp3" if media == "audio/mpeg" else media,
        "base64": base64.b64encode(data).decode(),
    }
    if item["block"] == "file":
        block["filename"] = f"{item['binding']}.{DOCUMENT_SUFFIX[media]}"
    return block


def record_text(content: Content) -> str:
    """Keep text verbatim and replace every media payload with a digest of its original bytes."""
    if isinstance(content, str):
        return content
    record: list[str | dict[str, Any]] = []
    for block in content:
        if isinstance(block, dict) and "base64" in block:
            raw = base64.b64decode(block["base64"], validate=True)
            metadata = {key: value for key, value in block.items() if key != "base64"}
            record.append({**metadata, "hash": hash_bytes(raw), "size": len(raw)})
        else:
            record.append(block)
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"))
