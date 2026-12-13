"""Passes 2 to 6 of 03's A1: `expand`, `kinds`, `keys_and_scope`, `references` and `cycles`.

The binding sources are the closed list of 5.6, split at `.` (keys hold no `.`). The scope rule: a
stage may bind any output of a stage in its own container or in a container that encloses it,
except across a `subgraph` or a `call`, whose bodies see only their own declared inputs; a stage
outside a container binds that container's exports. A container's body is its own graph.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_state import (
    CLOSED_BODIES,
    Compilation,
    PlannedStage,
)
from mission_control.domain.engine.compiler.compile_types import Edge
from mission_control.domain.engine.compiler.edit_distance import nearest_one
from mission_control.domain.engine.compiler.findings import DraftFinding, Edit, make_draft
from mission_control.domain.engine.compiler.fragment_places import find_matches
from mission_control.domain.engine.compiler.manifest_pointer import join, make_pointer
from mission_control.domain.engine.compiler.manifest_types import (
    INPUTS_WORD,
    KINDS,
    ONE_WORD_SOURCES,
    SELECTOR_WORDS,
    JsonPointer,
    Ref,
    StageInputBinding,
)
from mission_control.domain.engine.compiler.refusal_texts import (
    FACT_UNIQUE_WHY,
    RENAME_TEXT,
    excerpt,
    write_fact_twice,
)


@dataclass(frozen=True)
class Source:
    """One binding source as written, where it is written, and what it names."""

    text: str
    where: JsonPointer
    form: str  # `input`, `output`, `selector`, `unknown`, `never_authored`
    stage: str = ""  # the producer's key, for an `output`
    rest: str = ""  # after the stage's key, or the input's name


def list_sources(stage: PlannedStage, binding: StageInputBinding) -> list[Source]:
    base = join(stage.where, "inputs", binding.name) if stage.expanded_from is None else stage.where
    written: list[tuple[str, JsonPointer]] = []
    if binding.from_ is not None:
        written.append((binding.from_, base if stage.expanded_from else join(base, "from")))
    written += [
        (t, base if stage.expanded_from else join(base, "from_any", i))
        for i, t in enumerate(binding.from_any)
    ]
    written += [
        (t, base if stage.expanded_from else join(base, "collect", i))
        for i, t in enumerate(binding.collect)
    ]
    return [_classify(text, where) for text, where in written]


def _classify(text: str, where: JsonPointer) -> Source:
    parts = text.split(".")
    if len(parts) == 1:
        form = "selector" if text in ONE_WORD_SOURCES else "unknown"
        return Source(text, where, form)
    if parts[0] == INPUTS_WORD and len(parts) == 2:
        return Source(text, where, "input", rest=parts[1])
    if parts[0] in SELECTOR_WORDS and len(parts) == 2:
        return Source(text, where, "selector", stage=parts[0], rest=parts[1])
    if len(parts) == 2 or (len(parts) == 3 and parts[1] in ("results", "history")):
        return Source(text, where, "output", stage=parts[0], rest=".".join(parts[1:]))
    return Source(text, where, "unknown")


def check_structure(state: Compilation) -> None:
    """Passes 2 to 6, for `compile`, `compile_fragment` and `validate` alike, each pass marking
    what it refuses as not whole before the next reads it."""
    state.mark_from_findings()
    expand_entries(state)  # 2
    check_kinds(state)  # 3
    check_keys_and_scope(state)  # 4
    check_references(state)  # 5
    check_cycles(state)  # 6
    state.mark_from_findings()


# --- 2 expand ------------------------------------------------------------------------------------


def expand_entries(state: Compilation) -> None:
    """For each entry a fragment owns that has an `expand`, the stages it returns join the
    container of that entry, each with `expanded_from` set. The document is not changed."""
    fragments = [f for f in state.registries.fragments() if f.expands]
    for fragment in fragments:
        assert fragment.expands is not None
        for found in find_matches(state, fragment.applies_to, fragment.expands):
            if not isinstance(found.value, dict):
                continue
            container = found.stage.container if found.stage is not None else ""
            decls = fragment.expand(found.value, found.where)
            state.add_expanded(decls, found.where, container)  # type: ignore[arg-type]


# --- 3 kinds -------------------------------------------------------------------------------------


def check_kinds(state: Compilation) -> None:
    registered = [entry.kind for entry in state.registries.kinds()]
    for stage in state.stages:
        kind = stage.decl.kind
        if not kind:
            stage.whole = False  # pass 1 named the missing key
            continue
        where = join(stage.where, "kind") if stage.expanded_from is None else stage.where
        entry = state.registries.kind(kind)
        if entry is None:
            near = nearest_one(kind, registered)
            edit = Edit("replace", where, near) if near is not None else None
            what = f"Stage `{stage.decl.key}` has the kind `{kind}`, which is not registered."
            why = (
                f"The kinds are a closed set of {len(KINDS)}, and all are registered: an agent "
                "cannot invent a kind."
            )
            text = f"Write one of the kinds: {', '.join(registered)}."
            state.add(make_draft("KIND_UNKNOWN", None, where, what, why, text, edit), step=3)
            stage.whole = False
        elif not entry.has_runtime:
            what = (
                f"Stage `{stage.decl.key}` has the kind `{kind}`, which this release of Mission "
                "Control cannot run."
            )
            why = "A kind with no runtime is refused at compile and never run as something else."
            text = (
                f"This release of Mission Control has no runtime for the kind `{kind}`; "
                "use another kind."
            )
            state.add(make_draft("KIND_NO_RUNTIME", None, where, what, why, text), step=3)
            stage.whole = False
        else:
            fragment = state.registries.fragment(kind)
            stage.opens_session = bool(fragment is not None and fragment.opens_session)


# --- 4 keys_and_scope ----------------------------------------------------------------------------


def _duplicates(names: Sequence[str]) -> dict[str, list[int]]:
    positions: dict[str, list[int]] = {}
    for i, name in enumerate(names):
        positions.setdefault(name, []).append(i)
    return {name: at for name, at in positions.items() if len(at) > 1}


def _key_duplicate(state: Compilation, reason: str, where: str, name: str, at: list[int]) -> None:
    shown = " and ".join(str(i) for i in at)
    what = f"Two entries share the name `{name}`: the entries at positions {shown}."
    why = "A key is one part of an address, so it is unique where it is written."
    if reason == "fact":
        why = FACT_UNIQUE_WHY
    state.add(make_draft("KEY_DUPLICATE", reason, where, what, why, RENAME_TEXT), step=4)


def _containers(state: Compilation) -> dict[str, list[PlannedStage]]:
    out: dict[str, list[PlannedStage]] = {}
    for stage in state.stages:
        if stage.expanded_from is None:
            out.setdefault(stage.container, []).append(stage)
    return out


def check_keys_and_scope(state: Compilation) -> None:
    for members in _containers(state).values():
        list_where = make_pointer(state.document, members[0].path[:-1])
        for key, at in _duplicates([s.decl.key for s in members]).items():
            _key_duplicate(state, "stage", list_where, key, at)
            for i in at:
                members[i].whole = False
    if state.manifest is not None:
        names = [i.name for i in state.manifest.workflow.inputs]
        for name, at in _duplicates(names).items():
            _key_duplicate(state, "input", "/workflow/inputs", name, at)
            state.inputs_not_whole.add(name)
    for stage in state.stages:
        decl = stage.decl
        if decl.kind == "map" and isinstance(rows := decl.kind_fields.get("over"), list):
            positions: dict[str, list[int]] = {}
            for index, row in enumerate(rows):
                if isinstance(row, dict) and isinstance(row.get("key"), str):
                    positions.setdefault(row["key"], []).append(index)
            for key, at in positions.items():
                if len(at) > 1:
                    _key_duplicate(state, "item", join(stage.where, "over"), key, at)
                    stage.whole = False
        if stage.expanded_from is None:
            _stage_duplicates(state, stage)
        allows = _allows(state, stage)
        for binding in decl.inputs:
            for source in list_sources(stage, binding):
                found = _source_finding(state, stage, source, allows)
                if found is not None:
                    state.add(found, step=4)
                    state.bindings_not_whole.add((stage.address, binding.name))


def _stage_duplicates(state: Compilation, stage: PlannedStage) -> None:
    decl = stage.decl
    for name, at in _duplicates([b.name for b in decl.inputs]).items():
        _key_duplicate(state, "binding", join(stage.where, "inputs"), name, at)
        state.bindings_not_whole.add((stage.address, name))
    for name, at in _duplicates([o.name for o in decl.outputs]).items():
        _key_duplicate(state, "output", join(stage.where, "outputs"), name, at)
        state.outputs_not_whole.add((stage.address, name))
    seen: dict[str, str] = {}
    for output in decl.outputs:
        facts = [f.name for f in output.facts or ()]
        where = join(stage.where, "outputs", output.name, "facts")
        for name, at in _duplicates(facts).items():
            _key_duplicate(state, "fact", where, name, at)
            state.outputs_not_whole.add((stage.address, output.name))
        for name in dict.fromkeys(facts):
            if name in seen and seen[name] != output.name:
                state.add(write_fact_twice(name, seen[name], output.name, where), step=4)
                state.outputs_not_whole.add((stage.address, output.name))
            seen.setdefault(name, output.name)


def _allows(state: Compilation, stage: PlannedStage) -> frozenset[str]:
    fragment = state.registries.fragment(stage.decl.kind)
    return fragment.allows_sources if fragment is not None else frozenset()


def _never_authored(state: Compilation, text: str) -> bool:
    """A selector that is never authored, in the written forms its owner (13) gives them: a
    fragment that declares `never_authored`, a list of regular expressions."""
    for fragment in state.registries.fragments():
        for pattern in fragment.never_authored:
            if re.search(pattern, text):
                return True
    return False


def _source_finding(
    state: Compilation, stage: PlannedStage, source: Source, allows: frozenset[str]
) -> DraftFinding | None:
    key = stage.decl.key
    if _never_authored(state, source.text):
        what = f"Stage `{key}` binds `{source.text}`, a selector that is never authored."
        why = (
            "Never authored, and never in a manifest: it is the fixed rule's, for judges and "
            "repeats."
        )
        text = "Bind the accepted head, `<stage>.<output>`."
        return make_draft(
            "BINDING_SELECTOR_NOT_ALLOWED", "never_authored", source.where, what, why, text
        )
    if source.form == "unknown":
        what = f"Stage `{key}` binds `{source.text}`, which is not a binding source."
        why = "A closed list. An author cannot bind anything else; a transcript stays record."
        text = (
            "Bind one of: `inputs.<name>`, `<stage>.<output>`, `<container>.<export>`, "
            "`<stage>.notes`, `<stage>.trace`, `<stage>.answers`, `<map>.results`, `item`, "
            "`carry.<output>`, `<loop>.history.<output>`, `knowledge`, `records`, `navigation`."
        )
        return make_draft("BINDING_SOURCE_UNKNOWN", None, source.where, what, why, text)
    if source.form == "output":
        producer, in_scope = state.find_stage(source.stage, stage)
        if producer is not None and not in_scope:
            between = _containers_between(state, stage, producer)
            what = (
                f"Stage `{key}` binds `{source.text}`; `{source.stage}` is out of its scope"
                f"{', across ' + between if between else ''}."
            )
            why = (
                "A stage binds a stage of its own container or of one that encloses it, never "
                "one inside another container's body, nor across a `subgraph` or a `call`."
            )
            text = (
                "Bind the container's export; inside a `subgraph`, declare an input of the "
                "subgraph and bind it from outside."
            )
            return make_draft("BINDING_OUT_OF_SCOPE", None, source.where, what, why, text)
        return None
    if source.form != "selector":
        return None
    word = source.stage or source.text
    wrong = False
    if word == "carry":
        wrong = state.enclosing(stage, "loop") is None
    elif word == "item":
        wrong = state.enclosing(stage, "map") is None
    elif word == "previous":
        wrong = True  # a workflow input's `from` only
    elif word == "knowledge":
        wrong = (
            state.registries.fragment("knowledge") is None
            or stage.decl.kind not in {"agent", "knowledge", "operator"}
            or not any(b.from_ == "knowledge" for b in stage.decl.inputs)
        )
    elif word == "records":
        purpose = state.manifest.workflow.purpose if state.manifest is not None else None
        wrong = purpose != "analysis" or "records" not in allows
    elif word == "navigation":
        wrong = "navigation" not in allows
    if not wrong:
        return None
    what = f"Stage `{key}` binds `{source.text}`, a selector not allowed there."
    why = "The binding sources table says who may use each selector."
    return make_draft(
        "BINDING_SELECTOR_NOT_ALLOWED",
        "wrong_place",
        source.where,
        what,
        why,
        f"Use `{word}` only where the binding sources table allows it.",
    )


def _containers_between(state: Compilation, consumer: PlannedStage, producer: PlannedStage) -> str:
    names = []
    current = producer.container
    while current and current != consumer.container:
        holder = state.find_stage_by_address(current)
        if holder is None:
            break
        names.append(f"`{holder.decl.key}`")
        current = holder.container
    return ", ".join(names)


# --- 5 references -------------------------------------------------------------------------------


def _input_names(state: Compilation, stage: PlannedStage) -> list[str]:
    """The inputs `inputs.<name>` may name: in a `subgraph` body, the subgraph's own declared
    inputs; in a fragment, the host stage's bindings; else the workflow's."""
    closed = None
    current = stage.container
    while current:
        holder = state.find_stage_by_address(current)
        if holder is None:
            break
        if holder.decl.kind in CLOSED_BODIES:
            closed = holder
            break
        current = holder.container
    if closed is not None:
        return [b.name for b in closed.decl.inputs]
    if state.host is not None:
        return [b.name for b in state.host.decl.inputs]
    if state.manifest is not None:
        return [i.name for i in state.manifest.workflow.inputs]
    return []


def _keys_visible(state: Compilation, stage: PlannedStage) -> list[str]:
    visible = state.visible_containers(stage)
    return [s.decl.key for s in state.stages if s.first and s.container in visible]


def check_references(state: Compilation) -> None:
    for stage in state.stages:
        decl = stage.decl
        keys = _keys_visible(state, stage)
        for binding in decl.inputs:
            for source in list_sources(stage, binding):
                if not state.binding_whole(stage, binding.name):
                    break
                found = _reference_finding(state, stage, source, keys)
                if found is not None:
                    state.add(found, step=5)
                    state.bindings_not_whole.add((stage.address, binding.name))
        if stage.expanded_from is not None:
            continue
        for i, key in enumerate(decl.after):
            _stage_ref(state, stage, key, join(stage.where, "after", i), keys)
        workspace = decl.kind_fields.get("workspace")
        if isinstance(workspace, dict) and isinstance(workspace.get("continue"), str):
            _stage_ref(
                state,
                stage,
                workspace["continue"],
                join(stage.where, "workspace", "continue"),
                keys,
            )
        join_rule = decl.join
        members = getattr(join_rule, "members", None)
        if members is not None:
            for i, key in enumerate(members):
                where = join(stage.where, "join", "group", "members", i)
                _stage_ref(state, stage, key, where, keys)
        for r, route in enumerate(decl.routes):
            for b, branch in enumerate(route.branches):
                for i, key in enumerate(branch.release):
                    where = join(stage.where, "routes", r, "branches", b, "release", i)
                    _route_ref(state, stage, key, where, keys)
            for i, key in enumerate(route.else_):
                _route_ref(state, stage, key, join(stage.where, "routes", r, "else", i), keys)
        for field_name in ("on_reject", "on_fail"):
            value = getattr(decl, field_name)
            if isinstance(value, dict) and isinstance(value.get("route"), str):
                where = join(stage.where, field_name, "route")
                _route_ref(state, stage, value["route"], where, keys)
    _fragment_references(state)


def _unresolved_stage(
    stage_key: str, key: str, where: str, keys: Sequence[str], whole: str
) -> DraftFinding:
    near = nearest_one(key, keys)
    value = whole.replace(key, near, 1) if near is not None else None
    edit = Edit("replace", JsonPointer(where), value) if value is not None else None
    what = f"Stage `{excerpt(stage_key)}` names the stage `{excerpt(key)}`, which does not exist."
    if not stage_key:
        what = f"`{excerpt(whole)}` names the stage `{excerpt(key)}`, which does not exist."
    listed = excerpt(", ".join(keys))
    why = f"The stages are: {listed}."
    text = f"Name `{near}`." if near is not None else f"Name one of the stages: {listed}."
    return make_draft("REF_UNRESOLVED", "no_such_stage", where, what, why, text, edit)


def _stage_ref(
    state: Compilation, stage: PlannedStage, key: str, where: str, keys: Sequence[str]
) -> None:
    target, in_scope = state.find_stage(key, stage)
    if target is None or not in_scope:
        state.add(_unresolved_stage(stage.decl.key, key, where, keys, key), step=5)
        stage.whole = False


def _route_ref(
    state: Compilation, stage: PlannedStage, key: str, where: str, keys: Sequence[str]
) -> None:
    target, _ = state.find_stage(key, stage)
    if target is None:
        state.add(_unresolved_stage(stage.decl.key, key, where, keys, key), step=5)
        stage.whole = False
        return
    reason = None
    if target is stage:
        reason = "own_stage"
    elif target.container != stage.container:
        reason = "other_container"
    if reason is None:
        return
    container = target.container or "the workflow"
    what = f"Stage `{stage.decl.key}` releases `{key}`, in the container `{container}`."
    why = "A route releases stages of its own container other than its own stage."
    state.add(
        make_draft(
            "ROUTE_INVALID", reason, where, what, why, "Release a stage of the same container."
        ),
        step=5,
    )
    stage.whole = False


def list_offered_outputs(state: Compilation, producer: PlannedStage) -> set[str]:
    """What a stage offers a binding: its declared outputs, its kind's standard outputs, and what
    its kind's fragment promises."""
    offered: set[str] = {str(o.name) for o in producer.decl.outputs}
    if producer.decl.kind == "subgraph" and state.registries.fragment("subgraph") is not None:
        exports = producer.decl.kind_fields.get("exports")
        if isinstance(exports, list):
            offered.update(
                e["output"]
                for e in exports
                if isinstance(e, dict) and isinstance(e.get("output"), str)
            )
    if producer.decl.kind == "map" and state.registries.fragment("map") is not None:
        from mission_control.domain.engine.compiler.map_contracts import projection_names

        offered.update(projection_names(producer.decl))
    offered |= {o.name for o in state.registries.standard_outputs(producer.decl.kind)}
    if producer.decl.kind == "loop" and state.registries.fragment("loop") is not None:
        from mission_control.domain.engine.compiler.loop_contracts import loop_offered

        offered |= loop_offered(producer.decl)
    fragment = state.registries.fragment(producer.decl.kind)
    if fragment is not None:
        offered |= {str(name) for name in fragment.promises(producer.decl, state.world)}
    return offered


