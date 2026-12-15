"""Sandbox rules: the constants, sizes, recipes, grants and ids of every sandbox module (10, 7.1).

Pure. A sandbox is named by `sandbox_id`, derived from the attempt, so any worker names the same
sandbox and no session state carries it (R-10-7). A recipe is named by `recipe_hash` alone
(R-10-15).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from mission_control.domain.engine.canonical_json import Hash, hash_canonical
from mission_control.domain.surface.edge_types import TenantId

OWNER = "10-sandbox-and-environment"
WORKSPACE = "/workspace"  # the session's working folder; what a snapshot keeps (R-10-54)
INPUTS = "/inputs"  # where declared file inputs are placed (R-10-48)
SKILLS = "/skills"  # where a skill's files are placed (R-10-50)
MAX_HOSTS = 64
MAX_SECRET_GRANTS = 16
MAX_SETUP = 32
MAX_SETUP_CHARS = 2_000
MAX_ENV = 32
DEFAULT_COMMAND_SECONDS = 120
MAX_COMMAND_SECONDS = 3_600
MAX_OUTPUT_BYTES = 262_144
MAX_RECIPE_SECONDS = 600
EXIT_CACHE_SECONDS = 60
EXIT_BATCH_SECONDS = 2
MAX_SECRETS = 500
MAX_CEILING_HOSTS = 256
SWEEP_ROWS = 50
SANDBOX_USER = "10001:10001"
# The folders a recipe's build makes and gives the sandbox's user (7.7, `prepare`).
SANDBOX_FOLDERS = (
    WORKSPACE,
    INPUTS,
    SKILLS,
    "/large_tool_results",
    "/conversation_history",
    "/blobs",
)

SECRET_NAME = r"^[a-z][a-z0-9_]{0,63}$"  # noqa: S105 (a pattern, not a secret)
HOST_PATTERN = r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$"
HEADER_NAME = r"^[A-Za-z][A-Za-z0-9-]{0,63}$"
IMAGE_PATTERN = r"^[a-z0-9][a-z0-9._/:-]{0,254}@sha256:[0-9a-f]{64}$"
ENV_NAME = r"^[A-Z][A-Z0-9_]{0,63}$"
SANDBOX_ID = r"^mc-[0-9a-f]{32}$"
RESERVED_ENV = (
    "HOME",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "NODE_USE_ENV_PROXY",
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
)  # and every name that starts MC_
FORBIDDEN_HEADERS = (
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "proxy-authorization",
)

NetworkRule = Literal["locked", "networked"]
SizeName = Literal["small", "medium", "large"]
Ability = Literal[
    "build_from_recipe",
    "snapshot_restore",
    "stop_resume",
    "named_sizes",
    "network_allow_list",
    "keys_outside",
    "files_in_out",
]
SandboxState = Literal["starting", "running", "stopped", "released", "failed"]


@dataclass(frozen=True)
class Size:
    processors: int
    memory_bytes: int


SIZES: Mapping[SizeName, Size] = {
    "small": Size(1, 2 * 1024**3),
    "medium": Size(2, 4 * 1024**3),
    "large": Size(4, 8 * 1024**3),
}
SIZE_ORDER: tuple[SizeName, ...] = ("small", "medium", "large")


@dataclass(frozen=True)
class Recipe:
    image: str
    setup: tuple[str, ...] = ()


@dataclass(frozen=True)
class SecretGrant:
    name: str
    hosts: tuple[str, ...]
    header: str = "Authorization"
    format: str = "Bearer {value}"


@dataclass(frozen=True)
class SandboxRef:
    provider: str
    id: str


@dataclass(frozen=True)
class SnapshotRef:
    hash: Hash
    size: int


@dataclass(frozen=True)
class SandboxSpec:
    ref: SandboxRef
    tenant: TenantId
    recipe: Recipe
    recipe_hash: Hash
    size: SizeName
    network: NetworkRule
    hosts: tuple[str, ...]
    secrets: tuple[SecretGrant, ...]
    env: tuple[tuple[str, str], ...]
    application: str = ""  # labels the container, so a start's sweep finds its rows' scope


def recipe_hash(recipe: Recipe) -> Hash:
    return hash_canonical({"image": recipe.image, "setup": list(recipe.setup)})


def sandbox_id(tenant: TenantId | str, run_id: str, unit_address: str, attempt: int) -> str:
    text = f"{str(tenant).lower()}\n{str(run_id).lower()}\n{unit_address}\n{attempt}"
    return "mc-" + hashlib.sha256(text.encode()).hexdigest()[:32]


def _host(host: str) -> str:
    return host.lower().removesuffix(".")


def host_matches(pattern: str, host: str) -> bool:
    h = _host(host)
    if pattern == "*":
        return True
    if pattern == "localhost":
        return h in ("localhost", "127.0.0.1")
    if pattern.startswith("*."):
        return h.endswith(pattern[1:])
    return h == pattern


def hosts_narrow(nearer: Sequence[str], inherited: Sequence[str]) -> bool:
    if "*" in inherited:
        return True
    return all(
        p in inherited
        or any(q.startswith("*.") and p.removeprefix("*.").endswith(q[1:]) for q in inherited)
        for p in nearer
    )


def _grant_of(value: object) -> SecretGrant | None:
    if not isinstance(value, Mapping):
        return None
    name = str(value.get("secret", "")).removeprefix("secret:")
    hosts = value.get("hosts", ())
    return SecretGrant(
        name,
        tuple(str(h) for h in hosts) if isinstance(hosts, list | tuple) else (),
        str(value.get("header", "Authorization")),
        str(value.get("format", "Bearer {value}")),
    )


def grants_narrow(nearer: Mapping[str, object], inherited: Mapping[str, object]) -> bool:
    def hosts(value: Mapping[str, object]) -> tuple[str, ...]:
        found = value.get("hosts", ())
        return tuple(str(h) for h in found) if isinstance(found, list | tuple) else ()

    def secrets(value: Mapping[str, object]) -> dict[str, SecretGrant]:
        found = value.get("secrets", ())
        rows = [_grant_of(v) for v in found] if isinstance(found, list | tuple) else []
        return {g.name: g for g in rows if g is not None}

    if not isinstance(nearer, Mapping) or not isinstance(inherited, Mapping):
        return False
    if not hosts_narrow(hosts(nearer), hosts(inherited)):
        return False
    wider = secrets(inherited)
    for name, grant in secrets(nearer).items():
        other = wider.get(name)
        if (
            other is None
            or not hosts_narrow(grant.hosts, other.hosts)
            or (grant.header, grant.format) != (other.header, other.format)
        ):
            return False
    return True


def size_within(size: SizeName, bound: SizeName) -> bool:
    return SIZE_ORDER.index(size) <= SIZE_ORDER.index(bound)


def is_sandbox_id(name: str) -> bool:
    return re.fullmatch(SANDBOX_ID, name) is not None


# The Secrets module's limits and patterns (7.5), MCB-28.
MAX_SECRET_HOSTS = 32  # hosts of one secret
LOCALHOST = "localhost"  # a secret's own host outside production only (7.5)
EVERY_HOST = "*"  # only a host ceiling holds it
SecretState = Literal["active", "archived"]
# The vendor's API host a `vendor` model's key is sent to (7.3, R-10-37).
VENDOR_HOSTS: Mapping[str, str] = {"openai": "api.openai.com", "anthropic": "api.anthropic.com"}


def model_route(body: Mapping[str, object]) -> tuple[str | None, str | None]:
    """The key a model item is called with and the host it is sent to: a `vendor` model's
    vendor host, a `gateway` model's URL host; a scripted model has neither (GH-200)."""
    route = body.get("kind")
    if route not in ("vendor", "gateway"):
        return None, None
    key = body.get("key")
    if route == "vendor":
        host = VENDOR_HOSTS.get(str(body.get("vendor")))
    else:
        url = body.get("base_url")
        host = urlsplit(url).hostname if isinstance(url, str) else None
    return (key if isinstance(key, str) else None), host


def is_secret_name(name: object) -> bool:
    return isinstance(name, str) and re.fullmatch(SECRET_NAME, name) is not None


def is_host_pattern(text: object) -> bool:
    return (
        isinstance(text, str) and len(text) <= 253 and re.fullmatch(HOST_PATTERN, text) is not None
    )
