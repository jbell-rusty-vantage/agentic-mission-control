"""Mission Control's own sandbox provider, `docker` (10, 7.7).

A recipe is carried out once per tenant and recipe hash into a prepared image
`mc-prepared:<t>-<r>`; a sandbox is a container of that image named by its id, run as the user
10001 with no capability, a pids limit, the size's processors and memory, and, locked, no network
at all (`--network none`). Files go in and out through one fixed script of the adapter run by
`python3` inside the sandbox as its own user, so the sandbox's permissions decide what a file
tool may write and no file's bytes pass through a context window (R-10-47).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import ipaddress
import json
import tarfile
import time
from collections.abc import Sequence
from typing import Literal, cast

from mission_control.adapters.sandbox.docker_cli import DockerCli, DockerFailed
from mission_control.application.ports.faults import ServiceUnavailable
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

KEY = "docker"
# The networked start (7.7): the range the sandbox networks are cut from, and the files and
# variables by which a program in the sandbox finds the exit and trusts what it is shown.
DEFAULT_SUBNETS = "10.212.0.0/16"
SUBNET_TRIES = 32
EXIT_FOLDER = "/etc/mc-exit"
BUNDLE_FILE = f"{EXIT_FOLDER}/bundle.pem"
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")
BUNDLE_VARIABLES = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS")
TOOLS = ("sh", "python3", "tar", "timeout", "mkdir", "chown")
# Poll other workers' builds without holding a worker-wide mutex across unrelated recipes.
BUILD_POLL_SECONDS = 1
# One fixed script of the adapter (7.7): `put` writes files, `get` reads them, `archive` packs the
# workspace as a POSIX pax tar, `unpack` restores one. Requests and answers are JSON or a tar.
FILES_SCRIPT = r"""
import base64, io, json, os, sys, tarfile
mode = sys.argv[1]
def err(e):
    if isinstance(e, FileNotFoundError): return "file_not_found"
    if isinstance(e, IsADirectoryError): return "is_directory"
    if isinstance(e, PermissionError): return "permission_denied"
    return "invalid_path"
if mode == "layout":
    # Native, descriptor-relative operations. Never follow a reader-created symlink,
    # replace a different file or open a device as an ordinary attachment.
    import stat
    spec = json.load(sys.stdin)
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    def directory(path):
        fd = os.open("/workspace", flags)
        try:
            for part in path:
                if part in ("", ".", "..") or "/" in part or "\\" in part:
                    raise ValueError("invalid component")
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            return fd
        except BaseException:
            os.close(fd)
            raise
    for folder in spec["directories"]:
        os.close(directory(folder.split("/")))
    for path, raw in spec["files"]:
        *parents, name = path.split("/")
        if name in ("", ".", "..") or "\\" in name:
            raise ValueError("invalid file")
        data = base64.b64decode(raw, validate=True)
        fd = directory(parents)
        try:
            try:
                target = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=fd)
            except FileExistsError:
                target = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(target, "rb") as stream:
                    regular = stat.S_ISREG(os.fstat(target).st_mode)
                    if not regular or stream.read(len(data)+1) != data:
                        raise ValueError("workspace collision")
            else:
                with os.fdopen(target, "wb") as stream:
                    stream.write(data)
        finally:
            os.close(fd)
    json.dump(True, sys.stdout)
elif mode == "put":
    out = []
    for path, data in json.load(sys.stdin)["files"]:
        try:
            if not path.startswith("/") or "\0" in path:
                raise ValueError(path)
            os.makedirs(os.path.dirname(path) or "/", exist_ok=True)
            with open(path, "wb") as f:
                f.write(base64.b64decode(data))
            out.append(None)
        except Exception as e:
            out.append(err(e))
    json.dump(out, sys.stdout)
elif mode == "get":
    out = []
    for path in json.load(sys.stdin)["paths"]:
        try:
            if not path.startswith("/"):
                raise ValueError(path)
            with open(path, "rb") as f:
                out.append({"content": base64.b64encode(f.read()).decode()})
        except Exception as e:
            out.append({"error": err(e)})
    json.dump(out, sys.stdout)
elif mode == "list":
    root = sys.argv[2]
    found = []
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") or
                         (base == "/workspace/firecrawl" and d == ".artifacts"))
        for name in sorted(names):
            if not name.startswith("."):
                p = os.path.join(base, name)
                if os.path.isfile(p) and not os.path.islink(p):
                    found.append([p, os.path.getsize(p)])
    json.dump(found, sys.stdout)