def _reference_finding(
    state: Compilation, stage: PlannedStage, source: Source, keys: Sequence[str]
) -> DraftFinding | None:
    key = stage.decl.key
    if source.form == "input":
        inputs = _input_names(state, stage)
        if source.rest in inputs:
            return None
        near = nearest_one(source.rest, inputs)
        edit = Edit("replace", source.where, f"inputs.{near}") if near is not None else None
        what = (
            f"Stage `{key}` binds `{excerpt(source.text)}`; "
            f"there is no declared input `{excerpt(source.rest)}`."
        )
        why = f"The declared inputs are: {excerpt(', '.join(inputs)) or 'none'}."
        text = (
            f"Bind `inputs.{near}`."
            if near is not None
            else "Bind a declared input, or declare this one."
        )
        return make_draft("REF_UNRESOLVED", "no_such_input", source.where, what, why, text, edit)
    if source.form != "output":
        return None
    producer, in_scope = state.find_stage(source.stage, stage)
    if producer is None:
        return _unresolved_stage(key, source.stage, source.where, keys, source.text)
    if not in_scope:
        return None  # pass 4 refused it, and only that
    declared = [o.name for o in producer.decl.outputs]
    fragment = state.registries.fragment(producer.decl.kind)
    if source.rest in list_offered_outputs(state, producer):
        return None
    if state.world is None and fragment is not None and fragment.callee is not None:
        state.not_checked.append(
            f"{source.where}: `{source.text}`, an export of the workflow `{source.stage}` calls, "
            "is judged against the lock by `check`."
        )
        return None
    if fragment is not None and fragment.callee is not None:
        # A callee the catalog does not hold has unknown exports, not missing ones: its own
        # NAME_NOT_FOUND is the one refusal to fix, and a binding refusal here would only echo it.
        written = producer.decl.kind_fields.get(fragment.callee)
        if isinstance(written, str) and find_item(state.world, Ref(written)) is None:
            return None
    near = nearest_one(source.rest, declared)
    edit = Edit("replace", source.where, f"{source.stage}.{near}") if near is not None else None
    what = (
        f"Stage `{key}` binds `{excerpt(source.text)}`. Stage `{source.stage}` declares no output "
        "of that name."
    )
    why = f"`{source.stage}` declares: {excerpt(', '.join(declared)) or 'no output'}."
    text = (
        f"Bind `{source.stage}.{near}`."
        if near is not None
        else f"Bind an output `{source.stage}` declares, or declare `{excerpt(source.rest)}` "
        f"on `{source.stage}`."
    )
    return make_draft("BINDING_UNCOVERED", "no_such_output", source.where, what, why, text, edit)


