"""LangSmith's sandbox provider (10, 7.9): the `SandboxProvider` whose key is `langsmith`.

The one module that imports `langsmith.sandbox` (read at `langsmith` 0.16.3; D-READING). The client
is built at each call from the tenant's secret `langsmith_api_key`, resolved then, and the endpoint
of `MC_LANGSMITH_ENDPOINT`: both are always given, so the package reads neither from the environment
(R-10-71, R-10-73). The package's calls block, so each is made in a thread; a handle's methods block
already, and run in a thread their caller chose, where the key is resolved on the event loop the
handle was made on. An error of the client becomes a code without its text (R-10-44).

`start` returns no address: the exit plays no part. The network is LangSmith's own
`access_control`: locked is an empty `allow_list`; networked is the granted hosts. No rule that adds
a key is sent (O-10-6). While the organisation's egress is LangSmith's restricted default, that
policy replaces this list, so the two network cells stay `documented` (7.9, item 1).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal

from langsmith import sandbox as ls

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

KEY = "langsmith"
SECRET = "langsmith_api_key"  # noqa: S105 (the secret's name, not a value)
DEFAULT_ENDPOINT = "https://api.smith.langchain.com/api/v2/sandboxes"
LANGSMITH_FS_BYTES = 8 * 1024**3
IDLE_TTL_SECONDS = 3600
DELETE_AFTER_STOP_SECONDS = 86400
TOOLS = ("sh", "python3", "tar", "timeout", "mkdir", "chown")
TOOL_LIST = " ".join(TOOLS)
SHELL = "/bin/sh"
ARCHIVE = "/tmp/mc-workspace.tar.gz"
BOUND_PASSED = "[the command passed its bound of {timeout} seconds and was stopped]"
# A name the service already holds.
TAKEN = (ls.ResourceNameConflictError, ls.ResourceAlreadyExistsError)

type ResolveKey = Callable[[TenantId], Awaitable[str]]


def _short(text: str, n: int) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:n]


def prepared_name(tenant: TenantId | str, recipe_hash: str) -> str:
    """`mc-prepared-<t>-<r>`: 16 hex of the tenant's SHA-256, 32 of the recipe's hash (7.7)."""
    recipe = recipe_hash.removeprefix("sha256:")[:32]
    return f"mc-prepared-{_short(str(tenant).lower(), 16)}-{recipe}"


def network_config(spec: SandboxSpec) -> dict[str, Any]:
    """Locked: an empty `allow_list`. Networked: the granted hosts; `*.x` matches as
    `host_matches` does, not `x` itself, as LangSmith's pattern syntax states."""
    hosts = list(spec.hosts) if spec.network == "networked" else []
    return {"access_control": {"allow_list": hosts}}


def fault(error: BaseException) -> Exception:
    """The package's errors as codes, never their text (R-10-44)."""
    if isinstance(error, ls.QuotaExceededError):
        return ProviderRefused("SANDBOX_UNAVAILABLE", "quota")
    return ServiceUnavailable("sandbox:langsmith")


