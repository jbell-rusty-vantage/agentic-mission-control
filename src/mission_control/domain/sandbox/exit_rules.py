"""The exit's decision (10, 7.1 and A1): which host a sandbox may reach and which keys a request
receives.

Pure, so that one table of cases proves it. The proxy around it is `adapters/sandbox/exit/`; every
host and every grant comes from the sandbox's row, which a person approved (R-10-40). Mission
Control's own hosts are refused before any grant (R-10-28), a destination that is not public is
refused (R-10-27), and a key is added only over TLS (R-10-41) and only where the secret's own
current hosts match the host (R-10-37).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from mission_control.domain.sandbox.sandbox_rules import HOST_PATTERN, SecretGrant, host_matches

# A host as a name: HOST_PATTERN without its "*." part (A1 step 1).
_NAME = re.compile(HOST_PATTERN.replace(r"(\*\.)?", "", 1))


@dataclass(frozen=True)
class ExitRules:
    """One sandbox's rules, as the exit read them."""

    sandbox: str
    hosts: tuple[str, ...]
    secrets: tuple[SecretGrant, ...]
    own_hosts: tuple[str, ...]
    ceiling: tuple[str, ...]
    own_addresses: tuple[str, ...] = ()
    fixtures: tuple[tuple[str, str], ...] = ()


type ExitRefusal = Literal[
    "host_not_granted",
    "own_host",
    "ceiling",
    "private_address",
    "not_a_host",
    "no_address",
    "host_mismatch",
]


@dataclass(frozen=True)
class ExitDecision:
    allow: bool
    refusal: ExitRefusal | None
    add: tuple[SecretGrant, ...]


def normal_host(host: str) -> str:
    """Lower-cased, one trailing "." removed."""
    h = host.lower()
    return h.removesuffix(".")


def _is_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def judge_name(rules: ExitRules, host: str) -> ExitRefusal | None:
    """A1 steps 1 to 3: the name alone, before anything is resolved."""
    h = normal_host(host)
    if _is_literal(h) or _NAME.fullmatch(h) is None:
        return "not_a_host"
    if any(host_matches(p, h) for p in rules.own_hosts):
        return "own_host"
    if not any(host_matches(p, h) for p in rules.hosts):
        return "host_not_granted"
    if not any(host_matches(p, h) for p in rules.ceiling):
        return "ceiling"
    return None


def exit_public(address: str) -> bool:
    """The address parses and is global; an IPv4 address mapped into IPv6 is judged as itself
    (R-10-27)."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return parsed.is_global


def _same_address(a: str, b: str) -> bool:
    try:
        return ipaddress.ip_address(a) == ipaddress.ip_address(b)
    except ValueError:
        return a == b


def judge_exit(rules: ExitRules, host: str, addresses: Sequence[str], tls: bool) -> ExitDecision:
    """A1: the name, then the addresses the caller will connect to and to no other."""
    refusal = judge_name(rules, host)
    if refusal is not None:
        return ExitDecision(False, refusal, ())
    h = normal_host(host)
    if not addresses:
        return ExitDecision(False, "no_address", ())
    for address in addresses:
        if any(_same_address(address, own) for own in rules.own_addresses):
            return ExitDecision(False, "own_host", ())
    for address in addresses:
        fixture = any(name == h and _same_address(address, at) for name, at in rules.fixtures)
        if not exit_public(address) and not fixture:
            return ExitDecision(False, "private_address", ())
    add = tuple(g for g in rules.secrets if any(host_matches(p, h) for p in g.hosts)) if tls else ()
    return ExitDecision(True, None, add)


def needs_interception(rules: ExitRules, host: str) -> bool:
    """True exactly when some granted secret has a host pattern that matches `host` (R-10-69)."""
    h = normal_host(host)
    return any(host_matches(p, h) for g in rules.secrets for p in g.hosts)


def add_headers(
    grants: Sequence[SecretGrant],
    host: str,
    opened: Mapping[str, tuple[str, Sequence[str]]],
) -> tuple[tuple[str, str], ...]:
    """The headers to set, in order; a later grant with the same header name replaces an earlier
    one.

    `opened` gives, for a secret's name, its value and the hosts its owner lists for it now. An
    archived name (absent) or one whose current hosts no longer match gives no header (R-10-37).
    """
    h = normal_host(host)
    chosen: dict[str, tuple[str, str]] = {}
    for grant in grants:
        found = opened.get(grant.name)
        if found is None:
            continue
        value, current = found
        if not any(host_matches(p, h) for p in current):
            continue
        chosen[grant.header.lower()] = (grant.header, grant.format.replace("{value}", value, 1))
    return tuple(chosen.values())


def fixture_address(rules: ExitRules, host: str) -> str | None:
    """The fixture address of a host of 7.8's rule 8, resolved with no question to a name server."""
    h = normal_host(host)
    return next((at for name, at in rules.fixtures if name == h), None)


def parse_fixture_hosts(text: str) -> tuple[tuple[str, str], ...]:
    """`MC_EXIT_FIXTURE_HOSTS`: pairs `<host>=<address>` joined by commas."""
    pairs: list[tuple[str, str]] = []
    for part in (p.strip() for p in text.split(",")):
        if not part:
            continue
        name, _, address = part.partition("=")
        ipaddress.ip_address(address.strip())
        pairs.append((normal_host(name.strip()), address.strip()))
    return tuple(pairs)