def _fragment_references(state: Compilation) -> None:
    """Every `stage` and `output` reference a fragment declares resolves (R-03-13); a
    `catalog_item` reference is a name of pass 7."""
    for fragment in state.registries.fragments():
        for reference in fragment.references:
            if reference.to == "catalog_item":
                continue
            for found in find_matches(state, fragment.applies_to, reference.pointer):
                if not isinstance(found.value, str):
                    continue
                consumer = found.stage
                every = [s.decl.key for s in state.stages if s.first]
                if reference.to == "stage":
                    target = state.find_stage(found.value, consumer)
                    if target[0] is None or not target[1]:
                        state.add(
                            _unresolved_stage(
                                consumer.decl.key if consumer else "",
                                found.value,
                                found.where,
                                every,
                                found.value,
                            ),
                            step=5,
                        )
                    continue
                stage_key, _, output = found.value.partition(".")
                producer, visible = state.find_stage(stage_key, consumer)
                if (
                    producer is not None
                    and visible
                    and output in list_offered_outputs(state, producer)
                ):
                    continue
                if producer is None:
                    near = nearest_one(stage_key, every)
                    value = f"{near}.{output}" if near is not None else None
                    text = f"Name `{value}`." if value else "Name an output that exists."
                else:
                    names = sorted(list_offered_outputs(state, producer))
                    near = nearest_one(output, names)
                    value = f"{stage_key}.{near}" if near is not None else None
                    text = f"Name `{value}`." if value else "Name an output that exists."
                edit = Edit("replace", found.where, value) if value is not None else None
                what = f"`{found.value}` names no output of a stage of this manifest."
                why = f"The stages are: {', '.join(every)}."
                state.add(
                    make_draft(
                        "REF_UNRESOLVED", "fragment_reference", found.where, what, why, text, edit
                    ),
                    step=5,
                )


