"""Compile only the selected release's installed KS offers. Never accept authority in a manifest."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CodeEntry,
    CompileWorld,
    KindEntry,
    ResolvedGraph,
    ResolvedOutputContract,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, StageDecl
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

OWNER = "23-knowledge-services-seam"
INVALID = CodeEntry(
    "KNOWLEDGE_NOT_ADMITTED",
    "refusal",
    OWNER,
    ("grant", "offer", "params", "placement"),
    "fixable",
    False,
    "The knowledge request exceeds its installed offer.",
    "Choose a pinned operation, placement and route from the scoped knowledge catalog.",
)
REF = r"^[a-z][a-z0-9_-]*@[0-9][0-9a-z.]*$"
PATH = r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)*"
DIGEST = r"sha256:[0-9a-f]{64}"


def check_params(types: Mapping[str, str], params: object) -> bool:
    if not isinstance(params, dict) or set(params) != set(types):
        return False
    for key, kind in types.items():
        value = params[key]
        if kind == "path":
            if not isinstance(value, str) or len(value) > 300 or not re.fullmatch(PATH, value):
                return False
        elif kind == "string":
            if not isinstance(value, str) or len(value) > 2000:
                return False
        elif kind == "integer":
            if type(value) is not int or abs(value) >= 2**53:
                return False
        elif kind != "boolean" or type(value) is not bool:
            return False
    return True


@dataclass(frozen=True)
class KnowledgeCatalog:
    tenant: str
    principal: str
    application: str
    purpose: str
    catalog_hash: str
    profile_hash: str
    grant_hash: str
    routes: tuple[str, ...]
    offers: Mapping[str, dict[str, Any]]

    @classmethod
    def load(cls, record: dict[str, Any]) -> KnowledgeCatalog:
        catalog = record["catalog"]
        if (
            catalog["protocol"] != "ks.knowledge_workflow.v1"
            or catalog["version"] != "1.2.0"
            or hash_bytes(write_canonical(catalog)) != record["catalog_hash"]
            or catalog["profile"] != record["profile_hash"]
            or not re.fullmatch(DIGEST, catalog["profile"])
            or catalog["installation"] != record["ks_installation"]
            or catalog["application"] != record["ks_application"]
            or catalog["binding"] != record["binding"]
        ):
            raise ValueError("KNOWLEDGE_CATALOG_DRIFT")
        offers = {}
        rank = {"read": 0, "compute": 1, "propose": 2}
        for row in catalog["offers"]:
            output = row["output"]
            if (
                not re.fullmatch(REF, row["id"])
                or row["id"] in offers
                or row["kind"] not in rank
                or any(rank.get(n, 3) > rank[row["kind"]] for n in row["nested"])
                or not set(row["placements"]) <= {"input", "tool", "stage"}
                or (row["kind"] == "propose" and "input" in row["placements"])
                or not re.fullmatch(DIGEST, row["contract"])
                or row["capability"] not in record["capabilities"]
                or output["mediaType"] != "text/plain"
                or not 0 < output["maxBytes"] <= 1000000
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", output["name"])
            ):
                raise ValueError("KNOWLEDGE_OFFER_INVALID")
            offers[row["id"]] = row
        return cls(
            record["mc_tenant"],
            record["mc_principal"],
            record["mc_application"],
            record["purpose"],
            record["catalog_hash"],
            record["profile_hash"],
            hash_bytes(
                write_canonical(
                    {
                        name: record[name]
                        for name in (
                            "ks_tenant",
                            "ks_application",
                            "ks_installation",
                            "binding",
                            "principal",
                            "project",
                            "issuer",
                            "audience",
                            "subject",
                            "capabilities",
                            "routes",
                            "mc_tenant",
                            "mc_application",
                            "mc_principal",
                            "purpose",
                        )
                    }
                )
            ),
            tuple(record["routes"]),
            offers,
        )

    def select(self, ref: object) -> dict[str, Any] | None:
        if not isinstance(ref, str) or not ref.startswith("knowledge:"):
            return None
        return self.offers.get(ref.removeprefix("knowledge:"))

    def spec(self, stage: StageDecl) -> dict[str, Any] | None:
        inputs = []
        for binding in stage.inputs:
            if binding.from_ == "knowledge":
                inputs.append(
                    {
                        "binding": str(binding.name),
                        "offer": binding.owned.get("query"),
                        "params": binding.owned.get("params", {}),
                        "required": binding.required is not False,
                    }
                )
        if not inputs and stage.kind != "knowledge":
            return None
        return {
            "inputs": inputs,
            "operation": stage.kind_fields.get("operation") if stage.kind == "knowledge" else None,
            "route": stage.kind_fields.get("routes", "free_only")
            if stage.kind == "knowledge"
            else "free_only",
            "params": stage.kind_fields.get("params", {}) if stage.kind == "knowledge" else {},
            "purpose": self.purpose,
            "catalog": self.catalog_hash,
            "profile": self.profile_hash,
            "grant": self.grant_hash,
            "application": self.application,
            "principal": self.principal,
        }


@dataclass(frozen=True)
class KnowledgeFragment(StaticFragment):
    catalog: KnowledgeCatalog | None = field(default=None)

    def promises(
        self, stage: StageDecl, world: CompileWorld | None
    ) -> Mapping[str, ResolvedOutputContract]:
        offer = self.catalog.select(stage.kind_fields.get("operation")) if self.catalog else None
        if not offer:
            return {}
        output = offer["output"]
        name = output["name"]
        return {
            name: ResolvedOutputContract(
                Address(str(stage.key)),
                name,
                None,
                "text",
                None,
                "text/plain",
                True,
                output["maxBytes"],
                (),
                {},
                (),
                (),
                {"form": "built_in"},
            )
        }


def installed(registries: CompilerRegistries) -> KnowledgeCatalog | None:
    fragment = registries.fragment("knowledge")
    return fragment.catalog if isinstance(fragment, KnowledgeFragment) else None


class KnowledgeRules:
    owner = OWNER
    phase: ClassVar[Literal["compile"]] = "compile"
    name = "knowledge_placement"
    codes = (INVALID.code,)

    def __init__(self, catalog: KnowledgeCatalog):
        self.catalog = catalog

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings = []
        c = self.catalog
        for stage in graph.stages.values():
            spec = c.spec(stage.decl)
            if spec is None:
                continue

            def reject(reason: str, message: str, where: JsonPointer = stage.where) -> None:
                findings.append(
                    DraftFinding(
                        INVALID.code,
                        reason,
                        where,
                        message,
                        INVALID.meaning,
                        Remedy(INVALID.what_to_change),
                    )
                )

            if (
                str(world.tenant) != c.tenant
                or str(world.owner) != c.principal
                or spec["route"] not in c.routes
            ):
                reject("grant", "This tenant, principal or route lacks knowledge access.")
            if stage.decl.kind == "knowledge":
                offer = c.select(spec["operation"])
                if (
                    not offer
                    or "stage" not in offer["placements"]
                    or spec["route"] not in offer["routes"]
                    or offer["kind"] == "propose"
                ):
                    reject(
                        "offer", "Choose an admitted read or compute stage with a matching route."
                    )
                elif not check_params(offer["params"], spec["params"]):
                    reject("params", "Use exactly the installed stage parameters.")
                if stage.decl.outputs:
                    reject("placement", "The installed operation supplies its output contract.")
            for binding in stage.decl.inputs:
                if binding.from_ != "knowledge":
                    continue
                query = binding.owned.get("query")
                found = c.offers.get(query) if isinstance(query, str) else None
                if (
                    not found
                    or "input" not in found["placements"]
                    or spec["route"] not in found["routes"]
                    or not check_params(found["params"], binding.owned.get("params", {}))
                    or binding.select is not None
                ):
                    reject(
                        "placement", "Select a read or compute input with the installed arguments."
                    )
        return findings


def register_knowledge(registries: CompilerRegistries, catalog: KnowledgeCatalog) -> None:
    registries.register_kind(KindEntry("knowledge", OWNER, True))
    registries.register_fragment(
        KnowledgeFragment(
            OWNER,
            "kind:knowledge",
            {
                "required": ["operation"],
                "properties": {
                    "operation": {"type": "string", "pattern": "^knowledge:" + REF[1:]},
                    "params": {"type": "object"},
                    "routes": {"type": "string"},
                },
            },
            catalog=catalog,
        )
    )
    registries.register_code(INVALID)
    registries.register_check(KnowledgeRules(catalog))
