"""Drive a real child exchange and inject a late delivery while the next exchange is live."""

import argparse
import asyncio
import base64
import hashlib
import json
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import yaml
from tests.conformance.fixtures.graph_chat_gateway import submit
from tests.conformance.fixtures.sdk_chat_gateway import Gateway
from tools.dev.planes import read_env_file
from tools.dev.runs import Client, pages
from tools.fixtures.graph.graph_covered_fixture import start_checked, wait_for
from tools.fixtures.graph.graph_map_fixture import reopen
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.graph_steering_fixture import post, refused
from tools.fixtures.graph.provision_catalog_fixture import OPS, ROOT, Fixture

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.adapters.postgres.postgres_child_broker import PostgresChildBroker
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.bootstrap.process_settings import read_settings
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.session_wire import ChildExchange
from mission_control.domain.engine.unit_wire import UnitRef


class ChildControlGateway(Gateway):
    def decide(self, request):
        messages = request["messages"]
        tools = [t["function"]["name"] for t in request.get("tools", [])]
        history = [c["function"]["name"] for m in messages for c in m.get("tool_calls", [])]
        users = [str(m["content"]) for m in messages if m["role"] == "user"]
        transcript = json.dumps(messages)
        if self.server.arm == "native":
            if "subagent_spawn" in tools:
                if not history:
                    return "task", {
                        "subagent_type": "searcher",
                        "description": "Return the native result.",
                    }
                if "submit_output" not in history:
                    return submit(
                        "report",
                        "native-finished" if "native-finished" in transcript else "missing",
                    )
            else:
                self.server.first.set()
                if not self.server.continue_first.wait(85):
                    raise ValueError("Native task was never released")
                self.completion_text = "native-finished"
            return None
        if not tools:
            self.completion_text = (
                "The caller requested Series 2. Deliver the pending version report."
            )
            return None
        if "subagent_spawn" in tools:
            actions = [
                (
                    "subagent_spawn",
                    {
                        "profile": "searcher",
                        "name": "reader",
                        "objective": "Identify the requested version.",
                    },
                ),
                ("subagent_wait", {"names": ["reader"], "seconds": 45}),
                ("subagent_send", {"name": "reader", "message": "Series 2. Return your result."}),
                ("subagent_wait", {"names": ["reader"], "seconds": 45}),
            ]
            if len(history) < len(actions):
                return actions[len(history)]
            if "submit_output" not in history:
                marker = re.search(r"Answer from reader: ([a-zA-Z0-9-]+)", transcript)
                return submit("report", marker[1] if marker else "missing-child-report")
            return None
        if "subagent_ask_back" not in tools:
            raise ValueError("Expected the independently registered child")
        if not any("Series 2." in s for s in users):
            self.server.first.set()
            if not self.server.continue_first.wait(90):
                raise ValueError("First child turn was never released")
            return "subagent_ask_back", {"question": "Which series?"}
        self.server.second.set()
        if not self.server.continue_second.wait(90):
            raise ValueError("Second child turn was never released")
        if self.server.arm == "relay":
            self.completion_text = "Answer from reader: " + (
                "relayed" if "Previous child session summary:" in transcript else "missing-relay"
            )
            return None
        opened = next(
            (
                str(m["content"])
                for m in messages
                if m["role"] == "tool" and "child-correction-" in str(m["content"])
            ),
            None,
        )
        if opened:
            value = re.search(r"child-correction-[0-9a-f]{32}", opened)
            self.completion_text = "Answer from reader: " + value[0]
            return None
        match = re.search(r"File B: (/[^\s]+)", "\n".join(users))
        if match:
            return "read_file", {"file_path": match[1]}
        self.completion_text = "Answer from reader: missing-file"
        return None