# --- 6 cycles -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Arc:
    source: int
    target: int
    kind: str  # binding, after, route
    label: str  # the binding's name and source, or the route's field
    where: JsonPointer


def _arcs(state: Compilation) -> list[_Arc]:
    """Every edge that passes 4 and 5 accepted, between stages of one container."""
    index = {id(s): i for i, s in enumerate(state.stages)}
    arcs: list[_Arc] = []

    def target(key: str, stage: PlannedStage) -> int | None:
        found, in_scope = state.find_stage(key, stage)
        if found is None or not in_scope:
            return None
        return index[id(found)]

    for t, stage in enumerate(state.stages):
        if not stage.first:
            continue
        for binding in stage.decl.inputs:
            if not state.binding_whole(stage, binding.name):
                continue
            for source in list_sources(stage, binding):
                if source.form != "output":
                    continue
                s = target(source.stage, stage)
                if s is not None:
                    label = f"{binding.name}|{source.text}"
                    arcs.append(_Arc(s, t, "binding", label, source.where))
        if stage.expanded_from is not None:
            continue
        source_field = {"map": "over", "subgraph": "graph_from"}.get(stage.decl.kind)
        if stage.decl.kind == "checkpoint":
            packet = stage.decl.kind_fields.get("packet")
            for i, item in enumerate(packet if isinstance(packet, list) else []):
                if (
                    isinstance(item, str)
                    and (s := target(item.partition(".")[0], stage)) is not None
                ):
                    arcs.append(
                        _Arc(s, t, "binding", "packet|" + item, join(stage.where, "packet", i))
                    )
        source_ref = stage.decl.kind_fields.get(source_field) if source_field else None
        if source_field and isinstance(source_ref, str):
            s = target(source_ref.partition(".")[0], stage)
            if s is not None:
                arcs.append(
                    _Arc(
                        s,
                        t,
                        "binding",
                        f"{source_field}|{source_ref}",
                        join(stage.where, source_field),
                    )
                )
        for i, key in enumerate(stage.decl.after):
            s = target(key, stage)
            if s is not None:
                arcs.append(_Arc(s, t, "after", "", join(stage.where, "after", i)))
        workspace = stage.decl.kind_fields.get("workspace")
        if isinstance(workspace, dict) and isinstance(workspace.get("continue"), str):
            s = target(workspace["continue"], stage)
            if s is not None and not any(a.source == s and a.target == t for a in arcs):
                arcs.append(_Arc(s, t, "after", "", join(stage.where, "workspace", "continue")))
        for r, route in enumerate(stage.decl.routes):
            for b, branch in enumerate(route.branches):
                for i, key in enumerate(branch.release):
                    s = target(key, stage)
                    if s is not None and s != t:
                        where = join(stage.where, "routes", r, "branches", b, "release", i)
                        arcs.append(_Arc(t, s, "route", "routes", where))
            for i, key in enumerate(route.else_):
                s = target(key, stage)
                if s is not None and s != t:
                    where = join(stage.where, "routes", r, "else", i)
                    arcs.append(_Arc(t, s, "route", "routes", where))
        for field_name in ("on_reject", "on_fail"):
            value = getattr(stage.decl, field_name)
            if isinstance(value, dict) and isinstance(value.get("route"), str):
                s = target(value["route"], stage)
                if s is not None and s != t:
                    where = join(stage.where, field_name, "route")
                    arcs.append(_Arc(t, s, "route", field_name, where))
    return arcs


