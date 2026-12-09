"""The exit's case set (10, 18.6): one case for each row of 7.8's table, on the pinned mitmproxy.

Run: `uv run python tests/conformance/sandbox/exit/exit_cases.py`. It decides that the library gives
each step: the exit's own addon and proxy (`adapters/sandbox/exit/`) are run on 127.0.0.1 with the
fixture server (`tests/conformance/fixtures/exit_fixture_server.py`, the walks' file 4) as both
fixture hosts, and a client that sends through the proxy as a sandbox's tools do. What the exit
reads from the database is given by a store of the case's own, the rows a sandbox would hold, so
that every row of the table is reached without a run; the walks of 18.3 hold the same steps on
the stack. Writes `src/mission_control/domain/sandbox/table_data/evidence/docker/exit.json` when
every case passes; a case that fails prints its row and exits 1.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import certifi
import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from mission_control.adapters.sandbox.exit.exit_proxy import (
    ExitAddon,
    ExitSettings,
    SandboxAtAddress,
    serve_exit,
)
from mission_control.application.ports.faults import StoreUnavailable
from mission_control.domain.sandbox.sandbox_rules import SecretGrant

ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = ROOT / "src/mission_control/domain/sandbox/table_data/evidence/docker/exit.json"
SERVER = ROOT / "tests/conformance/fixtures/exit_fixture_server.py"
MARKER = "sandbox-walk-marker-0001"
KEYED, PLAIN = "keyed.fixture.test", "plain.fixture.test"
TENANT = "00000000-0000-4000-8000-00000000e417"
SANDBOX = "mc-" + "e" * 32
CRLF = "\r\n"
END = b"\r\n\r\n"
GRANT = SecretGrant("fixture_key", (KEYED,), "Authorization", "Bearer {value}")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def authority(folder: Path) -> None:
    now = dt.datetime.now(dt.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mc fixture authority")])
    ca = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
        .add_extension(
            x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                          data_encipherment=False, key_agreement=False, key_cert_sign=True,
                          crl_sign=True, encipher_only=False, decipher_only=False),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )  # fmt: skip
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, KEYED)]))
        .issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=2))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(KEYED), x509.DNSName(PLAIN)]),
                       False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
        )
        .sign(ca_key, hashes.SHA256())
    )  # fmt: skip
    pem = serialization.Encoding.PEM
    (folder / "authority.pem").write_bytes(ca.public_bytes(pem))
    (folder / "server.pem").write_bytes(cert.public_bytes(pem) + ca.public_bytes(pem))
    (folder / "server-key.pem").write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    ca_pem = ca.public_bytes(pem)
    (folder / "upstream.pem").write_bytes(Path(certifi.where()).read_bytes() + b"\n" + ca_pem)


class Store:
    """The rows a running sandbox would hold, at the peer 127.0.0.1; events kept as written."""

    def __init__(self) -> None:
        self.rows: dict[str, SandboxAtAddress] = {}
        self.events: list[dict[str, Any]] = []
        self.down = False
        self.secret_hosts: tuple[str, ...] = (KEYED,)

    async def sandbox_at(self, address: str) -> SandboxAtAddress | None:
        if self.down:
            raise StoreUnavailable("database")
        return self.rows.get(address)

    async def ceiling(self, tenant: str, application: str) -> tuple[str, ...]:
        return ("*",)

    async def open_secrets(
        self, tenant: str, application: str, names: Sequence[str]
    ) -> Mapping[str, tuple[str, tuple[str, ...]]]:
        return {"fixture_key": (MARKER, self.secret_hosts)} if "fixture_key" in names else {}

    async def append_events(self, tenant: str, application: str, events) -> int:
        self.events += events
        return len(events)


def row(hosts: tuple[str, ...] = (KEYED, PLAIN)) -> SandboxAtAddress:
    return SandboxAtAddress(TENANT, "ai-engineer", SANDBOX, hosts, (GRANT,))


async def main() -> int:
    from mitmproxy import certs

    folder = Path(tempfile.mkdtemp(prefix="mc-exit-cases-"))
    authority(folder)
    confdir = folder / "conf"
    certs.CertStore.from_store(confdir, "mitmproxy", 2048)  # the exit's authority, its shape
    exit_cert = (confdir / "mitmproxy-ca-cert.pem").read_bytes()
    bundle = folder / "sandbox-bundle.pem"
    roots = Path(certifi.where()).read_bytes()  # noqa: ASYNC240 (a script, before serving)
    bundle.write_bytes(roots + b"\n" + exit_cert + b"\n" + (folder / "authority.pem").read_bytes())
    server = subprocess.Popen(  # noqa: ASYNC220 (a script: the server runs beside the proxy)
        [sys.executable, str(SERVER), "--cert", str(folder / "server.pem"),
         "--key", str(folder / "server-key.pem")])  # fmt: skip
    store = Store()
    asked: list[str] = []

    async def resolve(host: str) -> list[str]:
        asked.append(host)
        return []  # only fixture hosts are reached: any other name has no address

    settings = ExitSettings(own_hosts=("own.fixture.test",),
                            fixtures=((KEYED, "127.0.0.1"), (PLAIN, "127.0.0.1")),
                            cache_seconds=1, batch_seconds=0.5)  # fmt: skip
    addon = ExitAddon(store, settings, resolve)
    port = free_port()
    proxy = asyncio.create_task(serve_exit(addon, ("127.0.0.1", port), str(confdir),
                                           str(folder / "upstream.pem")))  # fmt: skip
    await asyncio.sleep(2)
    results: list[dict[str, Any]] = []

    def connect(host: str, port_asked: int = 443) -> tuple[int, str, str]:
        """A `CONNECT`, as a sandbox's tool sends it: the status, the reason phrase, the body."""
        with socket.create_connection(("127.0.0.1", port), timeout=20) as s:
            target = f"{host}:{port_asked}"
            s.sendall(f"CONNECT {target} HTTP/1.1{CRLF}Host: {target}{CRLF}{CRLF}".encode())
            data = b""
            while END not in data:
                data += s.recv(4096)
            head, _, body = data.partition(END)
            status_line = head.split(CRLF.encode())[0].decode()
            _, code, reason = [*status_line.split(" ", 2), ""][:3]
            if int(code) >= 300:
                s.settimeout(2)
                try:
                    while len(body) < 64:
                        more = s.recv(4096)
                        if not more:
                            break
                        body += more
                except OSError:
                    pass
            return int(code), reason, body.decode(errors="replace")

    def get(url: str, **headers: str) -> httpx.Response:
        with httpx.Client(proxy=f"http://127.0.0.1:{port}", verify=str(bundle), timeout=20,
                          trust_env=False) as client:  # fmt: skip
            return client.get(url, headers=headers)

    async def case(name: str, run) -> None:
        try:
            observed = await asyncio.to_thread(run)
            results.append({"row": name, "outcome": "passed", "observed": observed})
        except Exception as error:
            results.append({"row": name, "outcome": "failed", "error": repr(error)[:500]})

    def row_1() -> dict:
        store.rows.clear()
        try:
            refused = connect(KEYED)
        finally:
            store.rows["127.0.0.1"] = row()
        assert refused[0] == 403 and refused[2] == "no_sandbox", refused
        return {"status": refused[0], "body": refused[2], "event": None}

    def row_2() -> dict:
        found = connect(PLAIN, 8443)
        assert found[0] == 403 and found[2] == "port", found
        mismatch = get(f"http://{PLAIN}/", Host=KEYED)
        assert mismatch.status_code == 403 and mismatch.text == "host_mismatch", mismatch.text
        return {"port": found[2], "plain_host_mismatch": mismatch.text}

    def row_3() -> dict:
        asked.clear()
        refused = connect("unlisted.example.test")
        assert refused == (403, "host_not_granted", "host_not_granted"), refused
        assert "unlisted.example.test" not in asked, asked  # a refused name is never resolved
        return {"status": 403, "reason": refused[1], "resolved": asked}

    def row_4() -> dict:
        plain = get(f"https://{PLAIN}/")
        assert plain.text == "none", plain.text
        return {"body": plain.text}

    def row_5() -> dict:
        expected = hashlib.sha256(f"Bearer {MARKER}".encode()).hexdigest()
        with httpx.Client(proxy=f"http://127.0.0.1:{port}", verify=str(bundle), timeout=20,
                          trust_env=False) as client:  # fmt: skip
            first = client.get(f"https://{KEYED}/").text
            second = client.get(f"https://{KEYED}/again").text  # a kept connection
            mismatch = client.get(f"https://{KEYED}/", headers={"Host": PLAIN})
        assert first == expected and second == expected, (first, second)
        assert mismatch.status_code == 403 and mismatch.text == "host_mismatch"
        store.secret_hosts = ("other.fixture.test",)  # the owner moved the key's hosts
        time.sleep(1.5)
        moved = get(f"https://{KEYED}/").text
        store.secret_hosts = (KEYED,)
        assert moved == "none", moved
        return {"keyed": True, "kept_connection_keyed": True, "host_mismatch": 403,
                "hosts_moved": moved}  # fmt: skip

    def row_6() -> dict:
        server.terminate()  # the destination now refuses every connection
        server.wait(10)
        after = connect(PLAIN)
        assert after[0] == 502, after
        assert MARKER not in after[2]
        return {"status": after[0]}

    def row_7() -> dict:
        time.sleep(1.5)
        outcomes = [(e["host"], e["outcome"], e["secrets"], e["fixture"]) for e in store.events]
        assert (KEYED, "keyed", ["fixture_key"], True) in outcomes, outcomes
        assert ("unlisted.example.test", "host_not_granted", [], False) in outcomes, outcomes
        assert all(MARKER not in json.dumps(e) for e in store.events)
        return {"events": len(store.events)}

    def row_unavailable() -> dict:
        store.down = True
        try:
            answered = connect(KEYED)
        finally:
            store.down = False
        assert answered[0] == 503 and answered[2] == "unavailable", answered
        return {"status": 503}

    store.rows["127.0.0.1"] = row()
    for name, run in (("1 whose connection", row_1), ("2 what is asked", row_2),
                      ("3 where it goes", row_3), ("4 no key: a tunnel", row_4),
                      ("5 a key", row_5), ("1 the database unavailable", row_unavailable),
                      ("7 what is written", row_7),
                      ("6 a destination that fails", row_6)):  # fmt: skip
        await case(name, run)
    proxy.cancel()
    server.kill()
    print(json.dumps(results, indent=2))
    if all(r["outcome"] == "passed" for r in results):
        EVIDENCE.write_text(json.dumps({
            "case_set": "tests/conformance/sandbox/exit/exit_cases.py",
            "sandbox_provider": "docker", "exit": "mitmproxy 12.3.1", "outcome": "passed",
            "cases": results, "ran_at": dt.datetime.now(dt.UTC).isoformat(),
        }, indent=2) + "\n", encoding="utf-8", newline="\n")  # fmt: skip
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
