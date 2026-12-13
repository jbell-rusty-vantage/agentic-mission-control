"""catalog_import: copy a configured source's skills into the catalog as pinned versions."""

from collections.abc import Sequence
from dataclasses import replace

from mission_control.application.catalog.catalog_surface import (
    ImportLine,
    ImportOutcome,
    ImportReply,
    ImportRequest,
)
from mission_control.application.catalog.items import ItemStore
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.application.ports.import_source_port import (
    ImportSourcePort,
    SourceOffer,
    SourceUnreadable,
)
from mission_control.domain.catalog.catalog_items import ItemRefused
from mission_control.domain.catalog.import_plan import (
    OfferedSkill,
    PlannedItem,
    item_request_id,
    plan_skills,
)
from mission_control.domain.surface.edge_types import CallContext


class CatalogImport:
    """Copy a configured source's skills into the catalog as pinned versions.

    Each item goes through ItemStore.put under its own request id, so each gets its own audit
    row. An agent's import is not admitted; a person admits each item (catalog_admit). A person's
    import is admitted, as a person's put is. An item holds the skill's files and `source` only,
    so an imported skill grants no operation, tool or server.

    Used by: CatalogHandlers.catalog_import.
    Calls: ImportSourcePort, plan_skills, ItemStore.put.
    """

    def __init__(self, items: ItemStore, sources: ImportSourcePort, production: bool) -> None:
        self.items = items
        self.sources = sources
        self.production = production

    async def import_source(self, call: CallContext, request: ImportRequest) -> ImportReply:
        """Plan the source's skills and, unless it is a dry run, put each one.

        Args:
            call: Verified caller and tenant.
            request: The source's name, the skill ids to keep (every one when empty), dry_run.

        Returns:
            One line per item and the counts.

        Raises:
            CatalogRefused: IMPORT_SOURCE_UNKNOWN for a source not configured, or one whose files
                cannot be read now.
        """
        offer = await self._offer(request.source)
        planned = plan_skills(_kept(offer.skills, request.items), offer.collection, self.production)
        if request.dry_run:
            lines = [_planned_line(plan) for plan in planned]
            generation = None
        else:
            lines, generation = await self._put_each(call, planned)
        lines += _not_offered(offer.skills, request.items)
        return ImportReply(
            source=offer.name,
            format=offer.format,
            collection=offer.collection,
            dry_run=request.dry_run,
            admitted=call.actor_chain[-1].kind == "person",
            lines=tuple(lines),
            would_put=sum(line.outcome == "would_put" for line in lines),
            put=sum(line.outcome == "put" for line in lines),
            unchanged=sum(line.outcome == "unchanged" for line in lines),
            refused=sum(line.outcome == "refused" for line in lines),
            generation=generation,
        )

    async def _offer(self, name: str) -> SourceOffer:
        """The source's offer, or IMPORT_SOURCE_UNKNOWN naming the configured sources."""
        try:
            offer = await self.sources.offer(name)
        except SourceUnreadable as error:
            raise CatalogRefused(
                "IMPORT_SOURCE_UNKNOWN", "unreadable", {"source": name, "explain": error.why}
            ) from error
        if offer is None:
            configured = ", ".join(self.sources.names()) or "none"
            raise CatalogRefused(
                "IMPORT_SOURCE_UNKNOWN",
                "not_configured",
                {"source": name, "explain": f"Configured sources: {configured}."},
            )
        return offer

    async def _put_each(
        self, call: CallContext, planned: Sequence[PlannedItem]
    ) -> tuple[list[ImportLine], str | None]:
        """Put each planned item under its own request id; a refusal is that item's line."""
        lines: list[ImportLine] = []
        generation = None
        for plan in planned:
            if plan.document is None:
                lines.append(_planned_line(plan))
                continue
            one = replace(call, request_id=item_request_id(call.request_id, plan.ref))
            try:
                result = await self.items.put(one, plan.document)
            except (CatalogRefused, ItemRefused) as error:
                lines.append(_line(plan, "refused", error.code, error.reason))
                continue
            generation = result.generation
            lines.append(_line(plan, "put" if result.created else "unchanged"))
        return lines, generation


def _kept(skills: Sequence[OfferedSkill], wanted: Sequence[str]) -> list[OfferedSkill]:
    """The offered skills the request keeps: every one, or those it names."""
    return [skill for skill in skills if not wanted or skill.id in wanted]


def _not_offered(skills: Sequence[OfferedSkill], wanted: Sequence[str]) -> list[ImportLine]:
    """A refused line ITEM_NOT_FOUND for each named id the source does not offer."""
    offered = {skill.id for skill in skills}
    return [
        ImportLine(
            ref=f"skill:{skill_id}",
            outcome="refused",
            hash=None,
            files=0,
            size=0,
            code="ITEM_NOT_FOUND",
            reason="the source offers no skill of this id",
        )
        for skill_id in dict.fromkeys(wanted)
        if skill_id not in offered
    ]


def _planned_line(plan: PlannedItem) -> ImportLine:
    """A planned item's line before any put: would be put, or refused by the plan."""
    if plan.document is None:
        return _line(plan, "refused", plan.code, plan.reason)
    return _line(plan, "would_put")


def _line(
    plan: PlannedItem,
    outcome: ImportOutcome,
    code: str | None = None,
    reason: str | None = None,
) -> ImportLine:
    return ImportLine(
        ref=plan.ref,
        outcome=outcome,
        hash=plan.hash,
        files=plan.files,
        size=len(plan.document) if plan.document is not None else 0,
        code=code,
        reason=reason,
    )
