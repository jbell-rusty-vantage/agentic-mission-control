"""Cut a compose reply's two parts to the advertised character limit for workflow authoring.

WorkflowComposer calls fit_validate_result on offline validation's findings, then fit_check_reply
on the recorded check. Each encodes its part to measure it and uses trim_until_fits to remove
optional content in order, with the same limits (`REPLY_CHARS`, `SUMMARY_LINE_CHARS`) and the same
pointer cut (`shortened_pointer`).

Validation's part was returned uncut until U17 (66,093 characters for a manifest with a
9,000-character stage key, 2026-12-12). Validation keeps nothing in custody, so a refusal cut
there is read whole with `workflow_validate`, which returns every finding uncut; the composer says
so in its `next` lines.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from mission_control.application.bounded_reply import TrimStep, trim_until_fits
from mission_control.application.workflow.draft_compiler import CheckResult, Document
from mission_control.application.workflow.workflow_surface import CheckReply
from mission_control.domain.engine.canonical_json import encode_value
from mission_control.domain.engine.compiler.compile_types import (
    Lock,
    SourceLocation,
    ValidateResult,
)
from mission_control.domain.engine.compiler.findings import (
    OpenItem,
    Refusal,
    Remedy,
    write_detail,
)
from mission_control.domain.engine.compiler.findings import Warning as CompileWarning
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.surface.edge_types import JsonValue

REPLY_CHARS = 8000  # 03 §14.2: a check reply must fit an agent's context without paging.
REFUSALS_IN_FULL = 3  # Keep full detail and suggested edits for the first three refusals.
REFUSALS_SHORT = 10  # Show ten more refusal summaries and keep their full details in custody.
OPEN_ITEMS_SHOWN = 10  # Show up to ten unresolved questions before relying on the total.
WARNINGS_SHOWN = 5  # Warnings are advisory, so reserve space for higher-priority findings.
FORECAST_KEYS_SHOWN = 10  # The forecast fields provide a preview of the content in custody.
SUMMARY_LINE_CHARS = 300  # Fit a short line with the finding's code, reason and location.


class ReplyCannotFit(ValueError):
    """The fixed fields alone exceed the check reply character limit."""


def shortened_pointer(where: str) -> str:
    """A pointer cut to a summary line at a segment boundary; a short one is returned whole.

    Used for the check's first refusal and for each oversized validation refusal.
    """
    if len(where) <= SUMMARY_LINE_CHARS:
        return where
    # Keep the segments that end within the limit.
    return where[: SUMMARY_LINE_CHARS + 1].rsplit("/", 1)[0]


@dataclass
class _CheckDraft:
    """Hold the visible findings and recompute omissions after each cut."""

    result: CheckResult
    locations: Mapping[str, SourceLocation]
    counts: dict[str, int]
    refusals: list[Document]
    open_items: list[Document]
    warnings: list[Document]
    forecast: dict[str, JsonValue] | None
    lock: dict[str, JsonValue] | None
    summarized_first: bool = False

    def reply(self) -> CheckReply:
        """Build the visible reply with a one-digit placeholder for its size."""
        result = self.result
        omitted = {
            "refusals": self.counts["refusals"] - len(self.refusals),
            "open_items": self.counts["open_items"] - len(self.open_items),
            "warnings": self.counts["warnings"] - len(self.warnings),
            "lock_entries": self.counts["lock_entries"]
            - int(self.lock is not None and self.lock["first"] is not None),
            "forecast": max(0, len(result.forecast or {}) - len(self.forecast or {})),
        }
        if self.summarized_first:
            omitted["oversized_refusal_fields"] = 1
        return CheckReply(
            check_result=result.check_result,
            outcome=result.outcome,
            workflow_id=result.workflow_id,
            manifest_hash=result.manifest_hash,
            read_at=result.read_at,
            counts=self.counts,
            refusals=tuple(self.refusals),
            open_items=tuple(self.open_items),
            warnings=tuple(self.warnings),
            forecast=self.forecast,
            forecast_hash=result.forecast_hash,
            lock=self.lock,
            omitted=omitted,
            characters=0,
        )

    def remove_forecast_key(self) -> None:
        """Drop the last visible forecast key."""
        assert self.forecast
        self.forecast.popitem()

    def remove_warning(self) -> None:
        """Drop the last visible warning."""
        self.warnings.pop()

    def remove_open_item(self) -> None:
        """Drop the last visible open item."""
        self.open_items.pop()

    def remove_refusal(self) -> None:
        """Drop the last visible refusal."""
        self.refusals.pop()

    def summarize_first_refusal(self) -> None:
        """Keep the first refusal's citation and omit its potentially oversized edit."""
        first = self.result.refusals[0]
        self.refusals[0] = _with_manifest_line(
            self.locations,
            {
                "where": shortened_pointer(str(first.where)),
                "remedy": {
                    "text": "Read the complete refusal and edit using detail_ref.",
                    "edit": None,
                },
                "code": first.code,
                "reason": first.reason,
                "kind": first.kind,
                "retry_safe": first.retry_safe,
                "see": first.see,
                "fingerprint": first.fingerprint,
                "detail_ref": first.detail_ref,
                "what": first.what[:SUMMARY_LINE_CHARS],
                "why": "The full refusal and suggested edit are stored in detail_ref.",
            },
            str(first.where),
        )
        self.summarized_first = True

    def remove_lock_sample(self) -> None:
        """Drop the lock entry while preserving the lock's hash and count."""
        assert self.lock is not None
        self.lock["first"] = None