def check_cycles(state: Compilation) -> None:
    arcs = _arcs(state)
    state.edges = [
        Edge(
            "binding" if a.kind == "binding" else "after" if a.kind == "after" else "route",
            state.stages[a.source].address,
            state.stages[a.target].address,
            a.where,
        )
        for a in arcs
    ]
    # A container's body is its own graph: only arcs inside one container make a cycle.
    inside = [
        a for a in arcs if state.stages[a.source].container == state.stages[a.target].container
    ]
    nodes = sorted({a.source for a in inside} | {a.target for a in inside})
    succ: dict[int, list[int]] = {n: [] for n in nodes}
    for a in inside:
        succ[a.source].append(a.target)
    components = sorted((sorted(c) for c in _strongly_connected(nodes, succ)), key=lambda c: c[0])
    for members in components:
        if len(members) == 1 and members[0] not in succ[members[0]]:
            continue
        _refuse_cycle(state, inside, succ, members)


def _refuse_cycle(
    state: Compilation, arcs: Sequence[_Arc], succ: dict[int, list[int]], members: list[int]
) -> None:
    first = members[0]
    path = _shortest_cycle(first, succ, set(members))
    steps = [_arc_between(arcs, path[i], path[i + 1]) for i in range(len(path) - 1)]
    names = [state.stages[m].decl.key for m in members]
    shown = (
        f"`{names[0]}` and `{names[1]}`"
        if len(names) == 2
        else ", ".join(f"`{n}`" for n in names[:-1]) + f" and `{names[-1]}`"
    )
    clauses = [_clause(state, a) for a in steps]
    joined = clauses[0] if len(clauses) == 1 else ", ".join(clauses[:-1]) + f", and {clauses[-1]}"
    if len(names) == 1:
        what = f"Stage `{names[0]}` reaches itself: {joined}."
    else:
        what = f"Stages {shown} form a cycle: {joined}."
    route = state.stages[path[0]].decl.key + "".join(
        f" -> {state.stages[a.target].decl.key} ({_label(a)})" for a in steps
    )
    why = (
        f"The cycle is {route}. Any cycle among edges is refused at compile. The only way to "
        "repeat is a `loop`."
    )
    text = (
        f"Remove one of the {_number(len(steps))} edges. To run the stages more than once, put "
        "them in the body of a `loop`."
        if len(steps) > 1
        else "Remove the edge. To run the stage more than once, put it in the body of a `loop`."
    )
    state.add(make_draft("GRAPH_CYCLE", None, state.stages[first].where, what, why, text), step=6)
    for m in members:
        state.stages[m].whole = False