def clients(args):
    fixture = Fixture(args.owner, None, {}, "s3-ac-" + uuid4().hex[:8] + "-")
    ref = "model:session3-child-control@1"
    families = [
        "model:session3-child-control",
        "instruction_part:session3-child-search",
        "agent_profile:ac-searcher",
        "agent_profile:session3-child-parent",
        "harness_profile:session3-child",
        "transfer_profile:standard",
        "provider:deep_agents",
    ]
    publisher = fixture.mint("publisher", "publisher", "publisher", [], [families[0]])
    template = (
        ROOT
        / "tests/acceptance/data/08_agent_configuration/sdk_gateway/items/model"
        / "release-gateway@1.yaml"
    )
    model = yaml.safe_load(template.read_bytes())["body"]
    model.update(model="session3-child-control", base_url="http://127.0.0.1:18973/v1")
    doc = {"document": yaml.safe_dump({"ref": ref, "body": model})}
    first = fixture.call("publisher", "catalog_put", doc)
    assert first["hash"] == fixture.call("publisher", "catalog_put", doc)["hash"]
    author = fixture.mint(
        "steerer",
        "agent",
        "steerer",
        [*OPS, "control_add_context", "control_command", "control_command_show"],
        families,
    )
    save(args.out / "provision.json", {"publisher": publisher, "steerer": author, "model": first})
    return Client(read_profile_file(args.owner)), Client(
        read_profile_file(Path(author["profile_file"]))
    )


async def stale_reply(run, tenant, app):
    settings = read_settings("work", read_env_file(ROOT / "deployments/local/.generated/local.env"))
    pool = AsyncpgLoginPool("mc_unit", settings.login_url("mc_unit"))
    try:
        rows = PostgresChildBroker(pool)
        unit = UnitRef(UUID(tenant), app, UUID(run), "research", 1)
        first = await rows.load(ChildExchange(unit, 1, "reader", 1))
        assert first and first["exchange"] == 2 and first["reply_kind"] == "question", first
        args = {"name": "reader", "exchange": 1, "text": "Which series?"}
        fields = {"name": "reader", "exchange": 1, "reply_hash": first["reply_hash"]}
        assert fields["reply_hash"] == "sha256:" + hashlib.sha256(args["text"].encode()).hexdigest()
        digest = hash_canonical({"verb": "ask_back", "args": args})
        duplicate = await rows.apply(
            unit, 1, "reader", "deliver:1", digest, "ask_back", "reader", fields
        )
        again = await rows.apply(
            unit, 1, "reader", "deliver:1", digest, "ask_back", "reader", fields
        )
        assert duplicate == again and duplicate["state"] == "waiting_caller", duplicate
        stale = await rows.apply(
            unit, 1, "reader", "late-proof:" + uuid4().hex, digest, "ask_back", "reader", fields
        )
        after = await rows.load(ChildExchange(unit, 1, "reader", 1))
        assert first == after
        return {
            "duplicate": duplicate,
            "historical_hash": fields["reply_hash"],
            "stale": stale,
            "live_exchange": after["exchange"],
        }
    finally:
        await pool.close()


def verify_native(owner, steerer, server, run, folder):
    target = {
        "run_id": run,
        "address": "research/attempt:1/session:1/sub:searcher",
        "attempt": 1,
        "generation": 1,
    }
    commands = []
    for kind in ("interrupt", "relay"):
        request = {
            "kind": kind,
            "target": target,
            "payload": {"message": "Save the draft."} if kind == "interrupt" else {},
        }
        rid = uuid4().hex
        refusal = refused(steerer, "control_command", request, rid)
        repeat = refused(steerer, "control_command", request, rid)
        assert (
            refusal == repeat
            and refusal["code"] == "ACT_INVALID"
            and refusal["reason"] == "unsupported_target"
        ), refusal
        sender = json.loads((folder.parent / "provision.json").read_bytes())["steerer"]["principal"]
        # Scoped callers get a per-principal request namespace at request verification.
        lookup = {"run_id": run, "sender": sender, "id": str(uuid5(UUID(sender), rid))}
        reopened = owner.read("control_command_show", lookup)["receipt"]
        assert reopened["state"] == "unsupported_target" and reopened["applied"] is None
        commands.append({"request": request, "id": rid, "refusal": refusal, "reopened": reopened})
    server.continue_first.set()
    final = wait_for(
        lambda: r if (r := owner.read("run_show", {"run_id": run}))["status"] == "ended" else None,
        "Native child did not finish",
        90,
    )
    revision, body = reopen(owner, run, "research", "report")
    assert body == "native-finished" and final["accepted"], (body, final)
    save(
        folder / "steering.json",
        {
            "run_id": run,
            "arm": "native",
            "commands": commands,
            "final": final,
            "revision": revision,
            "body": body,
        },
    )


