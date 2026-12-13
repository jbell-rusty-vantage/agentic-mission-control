"""22 section 18.3. A person's passkey on the real pages, and an approval only a person signs.

The built shape (MCB-33, MCB-34) differs from the specification's words, and each walk says how:
a person is enrolled by `tools/dev/enrol_person.py` (the installer-level link, at most 24 hours,
with the operation list that is the person's grant), and signs in and signs acts on the pages
`/enrol/<token>`, `/sign-in` and `/acts/<id>`. An act is parked with `POST /acts` and confirmed
with `POST /acts/<id>/confirm`, the assertion bound to `act:<id>`; there is no `/approvals`,
`/people`, `/passkeys` or `/authorize` page. Every refusal of a page is `403 {"state":
"unavailable"}`, not a named code. The seam is 18.1's: a software passkey answers each ceremony
(`tests/acceptance/support/software_passkey.py`); no walk signs a credential or writes a row.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4, uuid5

import httpx
import yaml
from cryptography.hazmat.primitives.asymmetric import ec
from tests.acceptance.engine_walk import configured, wait_for_end
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk, install
from tests.acceptance.support.receipts import note
from tests.acceptance.support.software_passkey import SoftwarePasskey
from tests.acceptance.test_01_architecture import ROOT, read_env
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES
from tests.acceptance.test_04_launch import database

CRITERIA = (
    "AC-1",  # MCB-33 (a: enrol and sign in) and MCB-34 (b: failures counted)
    "AC-2",  # MCB-33: an agent's credential from the authorization page (not built)
    "AC-3",  # MCB-33 (a: an approval signed on its page) and MCB-34 (b: another person refused)
    "AC-4",  # MCB-34: grants given and revoked by acts (not built)
    "AC-5",  # MCB-34: the tenant line, a second seed (not built)
    "AC-6",  # MCB-35: a run's grants and a revocation at the exit (not built)
    "AC-7",  # MCB-36: admission (not built)
    "AC-8",  # MCB-36: a followed server that serves one more tool (not built)
    "AC-9",  # MCB-33 (a: passkeys added and removed) and MCB-34 (b: protected rows) (not built)
)
DATA = ROOT / "tests/acceptance/data/22_people_and_grants"
PEOPLE = yaml.safe_load((DATA / "people.yaml").read_text(encoding="utf-8"))
UNAVAILABLE = {"state": "unavailable"}


def tenant_of(env: dict) -> UUID:
    return UUID(yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]["id"])


def ok(response: httpx.Response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


class Person:
    """One person on the pages: enrolled by the installer-level link, a cookie jar, a passkey."""

    def __init__(self, env: dict, role: str, home: Path | None = None) -> None:
        self.name = f"{role}-{uuid4().hex[:10]}"
        self.origin = env["MC_PAGES_ORIGIN"].rstrip("/")
        words = [w for op in PEOPLE[role] for w in ("--operation", op)]
        homes = {} if home is None else {"HOME": str(home), "USERPROFILE": str(home)}
        done = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "tools.dev.enrol_person", self.name, *words],
            cwd=ROOT, env={**os.environ, **homes}, capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False, timeout=120,
        )  # fmt: skip
        assert done.returncode == 0, done.stderr
        self.printed = done.stdout.splitlines()
        self.link = self.printed[-1]
        self.id = uuid5(tenant_of(env), "enrol-person:" + self.name)
        self.passkey = SoftwarePasskey.new(self.origin, self.id)
        self.http = httpx.Client(
            base_url=self.origin, headers={"Origin": self.origin}, timeout=45, trust_env=False
        )

    def send(self, path: str, body: dict, request_id: str | None = None, page: bool = True):
        """A `POST` as the page makes it: `X-MC-Page` from the `mc_page` cookie."""
        headers = {"MC-Request-Id": request_id or uuid4().hex}
        if page and "mc_page" in self.http.cookies:
            headers["X-MC-Page"] = self.http.cookies["mc_page"]
        return self.http.post(path, json=body, headers=headers)

    def enrol(self) -> httpx.Response:
        path = urlsplit(self.link).path
        assert self.http.get(path).status_code == 200
        opened = ok(self.send(path + "/options", {}))
        credential = self.passkey.response(opened["options"], register=True)
        return self.send(path + "/verify", {"state": opened["state"], "credential": credential})

    def sign_in(self, key: SoftwarePasskey | None = None) -> tuple[dict, httpx.Response]:
        opened = ok(self.send("/sign-in/options", {}))
        body = {"state": opened["state"], "credential": (key or self.passkey).response(
            opened["options"])}  # fmt: skip
        return body, self.send("/sign-in/verify", body)

    def read(self, operation: str, fields: dict) -> dict:
        return ok(self.send(f"/v1/reads/{operation}", fields))["reply"]

    def park(self, operation: str, fields: dict) -> str:
        """`access_request` from the page: the act the person then sees and confirms."""
        started = ok(self.send("/acts", {"operation": operation, "fields": fields}))
        return started["reply"]["receipt"]["id"]

    def options(self, act: str) -> dict:
        return ok(self.send(f"/acts/{act}/options", {}))

    def confirm(self, act: str, opened: dict | None = None) -> httpx.Response:
        opened = opened or self.options(act)
        credential = self.passkey.response(opened["options"])
        return self.send(
            f"/acts/{act}/confirm", {"state": opened["state"], "credential": credential}
        )


def cookies(response: httpx.Response) -> dict[str, list[str]]:
    """Each cookie set, and its attributes in lower case."""
    found = {}
    for line in response.headers.get_list("set-cookie"):
        name, _, rest = line.partition("=")
        found[name.strip()] = [part.strip().lower() for part in rest.split(";")[1:]]
    return found


def challenges(env: dict, person: UUID) -> list[tuple[str, bool]]:
    with database(env) as db:
        return db.execute(
            "SELECT purpose, accepted FROM mission_control.person_challenge WHERE person = %s",
            (person,),
        ).fetchall()


def test_ac_1_enrol_and_sign_in(tmp_path: Path) -> None:
    """AC-1 a. Differs: the link comes from `tools/dev/enrol_person.py`, not the installer, and
    the grant is the person's operation list, not an `owner` grant row; the page names nobody
    and the enrolment row is marked `used`, not `used_at`; there is no `next`, no audit row
    `signed_in` (the accepted `person_challenge` row stands for it), and a refusal is
    `403 unavailable`, not `UNAUTHENTICATED`, `ENROLMENT_REFUSED` or `SIGN_IN_REFUSED`."""
    env = read_env()
    john = Person(env, "signer", home=tmp_path)
    # 1. One line: the link on the pages' origin, 43 characters of base64url; no profile.
    assert len(john.printed) == 1
    assert re.fullmatch(re.escape(john.origin) + r"/enrol/[A-Za-z0-9_-]{43}", john.link)
    assert not (tmp_path / ".missionctl").exists()
    token = urlsplit(john.link).path.rsplit("/", 1)[1]
    # 2 and 3. The page and its options leave the link unused.
    path = urlsplit(john.link).path
    assert john.http.get(path).status_code == 200
    opened = ok(john.send(path + "/options", {}))
    options = opened["options"]
    assert options["rp"]["id"] == "localhost"
    assert options["user"]["name"] == options["user"]["displayName"] == john.name
    assert [p["alg"] for p in options["pubKeyCredParams"]] == [-7, -257]
    selection = options["authenticatorSelection"]
    assert (selection["residentKey"], selection["userVerification"]) == ("required", "required")
    assert options["attestation"] == "none"
    with database(env) as db:
        assert db.execute(
            "SELECT used FROM mission_control.person_enrolment WHERE person = %s", (john.id,)
        ).fetchall() == [(False,)]
    # 4. The registration: both cookies, one passkey row, the link spent.
    credential = john.passkey.response(options, register=True)
    enrolled = john.send(path + "/verify", {"state": opened["state"], "credential": credential})
    assert ok(enrolled) == {"state": "signed_in"}
    set_ = cookies(enrolled)
    for name, hidden in (("mc_person", True), ("mc_page", False)):
        attributes = set_[name]
        assert {"path=/", "samesite=strict", "max-age=43200"} <= set(attributes), attributes
        assert "secure" not in attributes and ("httponly" in attributes) is hidden
    with database(env) as db:
        row = db.execute(
            "SELECT kind, written_by, issuer_subject, operations FROM mission_control.principal "
            "WHERE id = %s", (john.id,)).fetchone()  # fmt: skip
        assert row == ("person", "installer", john.name, PEOPLE["signer"])
        assert db.execute(
            "SELECT count(*) FROM mission_control.person_passkey WHERE person = %s", (john.id,)
        ).fetchone() == (1,)
        assert db.execute(
            "SELECT used FROM mission_control.person_enrolment WHERE person = %s", (john.id,)
        ).fetchall() == [(True,)]
    # 5. A read with the page token answers; without the header it is refused.
    assert john.read("system_status", {})
    bare = john.send("/v1/reads/system_status", {}, page=False)
    assert (bare.status_code, bare.json()) == (403, UNAVAILABLE)
    # 6. The link spent: its options are refused.
    spent = john.send(path + "/options", {})
    assert (spent.status_code, spent.json()) == (403, UNAVAILABLE)
    # 7. Sign-in: the page's policy, then both cookies and one accepted challenge.
    page = john.http.get("/sign-in")
    policy = page.headers["content-security-policy"]
    for clause in ("default-src 'none'", "script-src 'self'", "connect-src 'self'",
                   "frame-ancestors 'none'"):  # fmt: skip
        assert clause in policy, policy
    john.http.cookies.clear()
    body, signed = john.sign_in()
    assert ok(signed) == {"state": "signed_in"}
    assert {"mc_person", "mc_page"} <= set(cookies(signed))
    # 8. The same assertion twice more: a replay, refused, with no second challenge row.
    for _ in range(2):
        replay = john.send("/sign-in/verify", body)
        assert (replay.status_code, replay.json()) == (403, UNAVAILABLE)
    assert challenges(env, john.id) == [("sign_in", True)]
    # No audit row holds the token, a state or a cookie's value.
    values = [token, opened["state"], body["state"], *john.http.cookies.values()]
    with database(env) as db:
        for value in values:
            assert db.execute(
                "SELECT count(*) FROM mission_control.audit_row "
                "WHERE strpos(inputs::text, %s) > 0 OR strpos(authority::text, %s) > 0",
                (value, value),
            ).fetchone() == (0,)


def test_ac_1_failures_counted() -> None:
    """AC-1 b, on a person of its own. Differs: the refusals are `403 unavailable`, not
    `SIGN_IN_REFUSED` `passkey` and `too_many` with a time; the ten failures are the person's
    ten unaccepted `person_challenge` rows, and the eleventh good assertion is refused too."""
    env = read_env()
    lena = Person(env, "signer")
    assert ok(lena.enrol()) == {"state": "signed_in"}
    lena.http.cookies.clear()
    wrong = SoftwarePasskey(
        lena.origin, lena.id, ec.generate_private_key(ec.SECP256R1()), lena.passkey.credential_id
    )
    for _ in range(10):
        _, refused = lena.sign_in(wrong)
        assert (refused.status_code, refused.json()) == (403, UNAVAILABLE)
    _, good = lena.sign_in()
    assert (good.status_code, good.json()) == (403, UNAVAILABLE)
    assert sorted(challenges(env, lena.id)) == [("sign_in", False)] * 10


def test_ac_3_an_agent_cannot_approve_its_own_launch() -> None:
    """AC-3 a and b, on 04's AC-1 draft (`f0.yaml`, the scripted model of `seed_f0`), submitted
    twice by an agent of `./dev agent`'s kind: approvals X and Y. Differs: john is an enrolled
    person holding `launch_approve` in his operation list (the owner's profile has no page session);
    the approval is answered on the act's page (`/acts/<id>`, the assertion for `act:<id>`),
    not on `/approvals/<X>`, which does not exist; the cookie alone is refused
    `CONFIRMATION_REQUIRED` (U23), not `NOT_GRANTED`; an assertion made for Y's act and sent to X's
    is `403 unavailable`, not `SIGN_IN_REFUSED` `challenge`; a person without the right (b) is
    refused `KIND_NOT_ALLOWED`, not `NOT_GRANTED` `launch.approve`; the sponsor is john."""
    env = read_env()
    with configured(FIXTURES / "seed_f0"):
        agent = "people-" + uuid4().hex[:10]
        minted = install("--mint", "--agent", agent)
        assert minted.returncode == 0, minted.stderr
        walk = LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, agent)
        x, y = walk.submit(), walk.submit()
        assert x["approval_state"] == y["approval_state"] == "pending"
        # 2. The agent's own approval: person only.
        own = walk.request("launch_approve", walk.decision(x))
        assert own.status_code == 403 and own.json()["refusals"][0]["code"] == "PERSON_ONLY"
        john = Person(env, "approver")
        assert ok(john.enrol()) == {"state": "signed_in"}
        # 4. john reads X and its plan; his page shows the exact act he will sign.
        approval = john.read("launch_approval", {"approval_id": x["approval_id"]})
        assert (approval["state"], approval["short_code"]) == ("pending", x["short_code"])
        plan = john.read("launch_plan", {"run_id": x["run_id"]})
        assert plan["plan_hash"] == x["plan_hash"]
        act_x = john.park("launch_approve", walk.decision(x))
        act_y = john.park("launch_approve", walk.decision(y))
        assert john.http.get(f"/acts/{act_x}").status_code == 200
        shown = ok(john.send(f"/acts/{act_x}/show", {}))
        assert (shown["state"], shown["operation"]) == ("pending", "launch_approve")
        assert shown["fields"] == walk.decision(x)
        # 3. With no cookie, the act is not shown.
        with httpx.Client(base_url=john.origin, headers={"Origin": john.origin}) as stranger:
            hidden = stranger.post(f"/acts/{act_x}/show", json={})
            assert (hidden.status_code, hidden.json()) == (403, UNAVAILABLE)
        # The sign-in's cookie alone does not approve.
        direct = john.send("/v1/acts/launch_approve", walk.decision(x))
        assert direct.status_code == 403
        assert direct.json()["refusals"][0]["code"] == "CONFIRMATION_REQUIRED"
        # 5. An assertion made for Y's act, spent on X's: refused, X stays pending.
        spent = john.confirm(act_x, opened=john.options(act_y))
        assert (spent.status_code, spent.json()) == (403, UNAVAILABLE)
        assert john.read("launch_approval", {"approval_id": x["approval_id"]})["state"] == "pending"
        # 6. With his passkey for X's act: 04's ApproveReply; a second confirm runs nothing.
        answered = john.confirm(act_x)
        reply = ok(answered)["reply"]
        assert (reply["approval_id"], reply["state"]) == (x["approval_id"], "approved")
        again = john.send(f"/acts/{act_x}/confirm", {})
        assert ok(again) == answered.json()
        # AC-3 b: a second person, who holds no `launch_approve`, signs Y's act and is refused.
        maria = Person(env, "second")
        assert ok(maria.enrol()) == {"state": "signed_in"}
        refused = maria.confirm(maria.park("launch_approve", walk.decision(y)))
        assert refused.status_code == 403, refused.text
        assert refused.json()["refusals"][0]["code"] == "KIND_NOT_ALLOWED"
        assert john.read("launch_approval", {"approval_id": y["approval_id"]})["state"] == "pending"
        # She is a person, but not the tenant's owner: storing a secret is refused at the edge.
        stored = maria.send(
            "/v1/acts/access_secret_put",
            {"name": "maria_key", "value": "x" * 12, "hosts": ["a.example.com"]},
        )
        assert stored.status_code == 403, stored.text
        not_owner = stored.json()["refusals"][0]
        assert (not_owner["code"], not_owner["reason"]) == ("PERSON_ONLY", "not_tenant_owner")
        # 7. The agent starts X: a person's decision, john the sponsor.
        started = walk.reply(walk.request("launch_start", {"run_id": x["run_id"]}))
        assert (started["decision_kind"], started["sponsor"]) == ("person", str(john.id))
        view = walk.reply(walk.request("run_show", {"run_id": x["run_id"]}))
        assert view["status"] == "active", view
        # The audit row `approved`: john alone, with his passkey in the authority.
        with database(env) as db:
            (passkey,) = db.execute(
                "SELECT id FROM mission_control.person_passkey WHERE person = %s", (john.id,)
            ).fetchone()
            rows = db.execute(
                "SELECT actor_chain, authority FROM mission_control.audit_row "
                "WHERE operation = 'launch_approve' AND outcome = 'approved' AND subject_id = %s",
                (john.id,),
            ).fetchall()
        assert len(rows) == 1, rows
        chain, authority = rows[0]
        assert [actor["principal"] for actor in chain] == [str(john.id)]
        assert authority["passkey"] == str(passkey)
        wait_for_end(walk, x)
        note(x["run_id"], f"launch_approval {x['approval_id']}: approved on /acts/{act_x}",
             "launch_start: decision_kind person, sponsor john",
             "audit_row launch_approve/approved: passkey",
             f"launch_approval {y['approval_id']}: pending after KIND_NOT_ALLOWED")  # fmt: skip
