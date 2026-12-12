"""The one refusal shape, the open item and the warning (03, 5.9), and how the compiler gathers
them.

A pure part, a registered check or `judge_cell` gives a `DraftFinding` (7.4). `Findings` keeps each
with the pass that found it, the list it belongs to and what it is about (a stage's address or a
binding's pointer, for a merged `what`); `Findings.complete` merges the findings that share a code,
a reason and a pointer, orders them by pass and then by the manifest's order, and completes each
from the code's registry entry with `see`, `kind`, `retry_safe` and the fingerprint (A1; 7.3,
invariants 10 and 11).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from mission_control.domain.engine.canonical_json import (
    Hash,
    encode_value,
    hash_canonical,
    write_canonical,
)
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.json_value import JsonValue

FailureKind = Literal["passing", "fixable", "needs_person"]
FindingList = Literal["refusal", "open_item", "warning"]
# A draft check's outcome: a refusal refuses it, else an open item leaves it open.
Outcome = Literal["passed", "refused", "open"]


@dataclass(frozen=True)
class Edit:
    op: Literal["replace", "add", "remove"]  # as 5.9 writes it; the canon lacks the set (R-00-10)
    pointer: JsonPointer
    value: JsonValue = None  # left out for `remove`


@dataclass(frozen=True)
class Remedy:
    text: str
    edit: Edit | None = None


@dataclass(frozen=True)
class Refusal:
    code: str
    reason: str | None
    where: JsonPointer
    what: str
    why: str
    retry_safe: bool
    remedy: Remedy
    see: str
    kind: FailureKind
    fingerprint: Hash
    detail_ref: Hash | None = None


@dataclass(frozen=True)
class OpenItem:
    code: str
    where: JsonPointer
    what: str
    remedy: Remedy


@dataclass(frozen=True)
class Warning:  # noqa: A001 (5.9's name)
    code: str
    reason: str | None
    where: JsonPointer
    what: str
    why: str
    remedy: Remedy
    see: str


@dataclass(frozen=True)
class DraftFinding:  # what a check returns; the compiler completes it (7.4)
    code: str
    reason: str | None
    where: JsonPointer
    what: str
    why: str
    remedy: Remedy


def make_draft(
    code: str,
    reason: str | None,
    where: str,
    what: str,
    why: str,
    text: str,
    edit: Edit | None = None,
) -> DraftFinding:
    """A draft finding from its texts, the remedy's text and edit given apart."""
    return DraftFinding(code, reason, JsonPointer(where), what, why, Remedy(text, edit))


def encode_remedy(remedy: Remedy) -> dict[str, object]:
    """A remedy in its canonical form: an edit's `value` is left out for `remove` (5.9)."""
    if remedy.edit is None:
        return {"text": remedy.text, "edit": None}
    edit: dict[str, object] = {"op": remedy.edit.op, "pointer": remedy.edit.pointer}
    if remedy.edit.op != "remove":
        edit["value"] = encode_value(remedy.edit.value)
    return {"text": remedy.text, "edit": edit}


def write_detail(refusal: Refusal) -> bytes:
    """The refusal's detail: exactly its other fields, in canonical form (5.9), which `DraftCheck`
    puts in Blob custody and whose hash is `detail_ref`."""
    detail = {
        "code": refusal.code,
        "reason": refusal.reason,
        "where": refusal.where,
        "what": refusal.what,
        "why": refusal.why,
        "retry_safe": refusal.retry_safe,
        "remedy": encode_remedy(refusal.remedy),
        "see": refusal.see,
        "kind": refusal.kind,
        "fingerprint": refusal.fingerprint,
    }
    return write_canonical(detail)


def make_fingerprint(code: str, reason: str | None, where: str, document: Hash) -> Hash:
    """The hash of `{"code", "document", "reason", "where"}` (5.9)."""
    return hash_canonical({"code": code, "document": document, "reason": reason, "where": where})


