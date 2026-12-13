"""The import plan: the catalog items a source's skills become, each checked before any is put.

`catalog_import` (application/catalog/importing.py) reads a configured source's offer through its
port, plans it here, and puts each planned document through the catalog's ordinary put under a
request id of its own (`item_request_id`). Planning is pure: it reads no file and writes nothing,
so a dry run and the real import judge every skill by the same rules, today's `read_item_file`
and `validate_body`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256

from mission_control.domain.catalog.catalog_items import ItemRefused, read_item_file
from mission_control.domain.catalog.item_bodies import validate_body
from mission_control.domain.engine.canonical_json import write_canonical

# A source's name: what a caller sends to name a configured source, and how the sources file names
# it. Lower-case, so a name reads the same on every surface.
SOURCE_NAME_PATTERN = r"[a-z][a-z0-9_]{0,39}"
# The edge's request id grammar (`[A-Za-z0-9._:-]{1,128}`, application/edge/request_parse.py): an
# item's request id is the caller's id with a suffix, so it must stay within the same 128.
MAX_REQUEST_ID = 128
# 12 hexadecimal digits of the ref's hash tell one source's items apart (48 bits) and keep the
# caller's id readable in the audit row.
_REF_DIGITS = 12
# A caller's id too long to keep whole is replaced by 32 digits of its own hash: still the same id
# on every repeat, and still unlike any other caller's.
_LONG_ID_DIGITS = 32


@dataclass(frozen=True, kw_only=True)
class OfferedSkill:
    """One skill a source offers: its id, version and files (path → text).

    `unread` says why the source could not offer the skill's files (a file that is not UTF-8 text,
    a link out of its folder, too many files or bytes); such a skill is planned as a refused line.
    """

    id: str
    version: str
    files: Mapping[str, str]
    unread: str | None = None


@dataclass(frozen=True, kw_only=True)
class PlannedItem:
    """One offered item, checked: a document ready to put, or the reason it cannot be."""

    ref: str
    document: bytes | None
    hash: str | None
    files: int
    code: str | None = None
    reason: str | None = None


def plan_skills(
    skills: Sequence[OfferedSkill], collection: str, production: bool
) -> tuple[PlannedItem, ...]:
    """Build `skill:<id>@<version>` with `{files, source: {collection}}` for each offered skill,
    and check it with today's `read_item_file` and `validate_body`.

    Args:
        skills: The skills the source offers, in the source's order.
        collection: The collection the source names; each item's body says it came from there.
        production: Whether the installation is in production (the body rules differ).

    Returns:
        One planned item per skill, in the same order: a document and its hash, or the refusal's
        code and reason.
    """
    return tuple(_plan_skill(skill, collection, production) for skill in skills)


def _plan_skill(skill: OfferedSkill, collection: str, production: bool) -> PlannedItem:
    ref = f"skill:{skill.id}@{skill.version}"
    if skill.unread is not None:
        return PlannedItem(
            ref=ref,
            document=None,
            hash=None,
            files=len(skill.files),
            code="ITEM_BODY_INVALID",
            reason=f"skill_file: {skill.unread}",
        )
    body = {"files": dict(skill.files), "source": {"collection": collection}}
    try:
        item = read_item_file(write_canonical({"ref": ref, "body": body}))
        validate_body(item, production)
    except ItemRefused as error:
        return PlannedItem(
            ref=ref,
            document=None,
            hash=None,
            files=len(skill.files),
            code=error.code,
            reason=_reason(error),
        )
    return PlannedItem(ref=ref, document=item.document, hash=item.hash, files=len(skill.files))


def _reason(error: ItemRefused) -> str | None:
    """The refusal's reason, with the pointer when it has one (`skill_name at /files/SKILL.md`)."""
    pointer = error.detail.get("pointer")
    if error.reason and pointer:
        return f"{error.reason} at {pointer}"
    return error.reason


def item_request_id(request_id: str, ref: str) -> str:
    """One request id per item, the same on every repeat: the caller's id and 12 hexadecimal digits
    of the ref's hash, kept within the request id's grammar and 128 characters (finding 5).

    The audit row is keyed by (tenant, operation, request id), so eleven items put under one id
    would keep one audit row and lose ten.
    """
    suffix = "." + sha256(ref.encode()).hexdigest()[:_REF_DIGITS]
    if len(request_id) + len(suffix) <= MAX_REQUEST_ID:
        return request_id + suffix
    return sha256(request_id.encode()).hexdigest()[:_LONG_ID_DIGITS] + suffix
