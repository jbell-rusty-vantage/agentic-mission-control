"""The one module that runs the `docker` command (10, 7.7).

Each call is a child process with a list of arguments, never a shell on the work process's side.
`DOCKER_HOST` is `MC_SANDBOX_DOCKER_HOST` where set; otherwise the machine's own engine.
"""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mission_control.application.ports.faults import ServiceUnavailable


@dataclass(frozen=True)
class Ran:
    code: int
    out: bytes
    err: bytes

    @property
    def text(self) -> str:
        return self.out.decode(errors="replace").strip()


class DockerCli:
    def __init__(
        self, environment: Mapping[str, str], host: str | None = None, binary: str = "docker"
    ) -> None:
        """`environment` is the process's own, given by `bootstrap/`; `host` is
        `MC_SANDBOX_DOCKER_HOST`."""
        self.binary = binary
        self.env = {**environment, **({"DOCKER_HOST": host} if host else {})}

    def run_sync(
        self, args: Sequence[str], stdin: bytes | None = None, bound: float | None = None
    ) -> Ran:
        try:
            done = subprocess.run(
                [self.binary, *args],
                input=stdin if stdin is not None else b"",
                capture_output=True,
                env=self.env,
                timeout=bound,
                check=False,
            )
        except FileNotFoundError as error:
            raise ServiceUnavailable("sandbox:docker") from error
        return Ran(done.returncode, done.stdout, done.stderr)

    async def run(
        self, args: Sequence[str], stdin: bytes | None = None, bound: float | None = None
    ) -> Ran:
        return await asyncio.to_thread(self.run_sync, args, stdin, bound)

    async def check(self, args: Sequence[str], stdin: bytes | None = None) -> Ran:
        ran = await self.run(args, stdin)
        if ran.code != 0:
            if b"Cannot connect to the Docker daemon" in ran.err or b"error during connect" in (
                ran.err
            ):
                raise ServiceUnavailable("sandbox:docker")
            raise DockerFailed(args, ran)
        return ran


class DockerFailed(Exception):
    def __init__(self, args: Sequence[str], ran: Ran) -> None:
        super().__init__(f"docker {' '.join(args[:3])}: {ran.err.decode(errors='replace')[-500:]}")
        self.ran = ran
