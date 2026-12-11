"""Signed person pages for the RS-1 drivers on the checkout's own disposable installation.

A person enrolls once through a one-time link, then signs in and signs acts with a software
passkey. The key is DPAPI-protected under the current Windows user, in a folder named after the
installation's disposable project, so two installations never share a person's key.
"""

import json
import msvcrt
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import win32crypt  # type: ignore[import-untyped]
from cryptography.hazmat.primitives.asymmetric import ec
from tests.acceptance.support.software_passkey import SoftwarePasskey
from tools.dev.enrol_person import invite
from tools.dev.planes import read_env_file
from tools.dev.runs import Client, read_modes
from tools.fixtures.graph.provision_catalog_fixture import ROOT

from mission_control.application.domains import DOMAINS
from mission_control.domain.surface.materialize import signed_operations

GENERATED = ROOT / "deployments/local/.generated"
# The acts a person signs on a page: each spec's `signed_on_page`, read once.
SIGNED = signed_operations(DOMAINS)
REVIEW = [
    "request_act",
    "show_act",
    "resolve_review",
    "read_task_round",
    "read_review_packet",
    "read_stage_hold",
    "read_output_revision",
    "read_output_body",
    "open",
]
ENROLLED = [
    *REVIEW,
    *[
        "orient",
        "find",
        "describe",
        "fit",
        "validate",
        "check",
        "submit",
        "approve",
        "start",
        "show_launch_plan",
        "show_approval",
        "show_run",
        "list_units",
        "list_entries",
        "read_entry_body",
        "read_run_feed",
        "read_entries_since",
        "grant_record_read",
        "change_workflow_right",
        "prepare_fork",
        "fork_at_point",
        "compare_lines",
        "choose_line",
        "begin_takeover",
        "return_takeover",
        "accept_command",
        "read_command",
        "apply_request_answer",
        "apply_rewind",
        "raise_budget",
        "read_budget",
        "set_budget_policy",
        "show_budget",
        "grant_record_scope",
        "read_fork_preview",
        "read_line",
        "show_point",
        "list_lines",
        "read_takeover",
        "read_workspace",
        "list_outputs",
        "read_task",
        "read_review",
        "read_fork_plan",
        "configure_budget_policy",
        "show_record_scope",
        "grant_record_access",
        "change_record_scope",
        "read_record_scope",
        "edit_output",
    ],
]
# Added for the fork arm (spec 15 section 9.2 step 4): the checkpoint pause and resume, the run
# budget policy a destination's money budget needs, and the held review's next-round edit.
FORK = [
    "configure_run_budget_policy",
    "read_money_account",
    "prepare_review_edit",
    "preview_review_control",
    "set_record_grant",
]
OWNER = sorted({*ENROLLED, *FORK})
READS = ["read_task_round", "read_review_packet", "show_act", "compare_lines", "read_command"]


def installation() -> tuple[str, Path]:
    """The page origin and the person-key folder of this checkout's disposable installation."""
    project = (GENERATED / "disposable-project").read_text(encoding="ascii").strip()
    origin = read_env_file(GENERATED / "local.env")["MC_PAGES_ORIGIN"]
    folder = Path(os.environ["LOCALAPPDATA"]) / "MissionControl" / ("rs1-" + str(UUID(project)))
    return origin.rstrip("/"), folder


@contextmanager
def locked(folder: Path, name: str) -> Iterator[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / (name + ".lock")).open("a+b") as lock:
        if not lock.tell():
            lock.write(b"x")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield folder / (name + ".dpapi")
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def store(path: Path, auth: SoftwarePasskey) -> None:
    secret = auth.key.private_numbers().private_value
    raw = json.dumps([str(auth.person), auth.credential_id.hex(), secret, auth.counter]).encode()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(win32crypt.CryptProtectData(raw, "MC RS-1 person", None, None, None, 0))
    tmp.replace(path)


