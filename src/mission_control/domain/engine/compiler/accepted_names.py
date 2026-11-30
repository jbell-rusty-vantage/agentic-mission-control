"""The names compile accepts, read by one set of rules for every caller (03, A2 steps 1 to 7): a
draft compile, `fit` and `check_stage_cells`, and a stage's transfer profile, which compile and
`fit` must read alike (R-03-30; 7.4, "can never disagree"). Pure."""

from __future__ import annotations

from mission_control.domain.engine.compiler.compile_types import (
    CatalogItem,
    CompileWorld,
    LayerValues,
    TransferProfile,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref
from mission_control.domain.engine.compiler.typed_views import view_transfer_profile


def find_item(world: CompileWorld | None, written: Ref) -> CatalogItem | None:
    """The item a ref as written names in the world, by the catalog or by the lock; no finding."""
    if world is None:
        return None
    if world.lock is not None:
        entry = world.lock.entries.get(written)
        return None if entry is None else world.items.get(entry.hash)
    if world.catalog is None:
        return None
    exact = world.catalog.resolved.get(written)
    return None if exact is None else world.catalog.items.get(exact)


def write_subject(written: Ref, outer: Ref) -> str:
    return f"`{written}`" if written == outer else f"`{outer}` names `{written}`, and `{written}`"


def draft_refusal(
    world: CompileWorld, written: Ref, where: JsonPointer, outer: Ref
) -> DraftFinding | None:
    """A2 steps 3 to 7 in `draft` mode: the refusal of a name, or None when it may be used."""
    assert world.catalog is not None
    exact = world.catalog.resolved.get(written)
    subject = write_subject(written, outer)
    if exact is None:
        what = f"{subject} names nothing in this tenant's catalog."
        why = "A name resolves against this tenant's catalog only."
        return DraftFinding(
            "NAME_NOT_FOUND", None, where, what, why, Remedy("Find the item and write its ref.")
        )
    item = world.catalog.items[exact]
    if not item.admitted:
        what = f"{subject} resolves to `{exact}`, an outside candidate that is not admitted."
        why = "A candidate has no ref that a manifest accepts. It is never runnable."
        return DraftFinding(
            "NAME_NOT_ADMITTED",
            "candidate",
            where,
            what,
            why,
            Remedy("Admit the item first, or name another."),
        )
    if not item.runnable:
        what = f"{subject} resolves to `{exact}`, an item marked not runnable."
        why = "The item is marked not runnable."
        return DraftFinding(
            "NAME_NOT_ADMITTED",
            "not_runnable",
            where,
            what,
            why,
            Remedy("Admit the item first, or name another."),
        )
    if item.state != "active":
        what = f"{subject} resolves to `{exact}`, which is {item.state}."
        why = (
            "A retired item is not named by new drafts, schedules or `call` stages."
            if item.state == "retired"
            else "A revoked item is refused everywhere."
        )
        return DraftFinding(
            "NAME_RETIRED", item.state, where, what, why, Remedy("Name an active version.")
        )
    if not item.granted:
        what = (
            f"{subject} resolves to `{exact}`, on which the workflow's owner `{world.owner}` "
            "holds no grant."
        )
        why = "A catalog item is used only where a grant row allows it."
        return DraftFinding(
            "NAME_NOT_GRANTED",
            None,
            where,
            what,
            why,
            Remedy("Ask for a grant, or name another item."),
        )
    return None


def find_accepted_item(world: CompileWorld | None, written: Ref) -> CatalogItem | None:
    """The item compile accepts for a ref as written, with no finding: in `locked` mode the body
    the lock names; in `draft` mode the catalog's item when `draft_refusal` refuses nothing
    (A2 steps 1 to 7); none in `validate`, which reads no world."""
    if world is None:
        return None
    if world.lock is None and (
        world.catalog is None or draft_refusal(world, written, JsonPointer(""), written)
    ):
        return None
    return find_item(world, written)


def read_stage_transfer_profile(
    values: LayerValues, world: CompileWorld | None
) -> TransferProfile | None:
    """The transfer profile a stage's (or the workflow's) effective values give, when compile
    accepts its name; none when no layer gives one or a `NAME_*` code refused it (A4 step 6)."""
    value = values.values.get("transfer.profile")
    if value is None:
        return None
    return view_transfer_profile(find_accepted_item(world, Ref(str(value.value))))
