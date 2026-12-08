"""05's compile check for an impossible quorum or a group join ahead of build step 4."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Literal

from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CodeEntry,
    CompileWorld,
    ResolvedGraph,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Edit, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import Group, Quorum
from mission_control.domain.engine.scheduler.quorum import threshold_state

JOIN_UNREACHABLE_CODE = CodeEntry(
    code="JOIN_UNREACHABLE",
    list="refusal",
    owner="05-engine",
    reasons=("quorum_k", "not_built", "group_members", "group_threshold", "group_coverage"),
    kind="fixable",
    retry_safe=False,
    meaning="The stage's join rule can never release it, or this release cannot run it.",
    what_to_change=(
        "Lower quorum.k to at most the number of incoming stages, or use another join rule."
    ),
)


class _JoinReachable:
    name = "join_reachable"
    owner = "05-engine"
    phase: Literal["compile"] = "compile"
    codes = (JOIN_UNREACHABLE_CODE.code,)

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        upstreams: dict[Address, set[Address]] = defaultdict(set)
        for edge in graph.edges:
            upstreams[edge.target].add(edge.source)
        findings = []
        for address, stage in sorted(graph.stages.items()):
            if not stage.whole:
                continue
            rule = stage.decl.join
            count = len(upstreams[address])
            if isinstance(rule, Quorum) and threshold_state(rule.k, 0, count) == "impossible":
                where = join(stage.where, "join", "quorum", "k")
                findings.append(
                    DraftFinding(
                        self.codes[0],
                        "quorum_k",
                        where,
                        f"Stage `{stage.decl.key}` needs `{rule.k}` accepted incoming stages "
                        f"and has `{count}`.",
                        "A quorum above the incoming stages can never release the stage.",
                        Remedy(
                            f"Lower `k` to at most `{count}`.",
                            Edit("replace", where, count) if count else None,
                        ),
                    )
                )
            elif isinstance(rule, Group):
                prefix, separator, _ = address.rpartition("/")
                members = {Address(prefix + separator + key) for key in rule.members}
                if members - upstreams[address]:
                    field, why = "members", "Group members must be incoming stages."
                elif rule.threshold > len(members):
                    field, why = "threshold", "The threshold exceeds the number of named members."
                else:
                    covered = {
                        subject
                        for member in members
                        for subject in graph.stages[member].decl.serves
                    }
                    missing = sorted(set(rule.subjects) - covered)
                    if not missing:
                        continue
                    field, why = "subjects", "No named member serves: " + ", ".join(missing) + "."
                findings.append(
                    DraftFinding(
                        self.codes[0],
                        "group_coverage" if field == "subjects" else f"group_{field}",
                        join(stage.where, "join", "group", field),
                        f"Stage `{stage.decl.key}` cannot satisfy its group.",
                        why,
                        Remedy(
                            "Use incoming members whose declared subjects cover the group "
                            "and a reachable threshold."
                        ),
                    )
                )
        return tuple(findings)


JOIN_REACHABLE = _JoinReachable()
