"""Daytona's sandbox provider: the `SandboxProvider` whose key is `daytona` (10, 7.6; F-READING).

The one module that imports the `daytona` SDK (read at `daytona` 2.9.0, its v2 API on Daytona
Cloud, `api.daytona.com`). Shaped as LangSmith's provider (7.9): the client is built at each call
from the tenant's secret `daytona_api_key`, resolved then, so the SDK never reads a key from the
process environment (R-10-71, R-10-73); an error of the SDK becomes a code without its text
(R-10-44). The SDK is asynchronous: provider calls run on the event loop; a handle's methods
block, so they send their work to the loop the handle was made on and wait for it.

A recipe is built once per tenant and recipe hash as a named Daytona image `mc-prepared-<t>-<r>`
(a Dockerfile build from the recipe's pinned image: the tool probe, the folders, `setup` as root
in `/workspace`); a sandbox is created from that image under the name `sandbox_id`, which is
Daytona's idempotency key too, so a repeated start finds the same sandbox (A2 step 4).

`start` returns no address: the exit plays no part. The network is Daytona's own
`network_policy`: locked is `block_all`; networked is `block_all` with the granted hosts as
`allow_domains`. No rule that adds a key is sent: `keys_outside` is absent (O-10-6).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import shlex
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal

from daytona import AsyncDaytona, DaytonaConfig
from daytona import v2 as dt

from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.sandbox_provisioner_port import (
    ArchiveTooLarge,
    CommandResult,
    ExitAccess,
    FileError,
    FileOut,
    RecipeFailed,
    SandboxGone,
)
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.sandbox.sandbox_rules import (
    MAX_OUTPUT_BYTES,
    MAX_RECIPE_SECONDS,
    SANDBOX_FOLDERS,
    SANDBOX_USER,
    SIZES,
    WORKSPACE,
    Recipe,
    SandboxRef,
    SandboxSpec,
    is_sandbox_id,
)
from mission_control.domain.surface.edge_types import TenantId

KEY = "daytona"
SECRET = "daytona_api_key"  # noqa: S105 (the secret's name, not a value)
API_HOST = "api.daytona.com"  # the host the key is sent to (the secret's `hosts`)
TOOLS = ("sh", "python3", "tar", "timeout", "mkdir", "chown")
TOOL_LIST = " ".join(TOOLS)
USER_NAME = "mc"  # the name of `SANDBOX_USER` in a prepared image
ARCHIVE = "/tmp/mc-workspace.tar.gz"
BOUND_PASSED = "[the command passed its bound of {timeout} seconds and was stopped]"
FAILED_MARK = "mc-recipe-failed:"
# A sandbox outlives no attempt: release deletes it. This bound deletes one a lost worker left
# behind (A4's sweep finds it first); a Deep Agents attempt is shorter (06, 15 min beaten).
LIFETIME_SECONDS = 6 * 3600
DISK_GIB = 10
BUILD_SECONDS = 2 * MAX_RECIPE_SECONDS
EGRESS_AUTHORITY = "/etc/rlp"  # where Daytona's egress filter keeps its authority (F-READING)
TRUST_EGRESS = (
    f"test -d {EGRESS_AUTHORITY} && chmod 0755 {EGRESS_AUTHORITY} && "
    f"find {EGRESS_AUTHORITY} -maxdepth 1 -name '*.pem' -exec chmod 0644 {{}} +"
)

type ResolveKey = Callable[[TenantId], Awaitable[str]]
type Client = Any  # `daytona.AsyncDaytonaV2Client`, an annotation-only name of the SDK


def _short(text: str, n: int) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:n]


def prepared_name(tenant: TenantId | str, recipe_hash: str) -> str:
    """`mc-prepared-<t>-<r>`: 16 hex of the tenant's SHA-256, 32 of the recipe's hash (7.7)."""
    recipe = recipe_hash.removeprefix("sha256:")[:32]
    return f"mc-prepared-{_short(str(tenant).lower(), 16)}-{recipe}"


def network_policy(spec: SandboxSpec) -> dict[str, Any]:
    """Locked: nothing leaves (`block_all`). Networked: only the granted hosts."""
    if spec.network == "networked" and spec.hosts:
        return {"block_all": True, "allow_domains": list(spec.hosts)}
    return {"block_all": True}


def resources(spec: SandboxSpec) -> dt.Resources:
    """The size, fixed: Daytona counts cores (two processors each) and GiB."""
    size = SIZES[spec.size]
    cores = size.processors / 2
    gib = size.memory_bytes / 1024**3
    return dt.Resources(
        cpu=cores, cpu_max=cores, memory=gib, memory_max=gib, disk=DISK_GIB, disk_max=DISK_GIB
    )


def builder(recipe: Recipe) -> dt.ImageBuilder:
    """The recipe as a Dockerfile build: the tool probe and folders first, then each `setup`
    command as root in `/workspace`, each marked so a failing one is named by its index."""
    folders = " ".join(SANDBOX_FOLDERS)
    image = dt.ImageBuilder.from_registry(recipe.image).run_commands(
        f"for t in {TOOL_LIST}; do command -v $t >/dev/null || "
        f"{{ echo '{FAILED_MARK}-1'; exit 3; }}; done",
        f"mkdir -p {folders} /etc/mc-exit && chown {SANDBOX_USER} {folders}",
        # Daytona names a sandbox's user; 10001 gets the name `mc` where the image has none.
        f"grep -q ':10001:' /etc/passwd || "
        f"echo '{USER_NAME}:x:10001:10001::{WORKSPACE}:/bin/sh' >> /etc/passwd; "
        f"grep -q ':10001:' /etc/group || echo '{USER_NAME}:x:10001:' >> /etc/group",
    )
    image = image.workdir(WORKSPACE)
    for index, command in enumerate(recipe.setup):
        quoted = shlex.quote(command)
        image = image.run_commands(f"sh -c {quoted} || {{ echo '{FAILED_MARK}{index}'; exit 1; }}")
    return image.run_commands(f"chown -R {SANDBOX_USER} {WORKSPACE}")


def fault(error: BaseException) -> Exception:
    """The SDK's errors as codes, never their text (R-10-44)."""
    if isinstance(
        error,
        dt.LimitExceededError | dt.RateLimitError | dt.ProjectBudgetExceededError
        | dt.OrgSuspendedError,
    ):  # fmt: skip
        return ProviderRefused("SANDBOX_UNAVAILABLE", "quota")
    return ServiceUnavailable("sandbox:daytona")