def _number(n: int) -> str:
    words = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
    return words[n] if n < len(words) else str(n)


def _arc_between(arcs: Sequence[_Arc], source: int, target: int) -> _Arc:
    candidates = [a for a in arcs if a.source == source and a.target == target]
    rank = {"binding": 0, "after": 1, "route": 2}
    return sorted(candidates, key=lambda a: rank[a.kind])[0]


def _clause(state: Compilation, arc: _Arc) -> str:
    source = state.stages[arc.source].decl.key
    target = state.stages[arc.target].decl.key
    if arc.kind == "binding":
        return f"`{target}` binds `{arc.label.split('|', 1)[1]}`"
    if arc.kind == "after":
        return f"`{target}` is `after: [{source}]`"
    if arc.label in ("on_reject", "on_fail"):
        return f"`{source}` routes to `{target}` by `{arc.label}`"
    return f"`{source}` releases `{target}`"


def _label(arc: _Arc) -> str:
    if arc.kind == "binding":
        return f"binding `{arc.label.split('|', 1)[0]}`"
    if arc.kind == "after":
        return "`after`"
    return f"`{arc.label}`"


def _shortest_cycle(start: int, succ: dict[int, list[int]], within: set[int]) -> list[int]:
    """The shortest path from `start` back to itself, by breadth-first search."""
    previous: dict[int, int] = {}
    frontier = [start]
    seen = {start}
    while frontier:
        nxt: list[int] = []
        for node in frontier:
            for target in succ.get(node, []):
                if target not in within:
                    continue
                if target == start:
                    path = [start]
                    at = node
                    while at != start:
                        path.append(at)
                        at = previous[at]
                    path.append(start)
                    return [start, *reversed(path[1:-1]), start]
                if target not in seen:
                    seen.add(target)
                    previous[target] = node
                    nxt.append(target)
        frontier = nxt
    return [start, start]


def _strongly_connected(nodes: Sequence[int], succ: dict[int, list[int]]) -> list[list[int]]:
    """Tarjan's strongly connected components, iterative."""
    index: dict[int, int] = {}
    low: dict[int, int] = {}
    on_stack: set[int] = set()
    stack: list[int] = []
    out: list[list[int]] = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            node, i = work.pop()
            if i == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            targets = succ.get(node, [])
            if i < len(targets):
                work.append((node, i + 1))
                target = targets[i]
                if target not in index:
                    work.append((target, 0))
                elif target in on_stack:
                    low[node] = min(low[node], index[target])
                continue
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                out.append(component)
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
    return out


__all__ = [
    "Source",
    "check_cycles",
    "check_keys_and_scope",
    "check_kinds",
    "check_references",
    "check_structure",
    "expand_entries",
    "list_offered_outputs",
    "list_sources",
]