def load(path: Path, origin: str) -> SoftwarePasskey:
    raw = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)[1]
    person, credential, key, counter = json.loads(raw)
    private = ec.derive_private_key(key, ec.SECP256R1())
    return SoftwarePasskey(origin, UUID(person), private, bytes.fromhex(credential), counter)


def body(response: httpx.Response, label: str) -> Any:
    if response.status_code != 200:
        raise RuntimeError(f"{label} HTTP {response.status_code}: {response.text[:500]}")
    return response.json()


class SignedPage(Client):
    """A person's signed-in page session; `call` signs protected acts with the passkey."""

    def __init__(self, name: str, operations: list[str] | None = None, families=()) -> None:
        self.name = name
        self.origin, self.keys = installation()
        self.profile = SimpleNamespace(server=self.origin)  # type: ignore[assignment]
        self.modes = read_modes()
        self.modes.update(dict.fromkeys(READS, "read"))
        self.modes.update(dict.fromkeys(("prepare_fork", "request_act", "start"), "act"))
        self.http = httpx.Client(
            base_url=self.origin, headers={"Origin": self.origin}, timeout=45, trust_env=False
        )
        with locked(self.keys, name) as path:
            if path.exists():
                auth = load(path, self.origin)
            else:
                person, link = invite(ROOT, name, operations or OWNER, sorted(families))
                auth = SoftwarePasskey.new(self.origin, person)
                if self.http.get(link).status_code != 200:
                    raise RuntimeError("Enrollment page unavailable")
                self.exchange(link, "verify", auth, path, register=True)
            self.person = auth.person
            self.http.cookies.clear()
            if self.http.get("/sign-in").status_code != 200:
                raise RuntimeError("Sign-in page unavailable")
            self.exchange("/sign-in", "verify", auth, path)
        self.http.headers["X-MC-Page"] = self.http.cookies["mc_page"]

    def exchange(self, path, step, auth, keyfile, register=False):
        auth.origin = self.origin
        opts = body(self.http.post(path + "/options", json={}), "options")
        credential = auth.response(opts["options"], register=register)
        # Persist the counter before sending: a lost reply may still have advanced it.
        store(keyfile, auth)
        sent = self.http.post(
            path + "/" + step, json={"state": opts["state"], "credential": credential}
        )
        return sent if step == "confirm" else body(sent, step)

    def stage(self, operation, fields, request_id=None):
        started = body(
            self.http.post(
                "/acts",
                json={"operation": operation, "fields": fields},
                headers={"MC-Request-Id": request_id or uuid4().hex},
            ),
            "request_act",
        )
        act = started["reply"]["receipt"]["id"]
        path = "/acts/" + act
        if self.http.get(path).status_code != 200:
            raise RuntimeError("Action page unavailable")
        shown = body(self.http.post(path + "/show", json={}), "show_act")
        if (shown["operation"], shown["fields"]) != (operation, fields):
            raise ValueError("The page displayed different fields")
        return act, shown

    def confirm(self, act):
        with locked(self.keys, self.name) as keyfile:
            return self.exchange("/acts/" + act, "confirm", load(keyfile, self.origin), keyfile)

    def act(self, operation, fields, request_id=None):
        act, shown = self.stage(operation, fields, request_id)
        if shown["state"] == "settled":
            return shown["reply"]["reply"]
        return body(self.confirm(act), operation)["reply"]

    def post(self, operation, fields):
        """An API-only act through the signed-in page session (no passkey ceremony)."""
        response = self.http.post(
            "/v1/acts/" + operation, json=dict(fields), headers={"MC-Request-Id": uuid4().hex}
        )
        envelope = response.json()
        return {"http_status": response.status_code} | envelope

    def call(self, operation, fields, document=None):
        if operation in SIGNED:
            if document is not None:
                raise ValueError("A protected act cannot take an unsigned document")
            return self.act(operation, dict(fields))
        return super().call(operation, fields, document)