def _failed_index(log: str) -> int:
    for line in reversed(log.splitlines()):
        if FAILED_MARK in line:
            with contextlib.suppress(ValueError):
                return int(line.rsplit(FAILED_MARK, 1)[1].split()[0])
    return -1


class DaytonaSandbox:
    """The `SandboxProvider` whose key is `daytona`."""

    key = KEY

    def __init__(self, resolve_key: ResolveKey) -> None:
        self.resolve_key = resolve_key
        self.ids: dict[str, str] = {}  # sandbox_id -> Daytona's `sbx_…` id, learnt at start

    async def _call[T](self, tenant: TenantId, work: Callable[[Client], Awaitable[T]]) -> T:
        root = AsyncDaytona(DaytonaConfig(api_key=await self.resolve_key(tenant), shared_hub=False))
        try:
            return await work(root.v2)
        except (RecipeFailed, ProviderRefused, ServiceUnavailable, ArchiveTooLarge, SandboxGone):
            raise
        except dt.DaytonaError as error:
            raise fault(error) from None
        finally:
            with contextlib.suppress(Exception):
                await root.close()

    async def _boxes(self, v2: Client, tenant: TenantId, ref: SandboxRef) -> list[Any]:
        """The tenant's live sandboxes named `ref.id` (search is eventually consistent, so the
        id learnt at start is read first)."""
        known = self.ids.get(ref.id)
        if known is not None:
            try:
                box = await v2.get(known)
            except dt.NotFoundError:
                self.ids.pop(ref.id, None)
            else:
                if box.state not in ("destroyed", "destroying"):
                    return [box]
        found = await v2.find_by_name(ref.id)
        boxes = [b for b in found if (b.labels or {}).get("mc.tenant") == str(tenant)]
        if boxes:
            self.ids[ref.id] = boxes[0].id
        return boxes

    async def find(self, tenant: TenantId, ref: SandboxRef) -> Literal["running", "stopped"] | None:
        async def work(v2: Client) -> Literal["running", "stopped"] | None:
            boxes = await self._boxes(v2, tenant, ref)
            if not boxes:
                return None
            state = boxes[0].state
            if state in ("stopped", "stopping", "paused", "pausing"):
                return "stopped"
            return None if state == "error" else "running"

        return await self._call(tenant, work)

    async def prepared(self, tenant: TenantId, recipe_hash: Hash) -> str | None:
        name = prepared_name(tenant, recipe_hash)

        async def work(v2: Client) -> str | None:
            try:
                image = await v2.images.get(name)
            except dt.NotFoundError:
                return None
            if image.status == "ready":
                return name
            if image.status in ("failed", "error"):
                with contextlib.suppress(dt.DaytonaError):
                    await v2.images.delete(image.id)
            return None

        return await self._call(tenant, work)

    async def prepare(self, tenant: TenantId, recipe: Recipe, recipe_hash: Hash, build: str) -> str:
        """The recipe built as the named image `mc-prepared-<t>-<r>`. A build has a network and
        no secret, input or workspace (R-10-18). A name another build took is that image."""
        name = prepared_name(tenant, recipe_hash)

        async def work(v2: Client) -> str:
            try:
                image = await v2.images.build(builder(recipe), name=name)
            except dt.ImageNameTakenError:
                image = await v2.images.get(name)
            if image.status not in ("ready", "failed", "error"):
                image = await v2.images.get(image.id, wait="ready", timeout=BUILD_SECONDS)
            if image.status == "ready":
                return name
            logs: list[str] = []
            with contextlib.suppress(dt.DaytonaError):
                await v2.images.follow_build_logs(image.id, on_logs=logs.append, timeout=30)
            text = "".join(logs)
            with contextlib.suppress(dt.DaytonaError):
                await v2.images.delete(image.id)  # a failed name would refuse the next build
            raise RecipeFailed(_failed_index(text), text[-2000:])

        return await self._call(tenant, work)

    async def start(
        self, spec: SandboxSpec, prepared: str, exit_access: ExitAccess | None
    ) -> str | None:
        env = {"HOME": WORKSPACE, **dict(spec.env)}
        env["MC_GRANTED_SECRETS"] = ",".join(g.name for g in spec.secrets)
        labels = {"mc.tenant": str(spec.tenant), "mc.sandbox": spec.ref.id}
        if spec.application:
            labels["mc.application"] = spec.application

        async def work(v2: Client) -> None:
            try:
                box = await v2.create(
                    prepared, name=spec.ref.id, env=env, labels=labels,
                    resources=resources(spec), persistent=True, user=USER_NAME,
                    network_policy=network_policy(spec),
                    lifecycle_policy={"timeout_seconds": LIFETIME_SECONDS, "on_timeout": "delete"},
                    wait_seconds=MAX_RECIPE_SECONDS,
                )  # fmt: skip
            except dt.ConflictError:  # a repeat with other arguments: the sandbox of this id
                boxes = await self._boxes(v2, spec.tenant, spec.ref)
                if not boxes:
                    raise
                box = boxes[0]
            self.ids[spec.ref.id] = box.id
            if box.state != "started":
                await box.refresh_data()
            if box.state != "started":
                raise ServiceUnavailable("sandbox:daytona")
            if spec.network == "networked":
                # Daytona's egress filter re-signs TLS with its own authority, whose bundle the
                # sandbox's environment names (`SSL_CERT_FILE` and kin) but leaves root's alone.
                made = await box.exec(TRUST_EGRESS, user="root", timeout=90, execution_timeout=60)
                if made.exit_code != 0:
                    raise ServiceUnavailable("sandbox:daytona")

        await self._call(spec.tenant, work)
        return None

    async def stop(self, tenant: TenantId, ref: SandboxRef) -> None:
        async def work(v2: Client) -> None:
            for box in await self._boxes(v2, tenant, ref):
                await box.stop()

        await self._call(tenant, work)

    async def resume(self, tenant: TenantId, ref: SandboxRef) -> str | None:
        async def work(v2: Client) -> None:
            boxes = await self._boxes(v2, tenant, ref)
            if not boxes:
                raise SandboxGone(ref.id)
            box = boxes[0]
            if box.state in ("paused", "pausing"):
                await box.resume()
            elif box.state != "started":
                await box.start()

        await self._call(tenant, work)
        return None

    async def release(self, tenant: TenantId, ref: SandboxRef) -> None:
        async def work(v2: Client) -> None:
            for box in await self._boxes(v2, tenant, ref):
                with contextlib.suppress(dt.NotFoundError):
                    await box.delete()
            self.ids.pop(ref.id, None)

        await self._call(tenant, work)

    async def running(self, tenant: TenantId) -> tuple[str, ...]:
        """The names of the tenant's live sandboxes, by its label."""

        async def work(v2: Client) -> tuple[str, ...]:
            found: list[str] = []
            cursor = None
            while True:
                page = await v2.search(labels={"mc.tenant": str(tenant)}, limit=200, cursor=cursor)
                for box in page.items:
                    if box.name and is_sandbox_id(box.name) and box.state not in (
                        "destroyed", "destroying"
                    ):  # fmt: skip
                        found.append(box.name)
                cursor = page.next_cursor
                if not cursor:
                    return tuple(sorted(set(found)))

        return await self._call(tenant, work)

    def handle(self, tenant: TenantId, ref: SandboxRef) -> DaytonaHandle:
        return DaytonaHandle(ref, self, tenant, asyncio.get_running_loop())

    async def archive(self, tenant: TenantId, ref: SandboxRef, limit: int) -> bytes:
        return await self.handle(tenant, ref).with_box(lambda box: _archive(box, limit))

    async def unpack(self, tenant: TenantId, ref: SandboxRef, archive: bytes) -> None:
        await self.handle(tenant, ref).with_box(lambda box: _unpack(box, archive))


