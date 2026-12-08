"""Verify a submitted patch against the immutable repository binding in the delivery."""

import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Any

from mission_control.adapters.providers.deep_agents.delivery import read_input
from mission_control.adapters.providers.deep_agents.run_context import RunContext
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import TenantId


def _path(name: object) -> str:
    if not isinstance(name, str) or not name or len(name) > 240:
        raise ValueError("Invalid repository-relative path.")
    parts = name.split("/")
    if (
        PurePosixPath(name).is_absolute()
        or PureWindowsPath(name).drive
        or "\\" in name
        or any(
            part.casefold() in {"", ".", "..", ".git"}
            or part.endswith((" ", "."))
            or re.fullmatch(
                r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9\u00b9\u00b2\u00b3]",
                part.partition(".")[0].rstrip(" ").upper(),
            )
            or re.search(r'[\x00-\x1f<>:"|?*]', part)
            for part in parts
        )
    ):
        raise ValueError("Invalid repository-relative path.")
    return name


def apply_change(
    repository: dict[str, Any], value: dict[str, Any], patch: bytes
) -> dict[str, JsonValue]:
    """Use Git's index in a private object directory. No checkout, hooks or external diff."""
    if set(repository) != {"base_tree", "files", "allowed_paths"}:
        raise ValueError("Invalid repository grant.")
    if not isinstance(repository["files"], dict) or not isinstance(
        repository["allowed_paths"], list
    ):
        raise ValueError("Invalid repository grant.")
    base = value["base_tree"]
    if (
        not isinstance(base, str)
        or re.fullmatch(r"[0-9a-f]{40}", base) is None
        or repository["base_tree"] != base
    ):
        raise ValueError("Base tree differs from the granted tree.")
    if not isinstance(value["paths"], list) or not value["paths"]:
        raise ValueError("Declare the changed paths.")
    declared = [_path(path) for path in value["paths"]]
    allowed = {_path(path) for path in repository["allowed_paths"]}
    if len(set(declared)) != len(declared) or not set(declared) <= allowed:
        raise ValueError("The change names a path outside the grant or a duplicate path.")
    if len(patch) > 1_048_576 or hash_bytes(patch) != value["patch_hash"]:
        raise ValueError("Patch hash or size is invalid.")
    with TemporaryDirectory(prefix="mc-change-") as folder:
        directory = Path(folder)
        executable = shutil.which("git")
        if executable is None:
            raise ValueError("Git is unavailable for checking the proposed change.")
        env = {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "HOME": folder,
            "TEMP": folder,
            "TMPDIR": folder,
        }

        def git(*args: str, data: bytes = b"") -> bytes:
            result = subprocess.run(
                [executable, *args],
                cwd=directory,
                env=env,
                input=data,
                capture_output=True,
                timeout=15,
                check=False,
            )
            if result.returncode:
                raise ValueError("Git refused the patch or the pinned base.")
            return result.stdout

        git("init", "--bare", "--object-format=sha1", "--template=", ".")
        rows = []
        for name, encoded in repository["files"].items():
            path = _path(name)
            if not isinstance(encoded, str):
                raise ValueError("Invalid base file.")
            oid = git(
                "hash-object", "-w", "--stdin", data=base64.b64decode(encoded, validate=True)
            ).strip()
            rows.append(b"100644 " + oid + b"\t" + path.encode() + b"\0")
        git("update-index", "-z", "--index-info", data=b"".join(rows))
        if git("write-tree").strip().decode() != base:
            raise ValueError("The granted bytes do not reconstruct the pinned base.")
        git("apply", "--cached", "--whitespace=nowarn", "-", data=patch)
        result_tree = git("write-tree").strip().decode()
        changed = [
            s.decode()
            for s in git(
                "diff-tree",
                "--no-commit-id",
                "-r",
                "--no-renames",
                "--name-only",
                "-z",
                base,
                result_tree,
            ).split(b"\0")
            if s
        ]
        if set(changed) != set(declared):
            raise ValueError("The applied patch changes a different path set.")
        listing = git("ls-tree", "-r", "-z", result_tree).split(b"\0")
        if any(line and not line.startswith(b"100644 blob ") for line in listing):
            raise ValueError("Only regular files are granted.")
        return {
            "base_tree": base,
            "result_tree": result_tree,
            "paths": list[JsonValue](changed),
            "patch": {
                "hash": hash_bytes(patch),
                "size": len(patch),
                "media_type": "text/x-diff",
                "data_base64": base64.b64encode(patch).decode("ascii"),
            },
        }


async def verify_change(
    run: RunContext, value: dict[str, Any], patch: bytes
) -> dict[str, JsonValue]:
    if (
        set(value) != {"base_tree", "repository", "patch", "patch_hash", "paths"}
        or not run.ctx.delivery
    ):
        raise ValueError(
            "Submit a pinned tree, repository binding, patch path, patch hash and changed paths."
        )
    tenant = TenantId(run.spec.unit.tenant)
    delivery = json.loads(await read_input(run.custody, tenant, run.ctx.delivery))
    sources = [
        r
        for r in delivery["items"]
        if r["binding"] == value["repository"]
        and r["source"] == "inputs"
        and r["placement"] != "absent"
    ]
    if len(sources) != 1:
        raise ValueError("Repository must come from one granted launch input.")
    payload = await read_input(run.custody, tenant, sources[0]["hash"])
    repository = json.loads(payload)
    if not isinstance(repository, dict):
        raise ValueError("Invalid repository binding.")
    manifest = await asyncio.to_thread(apply_change, repository, value, patch)
    await run.custody.put(tenant, patch, "text/x-diff")
    manifest["repository_hash"] = sources[0]["hash"]
    return manifest
