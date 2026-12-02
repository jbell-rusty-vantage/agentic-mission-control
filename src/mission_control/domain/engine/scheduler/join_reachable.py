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
    reasons=("quorum_k", "not_built"),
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
                findings.append(
                    DraftFinding(
                        self.codes[0],
                        "not_built",
                        join(stage.where, "join"),
                        f"Stage `{stage.decl.key}` uses the join rule `group`.",
                        "This release of Mission Control does not run the join rule `group`.",
                        Remedy("Use `all`, `any`, `first`, `quorum` or `all_settled`."),
                    )
                )
        return tuple(findings)


JOIN_REACHABLE = _JoinReachable()