async def _sh(box: Any, command: str, bound: int) -> Any:
    """`bound` is the sandbox's own deadline; the wait allows it 30 seconds more."""
    return await box.exec(command, cwd=WORKSPACE, timeout=bound + 30, execution_timeout=bound)


async def _archive(box: Any, limit: int) -> bytes:
    command = f"tar -C {WORKSPACE} -czf {ARCHIVE} . && stat -c %s {ARCHIVE}"
    made = await _sh(box, command, MAX_RECIPE_SECONDS)
    if made.exit_code != 0:
        raise ServiceUnavailable("sandbox:daytona")
    if int(made.stdout.strip() or "0") > limit:
        raise ArchiveTooLarge
    data: bytes = await box.fs.read_bytes(ARCHIVE, max_response_bytes=limit + 1024)
    await _sh(box, f"rm -f {ARCHIVE}", 60)
    return data


async def _unpack(box: Any, archive: bytes) -> None:
    wrote = await box.fs.write_many({ARCHIVE: archive})
    if wrote.errors:
        raise ServiceUnavailable("sandbox:daytona")
    command = f"tar -C {WORKSPACE} -xzf {ARCHIVE} && rm -f {ARCHIVE}"
    made = await _sh(box, command, MAX_RECIPE_SECONDS)
    if made.exit_code != 0:
        raise ServiceUnavailable("sandbox:daytona")