class LangSmithSandbox:
    """The `SandboxProvider` whose key is `langsmith`."""

    key = KEY

    def __init__(self, resolve_key: ResolveKey, endpoint: str = DEFAULT_ENDPOINT) -> None:
        self.resolve_key = resolve_key
        self.endpoint = endpoint

    async def client(self, tenant: TenantId) -> ls.SandboxClient:
        return ls.SandboxClient(api_key=await self.resolve_key(tenant), api_endpoint=self.endpoint)

    async def _call[T](self, tenant: TenantId, work: Callable[[ls.SandboxClient], T]) -> T:
        client = await self.client(tenant)
        try:
            return await asyncio.to_thread(work, client)
        except (RecipeFailed, ProviderRefused, ServiceUnavailable, ArchiveTooLarge):
            raise
        except ls.SandboxClientError as error:
            raise fault(error) from None
        finally:
            client.close()

    async def find(self, tenant: TenantId, ref: SandboxRef) -> Literal["running", "stopped"] | None:
        def work(client: ls.SandboxClient) -> Literal["running", "stopped"] | None:
            try:
                box = client.get_sandbox(ref.id)
            except ls.ResourceNotFoundError:
                return None
            return "stopped" if str(getattr(box, "status", "")).lower() == "stopped" else "running"

        return await self._call(tenant, work)

    async def prepared(self, tenant: TenantId, recipe_hash: Hash) -> str | None:
        name = prepared_name(tenant, recipe_hash)

        def work(client: ls.SandboxClient) -> str | None:
            try:
                client.get_snapshot(name)
            except ls.ResourceNotFoundError:
                return None
            return name

        return await self._call(tenant, work)

    async def prepare(self, tenant: TenantId, recipe: Recipe, recipe_hash: Hash, build: str) -> str:
        """The image's snapshot, a build sandbox from it, the tools, folders and `setup` as root,
        the captured snapshot under `mc-prepared-<t>-<r>`, and the build sandbox deleted. A build
        has a network and no secret, input or workspace (R-10-18)."""
        name = prepared_name(tenant, recipe_hash)
        image_snapshot = f"mc-image-{_short(recipe.image, 32)}"
        builder = name.replace("mc-prepared-", "mc-prepare-", 1)

        def work(client: ls.SandboxClient) -> str:
            with contextlib.suppress(*TAKEN):  # a name already taken is that snapshot (case)
                client.create_snapshot(
                    image_snapshot, recipe.image, LANGSMITH_FS_BYTES, timeout=MAX_RECIPE_SECONDS
                )
            try:
                box = client.create_sandbox(
                    snapshot=image_snapshot, name=builder, fs_capacity_bytes=LANGSMITH_FS_BYTES,
                    idle_ttl_seconds=600, delete_after_stop_seconds=600,
                    timeout=MAX_RECIPE_SECONDS, run_config=ls.RunConfig(user="root", work_dir="/"),
                    labels={"mc.tenant": str(tenant), "mc.build": build},
                )  # fmt: skip
            except TAKEN:
                box = client.get_sandbox(builder)  # another caller's build (case)
            try:
                folders = " ".join(SANDBOX_FOLDERS)
                _step(
                    box,
                    f"for t in {TOOL_LIST}; do command -v $t >/dev/null || exit 3; done",
                    "/",
                    -1,
                )
                _step(
                    box,
                    f"mkdir -p {folders} /etc/mc-exit && chown {SANDBOX_USER} {folders}",
                    "/",
                    -1,
                )
                for index, command in enumerate(recipe.setup):
                    _step(box, command, WORKSPACE, index)
                _step(box, f"chown -R {SANDBOX_USER} {WORKSPACE}", "/", -1)
                with contextlib.suppress(*TAKEN):  # another build finished; its snapshot is used
                    client.capture_snapshot(builder, name, timeout=MAX_RECIPE_SECONDS)
            finally:
                with contextlib.suppress(ls.ResourceNotFoundError):
                    client.delete_sandbox(builder)
            return name

        return await self._call(tenant, work)

    async def start(
        self, spec: SandboxSpec, prepared: str, exit_access: ExitAccess | None
    ) -> str | None:
        size = SIZES[spec.size]
        env = dict(spec.env)
        env["MC_GRANTED_SECRETS"] = ",".join(g.name for g in spec.secrets)

        def work(client: ls.SandboxClient) -> None:
            with contextlib.suppress(*TAKEN):  # a repeat: A2 step 4 finds the sandbox of this id
                client.create_sandbox(
                    snapshot=prepared, name=spec.ref.id, vcpus=size.processors,
                    mem_bytes=size.memory_bytes, fs_capacity_bytes=LANGSMITH_FS_BYTES,
                    persistent=True, idle_ttl_seconds=IDLE_TTL_SECONDS,
                    delete_after_stop_seconds=DELETE_AFTER_STOP_SECONDS,
                    labels={"mc.tenant": str(spec.tenant), "mc.sandbox": spec.ref.id},
                    run_config=ls.RunConfig(user=SANDBOX_USER, work_dir=WORKSPACE, env_vars=env),
                    proxy_config=network_config(spec),
                )  # fmt: skip

        await self._call(spec.tenant, work)
        return None

    async def stop(self, tenant: TenantId, ref: SandboxRef) -> None:
        await self._call(tenant, lambda client: client.stop_sandbox(ref.id))

    async def resume(self, tenant: TenantId, ref: SandboxRef) -> str | None:
        await self._call(tenant, lambda client: client.start_sandbox(ref.id))
        return None

    async def release(self, tenant: TenantId, ref: SandboxRef) -> None:
        def work(client: ls.SandboxClient) -> None:
            with contextlib.suppress(ls.ResourceNotFoundError):
                client.delete_sandbox(ref.id)

        await self._call(tenant, work)

    async def running(self, tenant: TenantId) -> tuple[str, ...]:
        """The names that carry the tenant's label, filtered here (case)."""

        def work(client: ls.SandboxClient) -> tuple[str, ...]:
            found = []
            for box in client.list_sandboxes():
                labels = getattr(box, "labels", None) or {}
                if labels.get("mc.tenant") == str(tenant) and is_sandbox_id(box.name):
                    found.append(box.name)
            return tuple(found)

        return await self._call(tenant, work)

    def handle(self, tenant: TenantId, ref: SandboxRef) -> LangSmithHandle:
        return LangSmithHandle(ref, self, tenant, asyncio.get_running_loop())

    async def archive(self, tenant: TenantId, ref: SandboxRef, limit: int) -> bytes:
        return await asyncio.to_thread(self.handle(tenant, ref).archive, limit)

    async def unpack(self, tenant: TenantId, ref: SandboxRef, archive: bytes) -> None:
        await asyncio.to_thread(self.handle(tenant, ref).unpack, archive)