def run(args):
    owner, steerer = clients(args)
    doc = yaml.safe_load(args.candidate.read_bytes())
    doc["workflow"]["key"] = "child-steering-" + uuid4().hex[:10]
    doc["workflow"]["environment"]["model"] = "model:session3-child-control@1"
    doc["workflow"]["stages"][0]["instruction"] = (
        "Use the registered reader to select the requested series. Submit its returned result."
    )
    with ThreadingHTTPServer(("127.0.0.1", 18973), ChildControlGateway) as server:
        server.arm = args.arm
        for event in ("first", "second", "continue_first", "continue_second"):
            setattr(server, event, threading.Event())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            run = start_checked(yaml.safe_dump(doc).encode(), owner, steerer, args.out, {})
            print(run, flush=True)
            folder = args.out / run
            proof = {"run_id": run, "arm": args.arm, "commands": []}
            assert server.first.wait(70), "child did not reach first model turn"
            if args.arm == "native":
                verify_native(owner, steerer, server, run, folder)
                return
            target = {
                "run_id": run,
                "address": "research/attempt:1/session:1/sub:reader",
                "attempt": 1,
                "generation": 1,
            }
            marker = "child-correction-" + uuid4().hex

            def command(kind, payload, address=target):
                data = {"kind": kind, "target": address, "payload": payload}
                rid = uuid4().hex
                result = post(steerer, "control_command", data, rid)
                proof["commands"].append({"request": data, "accept": result, "id": rid})
                save(folder / "steering.json", proof)
                assert result["state"] == "accepted", result

            if args.arm == "relay":
                command("relay", {})
            else:
                command("tell", {"message": "Cite B."})
                raw = marker.encode()
                file = {
                    "ref": "B",
                    "hash": "sha256:" + hashlib.sha256(raw).hexdigest(),
                    "purpose": "source",
                }
                receipt = post(
                    steerer,
                    "control_add_context",
                    {"target": target, "ref": "B", "data_base64": base64.b64encode(raw).decode()},
                    uuid4().hex,
                )
                proof["file"] = receipt
                (folder / "B").write_bytes(raw)
                command("add_context", {"attachments": [file]})
                command("interrupt", {"message": "Save the draft."})
            server.continue_first.set()
            assert server.second.wait(75), "child did not reach second exchange"
            scope = json.loads(args.scope_proof.read_bytes())["unit"]
            late = asyncio.run(stale_reply(run, scope["tenant"], scope["application"]))
            proof["late_completion"] = late
            save(folder / "steering.json", proof)
            assert late["stale"] == {"error": "stale_exchange"}, late
            server.continue_second.set()
            result = wait_for(
                lambda: (
                    r
                    if (r := owner.read("run_show", {"run_id": run}))["status"] == "ended"
                    else None
                ),
                "Child did not complete",
                110,
            )
            assert result["accepted"], result
            revision, body = reopen(owner, run, "research", "report")
            expected = marker if args.arm == "message" else "relayed"
            entries = list(pages(owner.read, run, "run_entries", "entries", address="research"))
            for row in proof["commands"]:
                receipt = row["accept"]
                row["applied"] = owner.read(
                    "control_command_show",
                    {"run_id": run, "sender": receipt["actor"], "id": receipt["request_id"]},
                )["receipt"]
                assert row["applied"]["state"] == "applied", row
            proof.update(
                final=result,
                expected=expected,
                body=body,
                revision=revision,
                child_entries=[r for r in entries if "/sub:reader/" in r["address"]],
            )
            save(folder / "steering.json", proof)
            assert body == expected, (body, expected)
            assert any(
                r["kind"] == ("input_opened" if args.arm == "message" else "relay")
                for r in proof["child_entries"]
            )
        finally:
            server.continue_first.set()
            server.continue_second.set()
            server.shutdown()
            owner.http.close()
            steerer.http.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", required=True, choices=["message", "relay", "native"])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--scope-proof", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument(
        "--owner",
        type=Path,
        default=ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json",
    )
    run(parser.parse_args())