class DaytonaHandle:
    """One live Daytona sandbox (7.6's `SandboxHandle`); its methods block."""

    def __init__(
        self, ref: SandboxRef, provider: DaytonaSandbox, tenant: TenantId,
        loop: asyncio.AbstractEventLoop,
    ) -> None:  # fmt: skip
        self.ref = ref
        self.provider = provider
        self.tenant = tenant
        self.loop = loop

    async def with_box[T](self, work: Callable[[Any], Awaitable[T]]) -> T:
        async def call(v2: Client) -> T:
            boxes = await self.provider._boxes(v2, self.tenant, self.ref)
            if not boxes:
                raise SandboxGone(self.ref.id)
            return await work(boxes[0])

        return await self.provider._call(self.tenant, call)

    def _block[T](self, work: Callable[[Any], Awaitable[T]]) -> T:
        return asyncio.run_coroutine_threadsafe(self.with_box(work), self.loop).result()

    def run(self, command: str, *, timeout: int) -> CommandResult:
        async def work(box: Any) -> CommandResult:
            try:
                result = await _sh(box, command, timeout)
            except dt.RequestTimeoutError:
                return CommandResult(BOUND_PASSED.format(timeout=timeout), None, False)
            if result.reason == "timed_out":
                return CommandResult(BOUND_PASSED.format(timeout=timeout), None, False)
            raw = (result.stdout + result.stderr).encode()
            text = raw[:MAX_OUTPUT_BYTES].decode(errors="ignore")
            return CommandResult(text, result.exit_code, len(raw) > MAX_OUTPUT_BYTES)

        return self._block(work)

    def put_files(self, files: Sequence[tuple[str, bytes]]) -> Sequence[FileError | None]:
        async def work(box: Any) -> list[FileError | None]:
            found: list[FileError | None] = []
            for path, content in files:
                if not path.startswith("/"):
                    found.append("invalid_path")
                    continue
                try:
                    wrote = await box.fs.write_many({path: content})
                    found.append("permission_denied" if wrote.errors else None)
                except dt.InvalidFilePathError:
                    found.append("invalid_path")
                except (dt.FileAccessDeniedError, dt.ForbiddenError, dt.BadRequestError):
                    found.append("permission_denied")
            return found

        return self._block(work)

    def get_files(self, paths: Sequence[str]) -> Sequence[FileOut]:
        async def work(box: Any) -> list[FileOut]:
            found: list[FileOut] = []
            for path in paths:
                if not path.startswith("/"):
                    found.append(FileOut(path, None, "invalid_path"))
                    continue
                try:
                    found.append(FileOut(path, await box.fs.read_bytes(path), None))
                except dt.FileNotFoundError:
                    found.append(FileOut(path, None, "file_not_found"))
                except dt.FileAccessDeniedError:
                    found.append(FileOut(path, None, "permission_denied"))
                except dt.DaytonaError:
                    info = None
                    with contextlib.suppress(dt.DaytonaError):
                        info = await box.fs.stat(path)
                    if info is not None and getattr(info, "is_dir", False):
                        found.append(FileOut(path, None, "is_directory"))
                    else:
                        raise
            return found

        return self._block(work)
