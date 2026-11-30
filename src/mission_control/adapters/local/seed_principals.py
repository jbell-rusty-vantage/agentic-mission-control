"""`SeedPrincipals`: the principal reads of build step 1, from the seed file (01, 7.5).

A stand-in (01, 2.4) for 04's `find_principal`: it answers the owner's row for the issuer
`MC_ISSUER` and the seed file's `owner.subject`, and `None` for anything else. The owner is a
person of the seed's tenant and application, never revoked. It ends at build step 2, when the
installer loads the same seed file into 04's principal table.

The seed file (5.7) is read here, by the rules of a manifest: YAML with a mapping at the top, no
anchor, alias, explicit tag or merge key, and no repeated key. The installer reads it with the same
function, `read_seed_file`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml

from mission_control.application.edge.request_verifier import PrincipalRow
from mission_control.domain.surface.edge_types import PrincipalId, TenantId


class SeedFileRefused(Exception):
    """The seed file does not have 5.7's form. `reason` is a reason of `REQUEST_INVALID`
    (`missing_field`, `unknown_field`, `wrong_type`); `field` the key, dotted from the top."""

    def __init__(self, reason: str, field: str) -> None:
        super().__init__(f"{reason}: {field}")
        self.reason = reason
        self.field = field


@dataclass(frozen=True)
class SeedFile:
    installation: str
    tenant_id: TenantId
    application: str
    slug: str
    owner_principal: PrincipalId
    owner_subject: str


class _ManifestLoader(yaml.SafeLoader):
    """The safe loader, reading plain scalars by YAML 1.2's core schema and refusing what a
    manifest may not hold (03, 5.1)."""

    yaml_implicit_resolvers: dict[Any, Any] = {}  # noqa: RUF012 (PyYAML's own class table)

    def compose_node(self, parent: Any, index: Any) -> Any:
        event = self.peek_event()
        if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None) is not None:
            raise yaml.YAMLError("an anchor or an alias")
        tag = getattr(event, "tag", None)
        if tag is not None and tag != "!":
            raise yaml.YAMLError("an explicit tag")
        return super().compose_node(parent, index)

    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if key == "<<":
                raise yaml.YAMLError("a merge key")
            if key in seen:
                raise yaml.YAMLError(f"the key {key!r} twice")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


# YAML 1.2's core schema (10.3.2): `true`, `false` and `null` in their three spellings, decimal,
# octal `0o` and hex `0x` integers, and decimal floats with `.inf` and `.nan`. Every other plain
# scalar is a string: `yes`, `no`, `on`, `off`, a date, a sexagesimal number (YAML 1.1's) are not.
for _tag, _pattern, _first in (
    ("tag:yaml.org,2002:bool", r"^(?:true|True|TRUE|false|False|FALSE)$", "tTfF"),
    ("tag:yaml.org,2002:null", r"^(?:~|null|Null|NULL|)$", ["~", "n", "N", ""]),
    ("tag:yaml.org,2002:int", r"^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$", "-+0123456789"),
    (
        "tag:yaml.org,2002:float",
        r"^(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
        r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$",
        "-+.0123456789",
    ),
):
    _ManifestLoader.add_implicit_resolver(_tag, re.compile(_pattern), list(_first))


def _mapping(value: object, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SeedFileRefused("wrong_type", field)
    return value


def _take(document: dict[str, Any], keys: tuple[str, ...], prefix: str) -> dict[str, Any]:
    for key in document:
        if key not in keys:
            raise SeedFileRefused("unknown_field", prefix + str(key))
    for key in keys:
        if key not in document:
            raise SeedFileRefused("missing_field", prefix + key)
    return document


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise SeedFileRefused("wrong_type", field)
    return value


def _uuid(value: object, field: str) -> UUID:
    try:
        return UUID(_text(value, field))
    except ValueError as error:
        raise SeedFileRefused("wrong_type", field) from error


def read_seed_file(path: Path) -> SeedFile:
    """The seed file of 5.7. Raises SeedFileRefused; a file that is not YAML, or holds what a
    manifest may not, is `wrong_type` of the whole file, the field `""`."""
    try:
        document = yaml.load(path.read_bytes(), Loader=_ManifestLoader)  # noqa: S506 (safe)
    except yaml.YAMLError as error:
        raise SeedFileRefused("wrong_type", "") from error
    top = _take(_mapping(document, ""), ("installation", "tenant", "owner"), "")
    tenant = _take(_mapping(top["tenant"], "tenant"), ("id", "application", "slug"), "tenant.")
    owner = _take(_mapping(top["owner"], "owner"), ("principal", "subject"), "owner.")
    return SeedFile(
        installation=_text(top["installation"], "installation"),
        tenant_id=TenantId(_uuid(tenant["id"], "tenant.id")),
        application=_text(tenant["application"], "tenant.application"),
        slug=_text(tenant["slug"], "tenant.slug"),
        owner_principal=PrincipalId(_uuid(owner["principal"], "owner.principal")),
        owner_subject=_text(owner["subject"], "owner.subject"),
    )


class SeedPrincipals:
    """`PrincipalReads` over the seed file: the owner, and nobody else."""

    def __init__(self, seed: SeedFile, issuer: str) -> None:
        self._seed = seed
        self._issuer = issuer

    @classmethod
    def from_file(cls, path: Path, issuer: str) -> SeedPrincipals:
        """The seed file `MC_INSTALLATION_FILE` names, for the issuer `MC_ISSUER`."""
        return cls(read_seed_file(path), issuer)

    async def by_subject(self, issuer: str, subject: str) -> PrincipalRow | None:
        if issuer != self._issuer or subject != self._seed.owner_subject:
            return None
        return PrincipalRow(
            id=self._seed.owner_principal,
            kind="person",
            tenant=self._seed.tenant_id,
            application=self._seed.application,
            revoked=False,
        )
