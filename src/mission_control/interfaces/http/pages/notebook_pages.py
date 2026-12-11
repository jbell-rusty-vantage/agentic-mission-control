"""Private notebook UI. Screen and keystrokes never pass through the record dispatcher."""

import asyncio
import re
from importlib.resources import files
from uuid import UUID

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from mission_control.application.control.control_surface import CONTROL_TAKEOVER_SHOW
from mission_control.application.people.takeover import Notebook
from mission_control.domain.surface.edge_types import Refusal
from mission_control.domain.surface.materialize import published_name

from .people_pages import PeoplePages, page_json


class NotebookPages:
    def __init__(self, people: PeoplePages, book: Notebook | None) -> None:
        self.people, self.book = people, book

    def routes(self) -> list[Route]:
        return [
            Route("/notebook/{handoff:uuid}", self.page),
            Route("/pages/notebook.js", self.script),
            Route("/notebook/{handoff:uuid}/edit", self.edit, methods=["POST"]),
        ]

    async def page(self, request: Request) -> Response:
        return HTMLResponse(
            """<!doctype html><html lang="en"><meta charset="utf-8"><title>Held workspace</title>
            <main><h1>Held workspace</h1>
<label>Private notebook<textarea id="screen"></textarea></label>
            <label>File name<input id="filename"></label>
<label>File contents<textarea id="contents"></textarea></label>
            <button>Save file</button><p role="status"></p></main>
<script src="/pages/notebook.js" defer></script></html>""",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; connect-src 'self'; "
                    "frame-ancestors 'none'; base-uri 'none'"
                ),
            },
        )

    async def script(self, request: Request) -> Response:
        return Response(
            files(__package__).joinpath("notebook.js").read_text(encoding="utf8"),
            media_type="application/javascript",
        )

    async def edit(self, request: Request) -> Response:
        refused = JSONResponse(
            {"state": "MCF06"}, status_code=403, headers={"Cache-Control": "no-store"}
        )
        if not self.book or not self.people.origin_matches(request):
            return refused
        try:
            takeover_show = published_name(CONTROL_TAKEOVER_SHOW)
            _, call = await self.people.dispatcher.authenticate(
                self.people.session(request), takeover_show
            )
            if isinstance(call, Refusal) or not call.authority_reader.allows(takeover_show):
                return refused
            call = call.for_operation(takeover_show)
            q = request.query_params
            handoff = str(request.path_params["handoff"])
            sandbox = str(UUID(q["sandbox"]))
            epoch = int(q["epoch"])
            target = {
                "run_id": str(UUID(q["run_id"])),
                "address": q["address"],
                "attempt": int(q["attempt"]),
                "generation": int(q["generation"]),
            }
            check = await self.people.rows.transfer(
                call,
                "notebook",
                None,
                {"target": target, "handoff": handoff, "sandbox": sandbox, "expected_epoch": epoch},
                {},
            )
            if check.get("state") != "held_by_person":
                return refused
            data = await page_json(request, 96000)
            edit = None
            if data:
                if set(data) != {"screen", "filename", "contents"} or not all(
                    isinstance(v, str) for v in data.values()
                ):
                    return refused
                if not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,63}", data["filename"]):
                    return refused
                content = data["contents"].encode()
                if len(content) > 65536 or len(data["screen"].encode()) > 8192:
                    return refused
                edit = data["screen"], data["filename"], content
            out = await asyncio.to_thread(
                self.book.person, sandbox, epoch, handoff, str(call.subject), edit
            )
            return JSONResponse(out, headers={"Cache-Control": "no-store"})
        except (TypeError, ValueError, KeyError):
            return refused
