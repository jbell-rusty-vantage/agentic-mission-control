"""Cut the recorded check to the advertised character limit for workflow authoring.

WorkflowComposer calls fit_check_reply. The cutter encodes the reply to measure it and uses
trim_until_fits to remove optional content in order.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace

from mission_control.application.bounded_reply import TrimStep, trim_until_fits
from mission_control.application.workflow.draft_compiler import CheckResult, Document
from mission_control.application.workflow.workflow_surface import CheckReply
from mission_control.domain.engine.canonical_json import encode_value
from mission_control.domain.engine.compiler.compile_types import Lock, SourceLocation
from mission_control.domain.engine.compiler.findings import OpenItem, Refusal, write_detail
from mission_control.domain.engine.compiler.findings import Warning as CompileWarning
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
        where = str(first.where)
        if len(where) > SUMMARY_LINE_CHARS:
            # Keep a segment that ends exactly at the limit.
            where = where[: SUMMARY_LINE_CHARS + 1].rsplit("/", 1)[0]
        self.refusals[0] = _with_manifest_line(
            self.locations,
            {
                "where": where,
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