@dataclass(frozen=True)
class KeptFinding:
    """A draft finding as the compiler keeps it until the end of the compile."""

    draft: DraftFinding
    list: FindingList
    step: int  # the pass of A1 that found it
    subject: str  # the stage's address, or a binding's pointer: what a merged `what` lists
    order: tuple[int, ...] = ()  # the manifest's order of `where`


@dataclass(frozen=True)
class CodeTerms:
    """What completing a refusal reads of its code's registry entry."""

    kind: FailureKind
    retry_safe: bool


@dataclass
class Findings:
    """The findings of one compile, in the order they were found."""

    items: list[KeptFinding] = field(default_factory=list)

    def add(
        self,
        draft: DraftFinding,
        *,
        step: int,
        subject: str = "",
        as_list: FindingList = "refusal",
    ) -> None:
        self.items.append(KeptFinding(draft, as_list, step, subject))

    def complete(
        self,
        document: Hash,
        terms: Callable[[str], CodeTerms],
        order: Callable[[str], tuple[int, ...]],
        locked: bool,
    ) -> tuple[list[Refusal], list[OpenItem], list[Warning]]:
        """Merge, order and complete every finding. In `locked` mode an open item is the refusal
        INCOMPLETE, whose reason is the open item's code in lower case (A1)."""
        found = [replace(f, order=order(f.draft.where)) for f in self.items]
        if locked:
            found = [_as_incomplete(f) for f in found]
        found.sort(key=lambda f: (f.step, f.order))
        merged = _merge(found)
        refusals: list[Refusal] = []
        open_items: list[OpenItem] = []
        warnings: list[Warning] = []
        for f in merged:
            d = f.draft
            if f.list == "open_item":
                open_items.append(OpenItem(d.code, d.where, d.what, d.remedy))
                continue
            see = f"refusal:{d.code}"
            if f.list == "warning":
                warnings.append(Warning(d.code, d.reason, d.where, d.what, d.why, d.remedy, see))
                continue
            entry = terms(d.code)
            refusals.append(
                Refusal(
                    code=d.code,
                    reason=d.reason,
                    where=d.where,
                    what=d.what,
                    why=d.why,
                    retry_safe=entry.retry_safe,
                    remedy=d.remedy,
                    see=see,
                    kind=entry.kind,
                    fingerprint=make_fingerprint(d.code, d.reason, d.where, document),
                )
            )
        return refusals, open_items, warnings


def _as_incomplete(f: KeptFinding) -> KeptFinding:
    if f.list != "open_item":
        return f
    d = f.draft
    why = "In `locked` mode nothing may be left open."
    draft = DraftFinding("INCOMPLETE", d.code.lower(), d.where, d.what, why, d.remedy)
    return replace(f, draft=draft, list="refusal")


def _merge(found: Sequence[KeptFinding]) -> list[KeptFinding]:
    """Findings that share a list, a code, a reason and a pointer are one: the first finding's
    `what`, then ` Also: ` and the other subjects in the manifest's order, and a full stop; the
    edit is theirs when every merged finding has the same edit (A1)."""
    groups: dict[tuple[str, str, str | None, str], list[KeptFinding]] = {}
    for f in found:
        key = (f.list, f.draft.code, f.draft.reason, f.draft.where)
        groups.setdefault(key, []).append(f)
    out: list[KeptFinding] = []
    for group in groups.values():
        first = group[0]
        others: list[str] = []
        for f in group[1:]:
            if f.subject and f.subject != first.subject and f.subject not in others:
                others.append(f.subject)
        what = first.draft.what
        if others:
            what = f"{what} Also: {', '.join(others)}."
        edit = first.draft.remedy.edit
        if any(f.draft.remedy.edit != edit for f in group):  # by value: no one edit fits all
            edit = None
        remedy = Remedy(first.draft.remedy.text, edit)
        out.append(replace(first, draft=replace(first.draft, what=what, remedy=remedy)))
    out.sort(key=lambda f: (f.step, f.order))
    return out
