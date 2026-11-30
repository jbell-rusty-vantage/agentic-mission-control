"""Passes 3 to 6 of 03's A1: `kinds`, `keys_and_scope`, `references` and `cycles`.

The binding sources are the closed list of 5.6, split at `.` (keys hold no `.`). At build step 2 no
container kind has a fragment, so every stage is in the top container and the scope rule allows
every stage of it; a container's body, when a fragment names one, is its own graph.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.compile_types import Address, Edge
from mission_control.domain.engine.compiler.edit_distance import nearest_one
from mission_control.domain.engine.compiler.findings import DraftFinding, Edit, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import (
    KINDS,
    JsonPointer,
    StageInputBinding,
)

ONE_WORD_SOURCES = ("item", "knowledge", "records", "navigation")
SELECTORS = ("inputs", "carry", "previous")


@dataclass(frozen=True)
class Source:
    """One binding source as written, where it is written, and what it names."""

    text: str
    where: JsonPointer
    form: str  # `input`, `output`, `selector`, `unknown`
    stage: str = ""  # the producer's key, for an `output`
    rest: str = ""  # after the stage's key, or the input's name


def sources_of(stage: PlannedStage, binding: StageInputBinding) -> list[Source]:
    base = join(stage.where, "inputs", binding.name)
    written: list[tuple[str, JsonPointer]] = []
    if binding.from_ is not None:
        written.append((binding.from_, join(base, "from")))
    written += [(t, join(base, "from_any", i)) for i, t in enumerate(binding.from_any)]
    written += [(t, join(base, "collect", i)) for i, t in enumerate(binding.collect)]
    return [_classify(text, where) for text, where in written]


def _classify(text: str, where: JsonPointer) -> Source:
    parts = text.split(".")
    if len(parts) == 1:
        form = "selector" if text in ONE_WORD_SOURCES else "unknown"
        return Source(text, where, form)
    if parts[0] == "inputs" and len(parts) == 2:
        return Source(text, where, "input", rest=parts[1])
    if parts[0] in SELECTORS and len(parts) == 2:
        return Source(text, where, "selector", stage=parts[0], rest=parts[1])
    if len(parts) == 2 or (len(parts) == 3 and parts[1] in ("results", "history")):
        return Source(text, where, "output", stage=parts[0], rest=".".join(parts[1:]))
    return Source(text, where, "unknown")


def _draft(
    code: str,
    reason: str | None,
    where: str,
    what: str,
    why: str,
    text: str,
    edit: Edit | None = None,
) -> DraftFinding:
    return DraftFinding(code, reason, JsonPointer(where), what, why, Remedy(text, edit))


# --- 3 kinds -------------------------------------------------------------------------------------


def check_kinds(state: Compilation) -> None:
    registered = [entry.kind for entry in state.registries.kinds()]
    for stage in state.stages:
        kind = stage.decl.kind
        if not kind:
            stage.whole = False  # pass 1 named the missing key
            continue
        where = join(stage.where, "kind")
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
            state.add(_draft("KIND_UNKNOWN", None, where, what, why, text, edit), step=3)
            stage.whole = False
        elif not entry.has_runtime:
            what = (
                f"Stage `{stage.decl.key}` has the kind `{kind}`, which this release of Mission "
                "Control cannot run."
            )
            why = "A kind with no runtime is refused at compile and never run as something else."
            text = (
                f"This release of Mission Control has no runtime for the kind `{kind}`; use "
                "another kind."
            )
            state.add(_draft("KIND_NO_RUNTIME", None, where, what, why, text), step=3)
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
        why = "A fact is read as `<stage key>.<fact>`, so its name is unique in its stage."
    state.add(_draft("KEY_DUPLICATE", reason, where, what, why, "Rename one of them."), step=4)


def check_keys_and_scope(state: Compilation) -> None:
    stages_where = JsonPointer("/" + "/".join(str(p) for p in state.stages_at))
    keys = [s.decl.key for s in state.stages]
    for key, at in _duplicates(keys).items():
        _key_duplicate(state, "stage", stages_where, key, at)
        for i in at:
            state.stages[i].whole = False
    if state.manifest is not None:
        names = [i.name for i in state.manifest.workflow.inputs]
        for name, at in _duplicates(names).items():
            _key_duplicate(state, "input", "/workflow/inputs", name, at)
            state.inputs_not_whole.add(name)
    for index, stage in enumerate(state.stages):
        decl = stage.decl
        for name, at in _duplicates([b.name for b in decl.inputs]).items():
            _key_duplicate(state, "binding", join(stage.where, "inputs"), name, at)
            state.bindings_not_whole.add((index, name))
        for name, at in _duplicates([o.name for o in decl.outputs]).items():
            _key_duplicate(state, "output", join(stage.where, "outputs"), name, at)
            state.outputs_not_whole.add((index, name))
        seen: dict[str, str] = {}
        for output in decl.outputs:
            facts = [f.name for f in output.facts or ()]
            for name, at in _duplicates(facts).items():
                _key_duplicate(
                    state, "fact", join(stage.where, "outputs", output.name, "facts"), name, at
                )
                state.outputs_not_whole.add((index, output.name))
            for name in dict.fromkeys(facts):
                if name in seen and seen[name] != output.name:
                    what = (
                        f"The fact `{name}` is declared by the outputs `{seen[name]}` and "
                        f"`{output.name}`."
                    )
                    why = (
                        "A fact is read as `<stage key>.<fact>`, so its name is unique in its "
                        "stage."
                    )
                    where = join(stage.where, "outputs", output.name, "facts")
                    state.add(
                        _draft("KEY_DUPLICATE", "fact", where, what, why, "Rename one of them."),
                        step=4,
                    )
                    state.outputs_not_whole.add((index, output.name))
                seen.setdefault(name, output.name)
        allows = _allows(state, stage)
        for binding in decl.inputs:
            for source in sources_of(stage, binding):
                found = _source_finding(state, stage, source, allows)
                if found is not None:
                    state.add(found, step=4)
                    state.bindings_not_whole.add((index, binding.name))


def _allows(state: Compilation, stage: PlannedStage) -> frozenset[str]:
    fragment = state.registries.fragment(stage.decl.kind)
    return fragment.allows_sources if fragment is not None else frozenset()


def _source_finding(
    state: Compilation, stage: PlannedStage, source: Source, allows: frozenset[str]
) -> DraftFinding | None:
    if source.form == "unknown":
        what = f"Stage `{stage.decl.key}` binds `{source.text}`, which is not a binding source."
        why = "A closed list. An author cannot bind anything else; a transcript stays record."
        text = (
            "Bind one of: `inputs.<name>`, `<stage>.<output>`, `<container>.<export>`, "
            "`<stage>.notes`, `<stage>.trace`, `<stage>.answers`, `<map>.results`, `item`, "
            "`carry.<output>`, `<loop>.history.<output>`, `knowledge`, `records`, `navigation`."
        )
        return _draft("BINDING_SOURCE_UNKNOWN", None, source.where, what, why, text)
    if source.form != "selector":
        if source.form == "output":
            producer = state.first_stage(source.stage)
            if producer is not None and not _in_scope(stage, producer):
                what = f"Stage `{stage.decl.key}` binds `{source.text}`, outside its scope."
                why = (
                    "A stage binds a container's exports, never a stage inside another "
                    "container's body."
                )
                text = (
                    "Bind the container's export; inside a `subgraph`, declare an input and bind "
                    "it from outside."
                )
                return _draft("BINDING_OUT_OF_SCOPE", None, source.where, what, why, text)
        return None
    word = source.stage or source.text
    wrong = False
    if word == "carry" or word == "item":
        wrong = True  # no `loop` or `map` body holds a stage at build step 2
    elif word == "previous":
        wrong = True  # a workflow input's `from` only
    elif word == "records":
        purpose = state.manifest.workflow.purpose if state.manifest is not None else None
        wrong = purpose != "analysis" or "records" not in allows
    elif word == "navigation":
        wrong = "navigation" not in allows
    if not wrong:
        return None
    what = f"Stage `{stage.decl.key}` binds `{source.text}`, a selector not allowed there."
    why = "The binding sources table says who may use each selector."
    return _draft(
        "BINDING_SELECTOR_NOT_ALLOWED",
        "wrong_place",
        source.where,
        what,
        why,
        f"Use `{word}` only where the binding sources table allows it.",
    )


def _container(stage: PlannedStage) -> str:
    return stage.address.rsplit("/", 1)[0] if "/" in stage.address else ""


def _in_scope(consumer: PlannedStage, producer: PlannedStage) -> bool:
    """The scope rule: a stage of its own container, or of a container that encloses it."""
    inner = _container(consumer)
    outer = _container(producer)
    return inner == outer or inner.startswith(outer + "/") if outer else True


# --- 5 references -------------------------------------------------------------------------------


def check_references(state: Compilation) -> None:
    keys = [s.decl.key for s in state.stages if s.first]
    inputs = [i.name for i in state.manifest.workflow.inputs] if state.manifest is not None else []
    if state.host is not None:
        inputs = [b.name for b in state.host.decl.inputs]
    for index, stage in enumerate(state.stages):
        decl = stage.decl
        for binding in decl.inputs:
            for source in sources_of(stage, binding):
                if (index, binding.name) in state.bindings_not_whole:
                    break
                found = _reference_finding(state, stage, source, keys, inputs)
                if found is not None:
                    state.add(found, step=5)
                    state.bindings_not_whole.add((index, binding.name))
        for i, key in enumerate(decl.after):
            _stage_ref(state, stage, key, join(stage.where, "after", i), keys)
        if (
            decl.join is not None
            and not isinstance(decl.join, str)
            and hasattr(decl.join, "members")
        ):
            for i, key in enumerate(decl.join.members):
                _stage_ref(
                    state, stage, key, join(stage.where, "join", "group", "members", i), keys
                )
        for r, route in enumerate(decl.routes):
            for b, branch in enumerate(route.branches):
                for i, key in enumerate(branch.release):
                    where = join(stage.where, "routes", r, "branches", b, "release", i)
                    _route_ref(state, stage, key, where, keys)
            for i, key in enumerate(route.else_):
                _route_ref(state, stage, key, join(stage.where, "routes", r, "else", i), keys)
        for field in ("on_reject", "on_fail"):
            value = getattr(decl, field)
            if isinstance(value, dict) and isinstance(value.get("route"), str):
                _route_ref(state, stage, value["route"], join(stage.where, field, "route"), keys)


def _unresolved_stage(
    stage: PlannedStage, key: str, where: str, keys: Sequence[str], whole: str
) -> DraftFinding:
    near = nearest_one(key, keys)
    value = whole.replace(key, near, 1) if near is not None else None
    edit = Edit("replace", JsonPointer(where), value) if value is not None else None
    what = f"Stage `{stage.decl.key}` names the stage `{key}`, which does not exist."
    why = f"The stages are: {', '.join(keys)}."
    text = f"Name `{near}`." if near is not None else f"Name one of the stages: {', '.join(keys)}."
    return _draft("REF_UNRESOLVED", "no_such_stage", where, what, why, text, edit)


def _stage_ref(
    state: Compilation, stage: PlannedStage, key: str, where: str, keys: Sequence[str]
) -> None:
    target = state.first_stage(key)
    if target is None or not _in_scope(stage, target):
        state.add(_unresolved_stage(stage, key, where, keys, key), step=5)
        stage.whole = False


def _route_ref(
    state: Compilation, stage: PlannedStage, key: str, where: str, keys: Sequence[str]
) -> None:
    target = state.first_stage(key)
    if target is None:
        state.add(_unresolved_stage(stage, key, where, keys, key), step=5)
        stage.whole = False
        return
    reason = None
    if target is stage:
        reason = "own_stage"
    elif _container(target) != _container(stage):
        reason = "other_container"
    if reason is None:
        return
    what = (
        f"Stage `{stage.decl.key}` releases `{key}`, in the container "
        f"`{_container(target) or 'the workflow'}`."
    )
    why = "A route releases stages of its own container other than its own stage."
    state.add(
        _draft("ROUTE_INVALID", reason, where, what, why, "Release a stage of the same container."),
        step=5,
    )
    stage.whole = False


def _reference_finding(
    state: Compilation,
    stage: PlannedStage,
    source: Source,
    keys: Sequence[str],
    inputs: Sequence[str],
) -> DraftFinding | None:
    if source.form == "input":
        if source.rest in inputs:
            return None
        near = nearest_one(source.rest, inputs)
        edit = Edit("replace", source.where, f"inputs.{near}") if near is not None else None
        what = (
            f"Stage `{stage.decl.key}` binds `{source.text}`; the workflow declares no input "
            f"`{source.rest}`."
        )
        why = f"The workflow's inputs are: {', '.join(inputs) or 'none'}."
        text = (
            f"Bind `inputs.{near}`."
            if near is not None
            else "Bind a declared input, or declare this one."
        )
        return _draft("REF_UNRESOLVED", "no_such_input", source.where, what, why, text, edit)
    if source.form != "output":
        return None
    producer = state.first_stage(source.stage)
    if producer is None:
        return _unresolved_stage(stage, source.stage, source.where, keys, source.text)
    declared = [o.name for o in producer.decl.outputs]
    offered = set(declared) | {
        o.name for o in state.registries.standard_outputs(producer.decl.kind)
    }
    fragment = state.registries.fragment(producer.decl.kind)
    if fragment is not None:
        offered |= set(fragment.promises(producer.decl, state.world))
    if source.rest in offered or (not producer.whole and not producer.decl.kind):
        return None
    near = nearest_one(source.rest, declared)
    edit = Edit("replace", source.where, f"{source.stage}.{near}") if near is not None else None
    what = (
        f"Stage `{stage.decl.key}` binds `{source.text}`. Stage `{source.stage}` declares no "
        "output "
        "of that name."
    )
    why = f"`{source.stage}` declares: {', '.join(declared) or 'no output'}."
    text = (
        f"Bind `{source.stage}.{near}`."
        if near is not None
        else (
            f"Bind an output `{source.stage}` declares, or declare `{source.rest}` on "
            f"`{source.stage}`."
        )
    )
    return _draft("BINDING_UNCOVERED", "no_such_output", source.where, what, why, text, edit)


# --- 6 cycles -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Arc:
    source: int
    target: int
    kind: str  # binding, after, route
    label: str  # the binding's name and source, or the route's field
    where: JsonPointer


def _arcs(state: Compilation) -> list[_Arc]:
    """Every edge that passes 4 and 5 accepted, between the first stages of their keys."""
    index: dict[str, int] = {s.decl.key: i for i, s in enumerate(state.stages) if s.first}
    arcs: list[_Arc] = []
    for t, stage in enumerate(state.stages):
        if not stage.first:
            continue
        for binding in stage.decl.inputs:
            if (t, binding.name) in state.bindings_not_whole:
                continue
            for source in sources_of(stage, binding):
                if source.form == "output" and source.stage in index:
                    arcs.append(
                        _Arc(
                            index[source.stage],
                            t,
                            "binding",
                            f"{binding.name}|{source.text}",
                            source.where,
                        )
                    )
        for i, key in enumerate(stage.decl.after):
            if key in index:
                arcs.append(_Arc(index[key], t, "after", "", join(stage.where, "after", i)))
        for r, route in enumerate(stage.decl.routes):
            for b, branch in enumerate(route.branches):
                for i, key in enumerate(branch.release):
                    if key in index and index[key] != t:
                        where = join(stage.where, "routes", r, "branches", b, "release", i)
                        arcs.append(_Arc(t, index[key], "route", "routes", where))
            for i, key in enumerate(route.else_):
                if key in index and index[key] != t:
                    arcs.append(
                        _Arc(
                            t,
                            index[key],
                            "route",
                            "routes",
                            join(stage.where, "routes", r, "else", i),
                        )
                    )
        for field in ("on_reject", "on_fail"):
            value = getattr(stage.decl, field)
            if (
                isinstance(value, dict)
                and value.get("route") in index
                and index[value["route"]] != t
            ):
                arcs.append(
                    _Arc(
                        t, index[value["route"]], "route", field, join(stage.where, field, "route")
                    )
                )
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
    nodes = sorted({a.source for a in arcs} | {a.target for a in arcs})
    succ: dict[int, list[int]] = {n: [] for n in nodes}
    for a in arcs:
        succ[a.source].append(a.target)
    for component in _strongly_connected(nodes, succ):
        members = sorted(component)
        if len(members) == 1 and members[0] not in succ[members[0]]:
            continue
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
        joined = (
            clauses[0] if len(clauses) == 1 else ", ".join(clauses[:-1]) + f", and {clauses[-1]}"
        )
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
        count = _number(len(steps))
        text = (
            f"Remove one of the {count} edges. To run the stages more than once, put them in the "
            "body of a `loop`."
            if len(steps) > 1
            else "Remove the edge. To run the stage more than once, put it in the body of a `loop`."
        )
        where = state.stages[first].where
        state.add(_draft("GRAPH_CYCLE", None, where, what, why, text), step=6)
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
    "Address",
    "Source",
    "check_cycles",
    "check_keys_and_scope",
    "check_kinds",
    "check_references",
    "sources_of",
]