# Cut the forecast preview first and keep the first refusal visible for the author to fix.
TRIM_STEPS: tuple[TrimStep[_CheckDraft], ...] = (
    TrimStep(
        "drop one forecast key", lambda draft: bool(draft.forecast), _CheckDraft.remove_forecast_key
    ),
    TrimStep("drop one warning", lambda draft: bool(draft.warnings), _CheckDraft.remove_warning),
    TrimStep(
        "drop one open item", lambda draft: bool(draft.open_items), _CheckDraft.remove_open_item
    ),
    TrimStep(
        "drop one extra refusal", lambda draft: len(draft.refusals) > 1, _CheckDraft.remove_refusal
    ),
    TrimStep(
        "summarize the first refusal",
        lambda draft: bool(draft.refusals) and not draft.summarized_first,
        _CheckDraft.summarize_first_refusal,
    ),
    TrimStep(
        "drop the lock sample",
        lambda draft: draft.lock is not None and draft.lock["first"] is not None,
        _CheckDraft.remove_lock_sample,
    ),
)


def fit_check_reply(result: CheckResult) -> CheckReply:
    """Cut a recorded check to REPLY_CHARS, dropping the least useful parts first.

    Each finding carries the 1-based line and column of its pointer in the manifest, with
    exact=False when its location belongs to an ancestor.

    Args:
        result: The full recorded check with findings and locations.

    Returns:
        The bounded check reply, including its character count and omissions.

    Raises:
        ReplyCannotFit: The fixed fields alone exceed the bound.
    """
    draft = _first_draft(result)
    if not trim_until_fits(draft, _measure, REPLY_CHARS, TRIM_STEPS):
        raise ReplyCannotFit("fixed-size check result metadata exceeds the reply bound")
    reply = draft.reply()
    return replace(reply, characters=_reply_characters(reply))


def _measure(draft: _CheckDraft) -> int:
    return _reply_characters(draft.reply())


def _reply_characters(reply: CheckReply) -> int:
    """Include the digits of the size, accounting for a possible increase in digit count."""
    size = len(json.dumps(encode_value(reply), ensure_ascii=False)) - 1
    first_guess = size + len(str(size))
    return size + len(str(first_guess))


