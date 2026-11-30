"""Pass 7, `names_and_lock` (03, A2): every name the document writes, and every name reached through
an item it names, resolved once, against the catalog in `draft` mode or the lock in `locked` mode.

The names the base schema holds: an output contract's `profile`, `schema` and each check's `use`;
`transfer.profile`; `environment.provider` and `environment.model`; a workflow input's `schema`. A
contract profile names its `schema` and each check's `use`. What a moving name resolves to is the
Catalog's ordering: the compiler reads `resolved` and orders nothing.
"""

from __future__ import annotations

from collections.abc import Sequence

from mission_control.domain.engine.compiler.compile_state import Compilation, LockBodyMissing
from mission_control.domain.engine.compiler.compile_types import (
    CatalogItem,
    CompileWorld,
    LockEntry,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Edit, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref


def named_refs(state: Compilation) -> list[tuple[Ref, JsonPointer]]:
    """Every ref the document writes, with the pointer of the field that holds it, in the
    manifest's order."""
    named: list[tuple[Ref, JsonPointer]] = []
    if state.manifest is not None:
        workflow = state.manifest.workflow
        for given in workflow.inputs:
            if given.schema is not None:
                named.append((given.schema, join("/workflow/inputs", given.name, "schema")))
        environment = workflow.environment
        if environment is not None:
            for field in ("provider", "model"):
                value = getattr(environment, field)
                if value is not None:
                    named.append((value, join("/workflow/environment", field)))
        if workflow.transfer is not None and workflow.transfer.profile is not None:
            named.append((workflow.transfer.profile, JsonPointer("/workflow/transfer/profile")))
    for stage in state.stages:
        decl = stage.decl
        if decl.environment is not None:
            for field in ("provider", "model"):
                value = getattr(decl.environment, field)
                if value is not None:
                    named.append((value, join(stage.where, "environment", field)))
        for output in decl.outputs:
            base = join(stage.where, "outputs", output.name)
            if output.profile is not None:
                named.append((output.profile, join(base, "profile")))
            if output.schema is not None:
                named.append((output.schema, join(base, "schema")))
            for i, check in enumerate(output.checks or ()):
                named.append((check.use, join(base, "checks", i, "use")))
    named.sort(key=lambda pair: state.order(pair[1]))
    return named


def refs_named_by(item: CatalogItem) -> list[Ref]:
    """The refs an item names, read through its typed view (7.6): a contract profile names its
    `schema` and each check's `use`."""
    if not str(item.ref).startswith("contract_profile:"):
        return []
    fields = item.body.get("fields")
    if not isinstance(fields, dict):
        return []
    refs: list[Ref] = []
    if isinstance(fields.get("schema"), str):
        refs.append(Ref(fields["schema"]))
    for check in fields.get("checks") or ():
        if isinstance(check, dict) and isinstance(check.get("use"), str):
            refs.append(Ref(check["use"]))
    return refs


def item_of(world: CompileWorld | None, written: Ref) -> CatalogItem | None:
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


def reached_refs(state: Compilation, written: Sequence[Ref]) -> list[Ref]:
    """Every ref reached through the items the world already holds for `written`, until none is
    new."""
    out: list[Ref] = []
    queue = list(written)
    seen = set(queue)
    while queue:
        item = item_of(state.world, queue.pop(0))
        for ref in refs_named_by(item) if item is not None else ():
            if ref not in seen:
                seen.add(ref)
                out.append(ref)
                queue.append(ref)
    return out


def _named(written: Ref, outer: Ref) -> str:
    return f"`{written}`" if written == outer else f"`{outer}` names `{written}`, and `{written}`"


def draft_refusal(
    world: CompileWorld, written: Ref, where: JsonPointer, outer: Ref
) -> DraftFinding | None:
    """A2 steps 3 to 7 in `draft` mode: the refusal of a name, or None when it may be used."""
    assert world.catalog is not None
    exact = world.catalog.resolved.get(written)
    subject = _named(written, outer)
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


def _not_in_lock(state: Compilation, written: Ref, where: JsonPointer, outer: Ref) -> DraftFinding:
    assert state.world is not None and state.world.lock is not None
    fragment = state.host is not None
    noun = "graph" if fragment else "manifest"
    what = f"The {noun} names {_named(written, outer)}. The lock holds no entry written that way."
    if fragment:
        why = (
            "A graph compiled at run time is compiled against the sealed lock only, and may name "
            "nothing the lock does not hold."
        )
    else:
        why = (
            "A manifest compiled in `locked` mode takes every name from its lock only, and may "
            "name nothing the lock does not hold."
        )
    kind_and_id = str(written).split("@", 1)[0]
    same = [w for w in state.world.lock.entries if str(w).split("@", 1)[0] == kind_and_id]
    if fragment and len(same) == 1 and written == outer:
        text = f"Name `{same[0]}`, the entry the lock holds for this item."
        return DraftFinding(
            "NAME_NOT_IN_LOCK",
            None,
            where,
            what,
            why,
            Remedy(text, Edit("replace", where, same[0])),
        )
    text = "Check the manifest again: a new draft check makes a new lock."
    if fragment:
        text = "Name an entry the lock holds."
    return DraftFinding("NAME_NOT_IN_LOCK", None, where, what, why, Remedy(text))


def resolve_names(state: Compilation) -> None:
    """A2, steps 1 to 9 (step 10, a `call` stage's callees, waits on 12's fragment)."""
    world = state.world
    if world is None:
        return
    queue = [(ref, where, ref) for ref, where in named_refs(state)]
    refused: set[Ref] = set()
    while queue:
        written, where, outer = queue.pop(0)
        if written in state.entries:
            continue
        if written in refused:
            finding = (
                _not_in_lock(state, written, where, outer)
                if state.mode == "locked"
                else draft_refusal(world, written, where, outer)
            )
            if finding is not None:
                state.add(finding, step=7)
            continue
        if state.mode == "locked":
            assert world.lock is not None
            entry = world.lock.entries.get(written)
            if entry is None:  # 1.
                state.add(_not_in_lock(state, written, where, outer), step=7)
                refused.add(written)
                continue
            if entry.hash not in world.items:  # 2. a defect, not a refusal
                raise LockBodyMissing(
                    f"the lock entry {entry.written} names a body the world lacks"
                )
            item = world.items[entry.hash]
        else:
            finding = draft_refusal(world, written, where, outer)  # 3. to 7.
            if finding is not None:
                state.add(finding, step=7)
                refused.add(written)
                continue
            assert world.catalog is not None
            exact = world.catalog.resolved[written]
            assert exact is not None
            item = world.catalog.items[exact]
            entry = LockEntry(written, exact, item.hash, item.tool_definitions, item.footprint)
        state.entries[written] = entry  # 8.
        state.items[written] = item
        queue += [(ref, where, outer) for ref in refs_named_by(item)]  # 9. the same pointer
    _mark_reached_refusals(state)


def _mark_reached_refusals(state: Compilation) -> None:
    """A name reached through an item that was refused leaves the outer item unusable: its output
    is not whole, though the outer name itself resolved (A2)."""
    for found in state.findings.items:
        if found.step == 7 and found.list == "refusal":
            where = found.draft.where
            if "/outputs/" in where:
                for index, stage in enumerate(state.stages):
                    prefix = stage.where + "/outputs/"
                    if where.startswith(prefix):
                        state.outputs_not_whole.add((index, where[len(prefix) :].split("/", 1)[0]))