elif mode == "archive":
    limit = int(sys.argv[2])
    buf = io.BytesIO()
    root = "/workspace"
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        members = []
        for base, dirs, names in os.walk(root):
            for name in dirs + names:
                members.append(os.path.join(base, name))
        for p in sorted(members, key=lambda m: os.path.relpath(m, root).encode()):
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                target = os.path.realpath(p)
                if not (target + "/").startswith(root + "/"):
                    continue
            elif not (os.path.isfile(p) or os.path.isdir(p)):
                continue
            info = tar.gettarinfo(p, arcname=rel)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if info.isfile():
                with open(p, "rb") as f:
                    tar.addfile(info, f)
            else:
                tar.addfile(info)
            if buf.tell() > limit:
                sys.exit(3)
    sys.stdout.buffer.write(buf.getvalue())
elif mode == "unpack":
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode="r") as tar:
        tar.extractall("/workspace", filter="data")
"""


def _short(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def prepared_tag(tenant: TenantId | str, recipe_hash: Hash) -> str:
    return f"mc-prepared:{_short(str(tenant))[:16]}-{recipe_hash.removeprefix('sha256:')[:32]}"


class DockerHandle:
    def __init__(self, cli: DockerCli, ref: SandboxRef) -> None:
        self.cli = cli
        self.ref = ref

    def _exec(self, args: Sequence[str], stdin: bytes | None, timeout: float | None) -> bytes:
        ran = self.cli.run_sync(
            ["exec", "-i", "-u", SANDBOX_USER, "-w", WORKSPACE, self.ref.id, *args],
            stdin,
            timeout,
        )
        if ran.code != 0 and b"No such container" in ran.err:
            raise SandboxGone(self.ref.id)
        if ran.code != 0 and b"is not running" in ran.err:
            raise SandboxGone(self.ref.id)
        if ran.code != 0:
            raise DockerFailed(args, ran)
        return ran.out

    def run(self, command: str, *, timeout: int) -> CommandResult:
        ran = self.cli.run_sync(
            [
                "exec",
                "-i",
                "-u",
                SANDBOX_USER,
                "-w",
                WORKSPACE,
                self.ref.id,
                "timeout",
                "-s",
                "KILL",
                str(timeout),
                "sh",
                "-c",
                "exec 2>&1\n" + command,
            ],
            None,
            timeout + 30,
        )
        if ran.code != 0 and (b"No such container" in ran.err or b"is not running" in ran.err):
            raise SandboxGone(self.ref.id)
        data = ran.out + ran.err
        truncated = len(data) > MAX_OUTPUT_BYTES
        output = data[:MAX_OUTPUT_BYTES].decode(errors="replace")
        if ran.code == 137:
            output += f"\n[the command passed its bound of {timeout} seconds and was stopped]"
        return CommandResult(output, ran.code, truncated)

    def _script(self, args: Sequence[str], request: object) -> object:
        out = self._exec(["python3", "-c", FILES_SCRIPT, *args], json.dumps(request).encode(), 600)
        return json.loads(out)

    def put_files(self, files: Sequence[tuple[str, bytes]]) -> Sequence[FileError | None]:
        if not files:
            return []
        request = {"files": [[p, base64.b64encode(d).decode()] for p, d in files]}
        return cast(list[FileError | None], self._script(["put"], request))

    def get_files(self, paths: Sequence[str]) -> Sequence[FileOut]:
        if not paths:
            return []
        answers = cast(list[dict[str, str]], self._script(["get"], {"paths": list(paths)}))
        return [
            FileOut(p, base64.b64decode(a["content"]), None)
            if "content" in a
            else FileOut(p, None, cast(FileError, a["error"]))
            for p, a in zip(paths, answers, strict=True)
        ]

    def list_files(self, root: str) -> Sequence[tuple[str, int]]:
        found = cast(list[list[object]], self._script(["list", root], {}))
        return [(str(p), int(cast(int, s))) for p, s in found]

    def place_layout(self, directories: Sequence[str], files: Sequence[tuple[str, bytes]]) -> None:
        """Create managed workspace entries without replacing prior work on replay."""
        request = {
            "directories": list(directories),
            "files": [[path, base64.b64encode(data).decode()] for path, data in files],
        }
        try:
            self._script(["layout"], request)
        except DockerFailed as error:
            raise ValueError("sandbox refused workspace files") from error


class DockerSandbox:
    key = KEY

    def __init__(self, cli: DockerCli, subnets: str = DEFAULT_SUBNETS) -> None:
        self.cli = cli
        self.subnets = subnets

    async def find(self, tenant: TenantId, ref: SandboxRef) -> Literal["running", "stopped"] | None:
        ran = await self.cli.run(["inspect", "--type", "container", "-f", "{{.State.Running}}",
                                  ref.id])  # fmt: skip
        if ran.code != 0:
            return None
        return "running" if ran.text == "true" else "stopped"

    async def prepared(self, tenant: TenantId, recipe_hash: Hash) -> str | None:
        tag = prepared_tag(tenant, recipe_hash)
        ran = await self.cli.run(["image", "inspect", "-f", "{{.Id}}", tag])
        return tag if ran.code == 0 else None

    async def prepare(self, tenant: TenantId, recipe: Recipe, recipe_hash: Hash, build: str) -> str:
        """Claim a cold recipe by Docker name, and work only through the winning container ID."""
        tag = prepared_tag(tenant, recipe_hash)
        name = "mc-prepare-" + tag.removeprefix("mc-prepared:")
        if await self.prepared(tenant, recipe_hash):
            return tag
        started = time.monotonic()
        present = await self.cli.run(["image", "inspect", "-f", "{{.Id}}", recipe.image])
        if present.code != 0:
            pulled = await self.cli.run(["pull", recipe.image], bound=MAX_RECIPE_SECONDS)
            if pulled.code != 0:
                raise RecipeFailed(-1, pulled.err.decode(errors="replace")[-2000:])
        while time.monotonic() - started < MAX_RECIPE_SECONDS:
            if await self.prepared(tenant, recipe_hash):
                return tag
            if await self._builder_busy(name):
                await asyncio.sleep(BUILD_POLL_SECONDS)
                continue
            claim = await self.cli.run(
                ["run", "-d", "--name", name, "--label", f"mc.build={build}", "--user", "0:0",
                 "--entrypoint", "sleep", recipe.image, "infinity"],
            )  # fmt: skip
            if claim.code != 0:
                # Several workers can observe an empty name. Only the winner owns its cleanup.
                if await self.prepared(tenant, recipe_hash):
                    return tag
                if await self._builder_busy(name) or b"Conflict." in claim.err:
                    await asyncio.sleep(BUILD_POLL_SECONDS)
                    continue
                raise RecipeFailed(-1, claim.err.decode(errors="replace")[-2000:])
            container = claim.text
            try:
                # A previous owner may have committed between our lookup and successful claim.
                if not await self.prepared(tenant, recipe_hash):
                    await self._build(recipe, tag, container, started)
                return tag
            finally:
                await self.cli.run(["rm", "-f", container])
        raise RecipeFailed(-1, "timed out waiting for the prepared image")

    async def _builder_busy(self, name: str) -> bool:
        """A stale worker may be reclaimed only by the ID observed with its timestamp."""
        format_line = '{{.Id}} {{.Created}} {{index .Config.Labels "mc.build"}}'
        found = await self.cli.run(["inspect", "--type", "container", "-f", format_line, name])
        if found.code != 0:
            return False
        container, _, details = found.text.partition(" ")
        created, _, owner = details.partition(" ")
        age = _age_seconds(created)
        if owner in ("", "<no value>") or age is None:
            raise RecipeFailed(-1, "unrecognized recipe builder")
        if age > MAX_RECIPE_SECONDS:
            await self.cli.run(["rm", "-f", container])
        return True

    async def _build(self, recipe: Recipe, tag: str, name: str, started: float) -> None:
        def left() -> float:
            remaining = MAX_RECIPE_SECONDS - (time.monotonic() - started)
            if remaining <= 0:
                raise RecipeFailed(-1, "the recipe passed its time bound")
            return remaining

        probe = "for t in " + " ".join(TOOLS) + "; do command -v $t >/dev/null || echo $t; done"
        ran = await self.cli.run(["exec", name, "sh", "-c", probe], bound=left())
        if ran.code != 0 or ran.text:
            raise RecipeFailed(-1, "the image lacks: " + (ran.text or ran.err.decode()))
        folders = " ".join(SANDBOX_FOLDERS)
        ran = await self.cli.run(
            ["exec", name, "sh", "-c",
             f"mkdir -p {folders} /etc/mc-exit && chown {SANDBOX_USER} {folders}"],
            bound=left(),
        )  # fmt: skip
        if ran.code != 0:
            raise RecipeFailed(-1, ran.err.decode(errors="replace")[-2000:])
        for index, command in enumerate(recipe.setup):
            ran = await self.cli.run(
                ["exec", "-w", WORKSPACE, name, "sh", "-c", "exec 2>&1\n" + command], bound=left()
            )
            if ran.code != 0:
                tail = (ran.out + ran.err).decode(errors="replace")[-2000:]
                raise RecipeFailed(index, tail)
        ran = await self.cli.run(["exec", name, "chown", "-R", SANDBOX_USER, WORKSPACE])
        if ran.code != 0:
            raise RecipeFailed(-1, ran.err.decode(errors="replace")[-2000:])
        ran = await self.cli.run(
            ["commit", "--change", f"WORKDIR {WORKSPACE}", "--change", f"USER {SANDBOX_USER}",
             name, tag],
        )  # fmt: skip
        if ran.code != 0:
            raise RecipeFailed(-1, ran.err.decode(errors="replace")[-2000:])

    async def start(
        self, spec: SandboxSpec, prepared: str, exit_access: ExitAccess | None
    ) -> str | None:
        if spec.network == "networked" and exit_access is None:
            # A networked sandbox reaches out through the exit alone (R-10-24): none, no start.
            raise ServiceUnavailable("sandbox:docker")
        size = SIZES[spec.size]
        env: list[str] = ["-e", f"HOME={WORKSPACE}"]
        for name, value in spec.env:
            env += ["-e", f"{name}={value}"]
        env += ["-e", "MC_GRANTED_SECRETS=" + ",".join(g.name for g in spec.secrets)]
        network = "none"
        if spec.network == "networked" and exit_access is not None:
            network = await self._network(spec.ref)
            await self._join_exit(network, exit_access.container)
            for name in PROXY_VARIABLES:
                env += ["-e", f"{name}={exit_access.proxy_url}"]
            env += ["-e", "NODE_USE_ENV_PROXY=1"]
            for name in BUNDLE_VARIABLES:
                env += ["-e", f"{name}={BUNDLE_FILE}"]
        args = [
            "create", "--name", spec.ref.id, "--network", network,
            "--user", SANDBOX_USER, "--workdir", WORKSPACE,
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "512",
            "--memory", str(size.memory_bytes), "--cpus", str(size.processors),
            "--label", f"mc.tenant={spec.tenant}", "--label", f"mc.sandbox={spec.ref.id}",
            "--label", f"mc.application={spec.application}",
            *env, "--entrypoint", "sleep", prepared, "infinity",
        ]  # fmt: skip
        ran = await self.cli.run(args)
        if ran.code != 0 and b"already in use" not in ran.err:
            raise DockerFailed(args, ran)
        if network == "none" or exit_access is None:
            await self.cli.check(["start", spec.ref.id])
            return None
        await self._copy(
            spec.ref,
            (("bundle.pem", exit_access.bundle_pem), ("authority.pem", exit_access.authority_pem)),
        )
        await self.cli.check(["start", spec.ref.id])
        return await self._address(spec.ref, network)

    # ---------------------------------------------------------- the networked start (7.7, MCB-30)

    async def _network(self, ref: SandboxRef) -> str:
        """`docker network create --internal --subnet <a /29> mc-net-<id>`: the /29 numbered by the
        first 4 bytes of the id's SHA-256 modulo the count, the next on an overlap, 32 tries."""
        name = f"mc-net-{ref.id}"
        if (await self.cli.run(["network", "inspect", name])).code == 0:
            return name
        blocks = list(ipaddress.ip_network(self.subnets).subnets(new_prefix=29))
        first = int.from_bytes(hashlib.sha256(ref.id.encode()).digest()[:4], "big") % len(blocks)
        for step in range(SUBNET_TRIES):
            block = blocks[(first + step) % len(blocks)]
            args = ["network", "create", "--internal", "--subnet", str(block),
                    "--label", f"mc.sandbox={ref.id}", name]  # fmt: skip
            ran = await self.cli.run(args)
            if ran.code == 0 or b"already exists" in ran.err:
                return name
            if b"overlap" not in ran.err.lower():
                raise DockerFailed(args, ran)
        raise ServiceUnavailable("sandbox:docker")

    async def _join_exit(self, network: str, container: str) -> None:
        """The exit joins the sandbox's own network as `mc-exit`, its only other member."""
        args = ["network", "connect", "--alias", "mc-exit", network, container]
        ran = await self.cli.run(args)
        if ran.code != 0 and b"already exists" not in ran.err:
            raise DockerFailed(args, ran)

    async def _copy(self, ref: SandboxRef, files: Sequence[tuple[str, bytes]]) -> None:
        """`docker cp -` of a tar read from standard input into `/etc/mc-exit` of the created
        container, each file readable by the sandbox's user and written by none (7.7)."""
        buffer = io.BytesIO()
        with tarfile.TarFile(fileobj=buffer, mode="w") as archive:
            for name, data in files:
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o444
                archive.addfile(info, io.BytesIO(data))
        await self.cli.check(["cp", "-", f"{ref.id}:{EXIT_FOLDER}"], buffer.getvalue())

    async def _address(self, ref: SandboxRef, network: str) -> str:
        """The sandbox's address on its own network: the address the exit sees it by."""
        ran = await self.cli.check(
            ["inspect", "--format", "{{json .NetworkSettings.Networks}}", ref.id]
        )
        found = json.loads(ran.text or "{}") or {}
        address = str((found.get(network) or {}).get("IPAddress") or "")
        if not address:
            raise ServiceUnavailable("sandbox:docker")
        return address

    async def stop(self, tenant: TenantId, ref: SandboxRef) -> None:
        await self.cli.check(["stop", "-t", "10", ref.id])

    async def resume(self, tenant: TenantId, ref: SandboxRef) -> str | None:
        await self.cli.check(["start", ref.id])
        network = f"mc-net-{ref.id}"
        if (await self.cli.run(["network", "inspect", network])).code != 0:
            return None
        return await self._address(ref, network)

    async def release(self, tenant: TenantId, ref: SandboxRef) -> None:
        await self.cli.run(["rm", "-f", "-v", ref.id])
        network = f"mc-net-{ref.id}"
        if (await self.cli.run(["network", "inspect", network])).code == 0:
            # The exit's join first: a network with a member left is not removed.
            for member in await self._members(network):
                await self.cli.run(["network", "disconnect", "--force", network, member])
            await self.cli.run(["network", "rm", network])

    async def _members(self, network: str) -> list[str]:
        ran = await self.cli.run(
            ["network", "inspect", "--format", "{{json .Containers}}", network]
        )
        if ran.code != 0:
            return []
        found = json.loads(ran.text or "{}") or {}
        return [str(member.get("Name")) for member in found.values() if member.get("Name")]

    async def running(self, tenant: TenantId) -> tuple[str, ...]:
        ran = await self.cli.check(
            ["ps", "-a", "--filter", f"label=mc.tenant={tenant}", "--format", "{{.Names}}"]
        )
        return tuple(n for n in ran.text.splitlines() if is_sandbox_id(n.strip()))

    async def scopes(self) -> set[tuple[str, str]]:
        """The (tenant, application) labels of every sandbox the engine holds."""
        ran = await self.cli.check(
            ["ps", "-a", "--filter", "label=mc.sandbox", "--format",
             '{{.Label "mc.tenant"}} {{.Label "mc.application"}}'],
        )  # fmt: skip
        return {
            (parts[0], parts[1])
            for line in ran.text.splitlines()
            if len(parts := line.split()) == 2
        }

    def handle(self, tenant: TenantId, ref: SandboxRef) -> DockerHandle:
        return DockerHandle(self.cli, ref)

    async def archive(self, tenant: TenantId, ref: SandboxRef, limit: int) -> bytes:
        ran = await self.cli.run(
            ["exec", "-i", "-u", SANDBOX_USER, ref.id, "python3", "-c", FILES_SCRIPT, "archive",
             str(limit)],
        )  # fmt: skip
        if ran.code == 3:
            raise ArchiveTooLarge(ref.id)
        if ran.code != 0:
            raise SandboxGone(ref.id)
        return ran.out

    async def unpack(self, tenant: TenantId, ref: SandboxRef, archive: bytes) -> None:
        ran = await self.cli.run(
            ["exec", "-i", "-u", SANDBOX_USER, ref.id, "python3", "-c", FILES_SCRIPT, "unpack"],
            archive,
        )
        if ran.code != 0:
            raise SandboxGone(ref.id)


def _age_seconds(stamp: str) -> float | None:
    from datetime import UTC, datetime

    try:
        text = stamp.strip().rstrip("Z").split(".")[0]
        then = datetime.fromisoformat(text).replace(tzinfo=UTC)
    except ValueError:
        return None
    return (datetime.now(UTC) - then).total_seconds()