def _first_draft(result: CheckResult) -> _CheckDraft:
    """Select the initial visible findings, lock and forecast before measuring the reply."""
    locations = {str(location.pointer): location for location in result.locations}
    refusals: list[Document] = []
    for refusal in result.refusals[:REFUSALS_IN_FULL]:
        detail = json.loads(write_detail(refusal))
        refusals.append(
            _with_manifest_line(
                locations, {**detail, "detail_ref": refusal.detail_ref}, refusal.where
            )
        )
    refusals.extend(
        _short_refusal(locations, refusal)
        for refusal in result.refusals[REFUSALS_IN_FULL : REFUSALS_IN_FULL + REFUSALS_SHORT]
    )
    open_items = [
        _short_open_item(locations, item) for item in result.open_items[:OPEN_ITEMS_SHOWN]
    ]
    warnings = [_short_warning(locations, warning) for warning in result.warnings[:WARNINGS_SHOWN]]
    lock_count = len(result.lock.entries) if result.lock else 0
    lock = _lock_sample(result.lock, lock_count)
    counts = {
        "refusals": len(result.refusals),
        "open_items": len(result.open_items),
        "warnings": len(result.warnings),
        "lock_entries": lock_count,
    }
    forecast = (
        dict(list(result.forecast.items())[:FORECAST_KEYS_SHOWN])
        if result.forecast is not None
        else None
    )
    return _CheckDraft(
        result=result,
        locations=locations,
        counts=counts,
        refusals=refusals,
        open_items=open_items,
        warnings=warnings,
        forecast=forecast,
        lock=lock,
    )


def _with_manifest_line(
    locations: Mapping[str, SourceLocation], document: dict[str, JsonValue], where: str
) -> dict[str, JsonValue]:
    location = locations.get(where)
    if location is None:
        return document
    document = {**document, "line": location.line, "column": location.column}
    return document if location.exact else {**document, "exact": False}


def _short_refusal(locations: Mapping[str, SourceLocation], refusal: Refusal) -> Document:
    return _shorten_line(
        _with_manifest_line(
            locations,
            {
                "code": refusal.code,
                "reason": refusal.reason,
                "where": refusal.where,
                "see": refusal.see,
            },
            refusal.where,
        )
    )


def _short_open_item(locations: Mapping[str, SourceLocation], item: OpenItem) -> Document:
    return _shorten_line(
        _with_manifest_line(
            locations, {"code": item.code, "where": item.where, "what": item.what}, item.where
        )
    )


def _short_warning(locations: Mapping[str, SourceLocation], warning: CompileWarning) -> Document:
    return _shorten_line(
        _with_manifest_line(
            locations,
            {
                "code": warning.code,
                "reason": warning.reason,
                "where": warning.where,
                "remedy": warning.remedy.text,
            },
            warning.where,
        )
    )


def _shorten_line(fields: dict[str, JsonValue]) -> Document:
    """Keep each summary line within its allocation in the reply."""
    while len(json.dumps(fields, ensure_ascii=False)) > SUMMARY_LINE_CHARS:
        key = max(fields, key=lambda key: len(str(fields[key])))
        value = str(fields[key])
        excess = len(json.dumps(fields, ensure_ascii=False)) - SUMMARY_LINE_CHARS
        fields[key] = value[: max(0, len(value) - excess - 1)] + "…"
    return fields


def _lock_sample(lock: Lock | None, count: int) -> dict[str, JsonValue] | None:
    if lock is None:
        return None
    entry = next(iter(lock.entries.values()), None)
    return {
        "hash": lock.hash,
        "count": count,
        "first": {"written": entry.written, "exact": entry.exact} if entry else None,
    }


# ------------------------------------------------------------- offline validation

CUT_WHY = "The refusal was cut to fit the reply; workflow_validate returns it whole."
CUT_REMEDY = "Read the whole refusal with workflow_validate, then edit the manifest where it says."


@dataclass(frozen=True)
class FittedValidation:
    """Validation's findings within the limit, and how many of them were cut or left out."""

    result: ValidateResult
    cut: int