def _step(box: ls.Sandbox, command: str, cwd: str, index: int) -> None:
    result = box.run(command, timeout=MAX_RECIPE_SECONDS, shell=SHELL, cwd=cwd)
    if result.exit_code != 0:
        raise RecipeFailed(index, (result.stdout + result.stderr)[-2000:])


class LangSmithHandle:
    """One live LangSmith sandbox (7.6's `SandboxHandle`); its methods block."""

    def __init__(
        self,
        ref: SandboxRef,
        provider: LangSmithSandbox,
        tenant: TenantId,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        self.ref = ref
        self.provider = provider
        self.tenant = tenant
        self.loop = loop

    def _with_box[T](self, work: Callable[[ls.Sandbox], T]) -> T:
        client = asyncio.run_coroutine_threadsafe(
            self.provider.client(self.tenant), self.loop
        ).result()
        try:
            try:
                box = client.get_sandbox(self.ref.id)
            except ls.ResourceNotFoundError:
                raise SandboxGone(self.ref.id) from None
            return work(box)
        except (SandboxGone, ArchiveTooLarge, ServiceUnavailable):
            raise
        except ls.SandboxClientError as error:
            raise fault(error) from None
        finally:
            client.close()

    def run(self, command: str, *, timeout: int) -> CommandResult:
        def work(box: ls.Sandbox) -> CommandResult:
            try:
                result = box.run(command, timeout=timeout, idle_timeout=timeout, shell=SHELL)
            except ls.CommandTimeoutError:
                return CommandResult(BOUND_PASSED.format(timeout=timeout), None, False)
            raw = (result.stdout + result.stderr).encode()
            text = raw[:MAX_OUTPUT_BYTES].decode(errors="ignore")
            return CommandResult(text, result.exit_code, len(raw) > MAX_OUTPUT_BYTES)

        return self._with_box(work)

    def put_files(self, files: Sequence[tuple[str, bytes]]) -> Sequence[FileError | None]:
        def work(box: ls.Sandbox) -> list[FileError | None]:
            found: list[FileError | None] = []
            for path, content in files:
                if not path.startswith("/"):
                    found.append("invalid_path")
                    continue
                try:
                    box.write(path, content)
                    found.append(None)
                except ls.SandboxClientError:
                    found.append("permission_denied")
            return found

        return self._with_box(work)

    def get_files(self, paths: Sequence[str]) -> Sequence[FileOut]:
        def work(box: ls.Sandbox) -> list[FileOut]:
            found: list[FileOut] = []
            for path in paths:
                if not path.startswith("/"):
                    found.append(FileOut(path, None, "invalid_path"))
                    continue
                try:
                    found.append(FileOut(path, box.read(path), None))
                except ls.ResourceNotFoundError:
                    found.append(FileOut(path, None, "file_not_found"))
                except ls.SandboxClientError as error:
                    if "is a directory" not in str(error):
                        raise
                    found.append(FileOut(path, None, "is_directory"))
            return found

        return self._with_box(work)

    def archive(self, limit: int) -> bytes:
        def work(box: ls.Sandbox) -> bytes:
            command = f"tar -C {WORKSPACE} -czf {ARCHIVE} . && stat -c %s {ARCHIVE}"
            made = box.run(command, timeout=MAX_RECIPE_SECONDS, shell=SHELL)
            if made.exit_code != 0:
                raise ServiceUnavailable("sandbox:langsmith")
            if int(made.stdout.strip() or "0") > limit:
                raise ArchiveTooLarge
            return box.read(ARCHIVE)

        return self._with_box(work)

    def unpack(self, archive: bytes) -> None:
        def work(box: ls.Sandbox) -> None:
            box.write(ARCHIVE, archive)
            command = f"tar -C {WORKSPACE} -xzf {ARCHIVE} && rm -f {ARCHIVE}"
            made = box.run(command, timeout=MAX_RECIPE_SECONDS, shell=SHELL)
            if made.exit_code != 0:
                raise ServiceUnavailable("sandbox:langsmith")

        self._with_box(work)
