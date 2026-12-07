"""The `missionctl` profile of an installation (01, 5.8): `<home>/.missionctl/<installation>.json`.

The installer writes it (7.9) and `missionctl` reads it. `read_profile` chooses one as 5.8 says:
`--profile` picks one; with none, the one present, or with several the one of kind `owner`; with
none present the caller is `UNAUTHENTICATED`. A profile it cannot use is `REQUEST_INVALID`,
`profile_unclear`. Its refusals are raised as `ProfileRefused`, which carries the refusal.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from mission_control.application.edge.edge_codes import edge_refusal, request_invalid
from mission_control.domain.surface.edge_types import Refusal

WHAT = "missionctl"
PROFILE_KEYS = frozenset({"server", "token", "kind"})


class ProfileRefused(Exception):
    """No profile `missionctl` can use: its refusal, with the edge's code."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.why)
        self.refusal = refusal


@dataclass(frozen=True)
class MissionctlProfile:
    server: str
    token: str
    kind: str


def find_profiles_folder() -> Path:
    """`<home>/.missionctl`, where the user's home directory is as the platform gives it."""
    return Path.home() / ".missionctl"


def profile_path(installation: str, folder: Path | None = None) -> Path:
    """The `missionctl` profile of an installation, `<home>/.missionctl/<installation>.json`
    (5.8), or in `folder` when given: the installer writes it, and `missionctl` reads it."""
    return (find_profiles_folder() if folder is None else folder) / f"{installation}.json"


def refuse_unclear(found: str) -> ProfileRefused:
    return ProfileRefused(request_invalid(WHAT, "profile_unclear", found=found))


def read_profile_file(path: Path) -> MissionctlProfile:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise refuse_unclear(f"`{path.name}` is not JSON") from None
    if not isinstance(document, dict) or not set(document) <= PROFILE_KEYS:
        raise refuse_unclear(f"`{path.name}` holds a key other than `server`, `token` and `kind`")
    server, token, kind = document.get("server"), document.get("token"), document.get("kind")
    if not isinstance(server, str) or not isinstance(token, str) or not server or not token:
        raise refuse_unclear(f"`{path.name}` lacks `server` or `token`")
    if kind not in (None, "owner", "agent", "publisher"):
        raise refuse_unclear(f"`{path.name}` has the kind `{kind}`")
    return MissionctlProfile(server=server, token=token, kind=kind or "owner")


def read_profile(chosen: str | None, folder: Path | None = None) -> MissionctlProfile:
    """5.8: `--profile` picks one; with none, the one present, or with several the one of kind
    `owner`; with none present, `UNAUTHENTICATED`. `folder` is `<home>/.missionctl` unless given."""
    folder = find_profiles_folder() if folder is None else folder
    if chosen is not None:
        path = profile_path(chosen, folder)
        if not path.is_file():
            raise ProfileRefused(edge_refusal("UNAUTHENTICATED", WHAT))
        return read_profile_file(path)
    paths = sorted(folder.glob("*.json")) if folder.is_dir() else []
    if not paths:
        raise ProfileRefused(edge_refusal("UNAUTHENTICATED", WHAT))
    profiles = [read_profile_file(path) for path in paths]
    if len(profiles) == 1:
        return profiles[0]
    owners = [profile for profile in profiles if profile.kind == "owner"]
    if len(owners) != 1:
        names = ", ".join(f"`{path.name}`" for path in paths)
        raise refuse_unclear(f"{names}, and not one of kind `owner`")
    return owners[0]