@dataclass
class _ValidateDraft:
    """The visible findings, each beside the pointer its source location is filed under."""

    result: ValidateResult
    refusals: list[tuple[str, Refusal]]
    open_items: list[tuple[str, OpenItem]]
    shortened: set[int] = field(default_factory=set)

    def reply(self) -> ValidateResult:
        """The visible findings, with the source locations of those shown, under their pointers."""
        shown_at = {original: shown.where for original, shown in self.refusals}
        shown_at.update({original: shown.where for original, shown in self.open_items})
        return replace(
            self.result,
            refusals=tuple(shown for _, shown in self.refusals),
            open_items=tuple(shown for _, shown in self.open_items),
            locations=tuple(
                replace(location, pointer=shown_at[location.pointer])
                for location in self.result.locations
                if location.pointer in shown_at
            ),
        )

    def oversized(self) -> int | None:
        """The place of the first visible refusal with a field over a summary line, if any."""
        return next(
            (
                place
                for place, (_, refusal) in enumerate(self.refusals)
                if place not in self.shortened and _is_oversized(refusal)
            ),
            None,
        )

    def shorten_refusal(self) -> None:
        """Cut the first oversized refusal's fields to a summary line and drop its edit."""
        place = self.oversized()
        assert place is not None
        original, refusal = self.refusals[place]
        self.refusals[place] = (
            original,
            replace(
                refusal,
                where=JsonPointer(shortened_pointer(refusal.where)),
                what=refusal.what[:SUMMARY_LINE_CHARS],
                why=CUT_WHY,
                remedy=Remedy(text=CUT_REMEDY),
            ),
        )
        self.shortened.add(place)

    def remove_open_item(self) -> None:
        """Drop the last visible open item."""
        self.open_items.pop()

    def remove_refusal(self) -> None:
        """Drop the last visible refusal."""
        self.refusals.pop()
        self.shortened.discard(len(self.refusals))


def _is_oversized(refusal: Refusal) -> bool:
    """True when one of the refusal's free-text fields, or its edit, exceeds a summary line."""
    texts = (refusal.where, refusal.what, refusal.why, refusal.remedy.text)
    edit = json.dumps(encode_value(refusal.remedy.edit), ensure_ascii=False)
    return any(len(text) > SUMMARY_LINE_CHARS for text in (*texts, edit))


# Shorten oversized refusals first, so every finding stays named; then drop open items, then
# refusals from the end, always keeping the first.
VALIDATE_TRIM_STEPS: tuple[TrimStep[_ValidateDraft], ...] = (
    TrimStep(
        "shorten an oversized refusal",
        lambda draft: draft.oversized() is not None,
        _ValidateDraft.shorten_refusal,
    ),
    TrimStep(
        "drop one open item", lambda draft: bool(draft.open_items), _ValidateDraft.remove_open_item
    ),
    TrimStep(
        "drop one extra refusal",
        lambda draft: len(draft.refusals) > 1,
        _ValidateDraft.remove_refusal,
    ),
)


def fit_validate_result(result: ValidateResult) -> FittedValidation:
    """Cut validation's findings to REPLY_CHARS, shortening before dropping.

    Args:
        result: Offline validation's whole findings, with their source locations.

    Returns:
        The findings within the limit, as far as cutting can take them (the first refusal and
        the fields every reply has always stay), and how many findings were shortened or left out.
    """
    draft = _ValidateDraft(
        result=result,
        refusals=[(refusal.where, refusal) for refusal in result.refusals],
        open_items=[(item.where, item) for item in result.open_items],
    )
    trim_until_fits(draft, _measure_validation, REPLY_CHARS, VALIDATE_TRIM_STEPS)
    shown = len(draft.refusals) + len(draft.open_items)
    left_out = len(result.refusals) + len(result.open_items) - shown
    return FittedValidation(draft.reply(), cut=left_out + len(draft.shortened))


def _measure_validation(draft: _ValidateDraft) -> int:
    return len(json.dumps(encode_value(draft.reply()), ensure_ascii=False))
