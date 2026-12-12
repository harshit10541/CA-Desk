"""The REST door (FastAPI). Translates HTTP to action calls; no rules here.

Principals come only from verified tokens:
- staff: Authorization: Bearer <staff session token>, from /api/auth/login
- client: Authorization: Bearer <client session token>, from /api/client/open
- upload page: the signed upload token in the URL
"""

from __future__ import annotations

import contextlib
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Header, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from cadesk.adapters.mail import ConsoleMailer
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.principal import Principal

log = logging.getLogger("cadesk.rest")

STATUS = {
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.INVALID_ARGUMENT: 400,
    ErrorCode.UPSTREAM_UNAVAILABLE: 503,
    ErrorCode.CONFIRMATION_REJECTED: 409,
}


class LoginBody(BaseModel):
    email: str
    password: str
    firm_id: str | None = None


class OpenBody(BaseModel):
    link_token: str


class SayBody(BaseModel):
    text: str


class DraftBody(BaseModel):
    subject: str
    body: str


class NoteBody(BaseModel):
    note: str = ""


class StatusBody(BaseModel):
    status: str


class QuestionBody(BaseModel):
    question: str


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ActionError(ErrorCode.FORBIDDEN, "Sign in first.")
    return authorization.split(" ", 1)[1].strip()


def _turn_json(out) -> dict[str, Any]:
    return {
        "agent": out.agent,
        "ended": out.ended,
        "events": [{"tool": e.tool, "args": e.args, "ok": e.ok, "result": e.result} for e in out.events],
    }


def create_app(container, *, run_scheduler: bool = True, static_dir: str | None = None) -> FastAPI:
    from cadesk.doors.mcp_server import build_mcp_server
    from cadesk.scheduler import run_forever

    settings = container.settings
    mcp = build_mcp_server(container)
    mcp_app = mcp.streamable_http_app(streamable_http_path="/", stateless_http=True, json_response=True,
                                      host="0.0.0.0")

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        import asyncio

        task = asyncio.create_task(run_forever(container)) if run_scheduler else None
        async with mcp.session_manager.run():
            yield
        if task:
            task.cancel()

    app = FastAPI(title="CA Desk", version="0.2.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                       allow_headers=["*"])

    @app.exception_handler(ActionError)
    async def _action_error(_: Request, err: ActionError) -> JSONResponse:
        return JSONResponse(status_code=STATUS[err.code], content={"error": err.to_dict()})

    def staff(authorization: str | None = Header(default=None)) -> Principal:
        return container.signer.staff_principal(_bearer(authorization))

    def client(authorization: str | None = Header(default=None)) -> Principal:
        return container.signer.client_principal(_bearer(authorization))

    # -- public ------------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict:
        return {
            "ok": True,
            "firm_id": settings.firm_id,
            "firm_name": settings.firm_name,
            "backends": {
                "database": settings.database_url.split(":", 1)[0],
                "tracker": settings.tracker_backend,
                "mail": settings.mail_backend,
                "calendar": settings.calendar_backend,
                "storage": settings.storage_backend,
                "llm": settings.llm_backend,
            },
            "config_problems": settings.problems(),
            "demo": settings.seed_demo,
        }

    @app.post("/api/auth/login")
    def login(body: LoginBody) -> dict:
        return container.staff.login(body.firm_id or settings.firm_id, body.email, body.password).model_dump()

    # -- staff ---------------------------------------------------------------------------

    @app.get("/api/me")
    def me(p: Principal = Depends(staff)) -> dict:
        return {"user_id": p.subject_id, "role": p.kind.value, "firm_id": p.firm_id, "firm_name": settings.firm_name}

    @app.get("/api/overview")
    def overview(p: Principal = Depends(staff)) -> dict:
        return container.staff.overview(p).model_dump(mode="json")

    @app.get("/api/clients/{client_id}")
    def client_detail(client_id: str, p: Principal = Depends(staff)) -> dict:
        return container.staff.client_detail(p, client_id).model_dump(mode="json")

    @app.post("/api/clients/{client_id}/call-link")
    def call_link(client_id: str, p: Principal = Depends(staff)) -> dict:
        return container.calls.create_call_link(p, client_id).model_dump()

    @app.post("/api/tracker/sync")
    def sync(p: Principal = Depends(staff)) -> dict:
        return container.tracker.sync_tracker(p).model_dump(mode="json")

    @app.post("/api/sweep")
    def sweep(p: Principal = Depends(staff)) -> dict:
        return container.sweep.run_sweep(p).model_dump()

    @app.get("/api/drafts")
    def drafts(status: str | None = None, p: Principal = Depends(staff)) -> dict:
        return container.sweep.list_drafts(p, status).model_dump(mode="json")

    @app.put("/api/drafts/{draft_id}")
    def edit_draft(draft_id: str, body: DraftBody, p: Principal = Depends(staff)) -> dict:
        return container.sweep.edit_draft(p, draft_id, body.subject, body.body).model_dump(mode="json")

    @app.post("/api/drafts/{draft_id}/approve")
    def approve(draft_id: str, p: Principal = Depends(staff)) -> dict:
        return container.sweep.approve_draft(p, draft_id).model_dump(mode="json")

    @app.post("/api/drafts/{draft_id}/reject")
    def reject(draft_id: str, p: Principal = Depends(staff)) -> dict:
        return container.sweep.reject_draft(p, draft_id).model_dump(mode="json")

    @app.get("/api/outbox")
    def outbox(p: Principal = Depends(staff)) -> dict:
        return container.sweep.list_outbox(p).model_dump(mode="json")

    @app.post("/api/outbox/dispatch")
    def dispatch(p: Principal = Depends(staff)) -> dict:
        return container.sweep.dispatch_outbox(p)

    @app.get("/api/escalations")
    def escalations(p: Principal = Depends(staff)) -> list:
        return [e.model_dump(mode="json") for e in container.staff.list_escalations(p)]

    @app.post("/api/escalations/{escalation_id}/resolve")
    def resolve(escalation_id: str, body: NoteBody, p: Principal = Depends(staff)) -> dict:
        return container.staff.resolve_escalation(p, escalation_id, body.note).model_dump(mode="json")

    @app.get("/api/callbacks")
    def callbacks(p: Principal = Depends(staff)) -> list:
        return [b.model_dump(mode="json") for b in container.staff.list_callbacks(p)]

    @app.post("/api/callbacks/{booking_id}/status")
    def callback_status(booking_id: str, body: StatusBody, p: Principal = Depends(staff)) -> dict:
        return container.staff.set_callback_status(p, booking_id, body.status).model_dump(mode="json")

    @app.get("/api/audit")
    def audit(tool: str | None = None, principal_id: str | None = None, call_id: str | None = None,
              outcome: str | None = None, text: str | None = None, p: Principal = Depends(staff)) -> dict:
        page = container.staff.audit_search(p, tool=tool, principal_id=principal_id, call_id=call_id,
                                            outcome=outcome, text=text)
        return page.model_dump(mode="json")

    @app.post("/api/qa")
    def qa(body: QuestionBody, p: Principal = Depends(staff)) -> dict:
        return container.qa.ask(p, body.question).model_dump()

    @app.get("/api/dev/mailbox")
    def mailbox(p: Principal = Depends(staff)) -> list:
        """Dev only: mail the console mailer 'sent', so the demo can show it."""
        if not isinstance(container.mailer, ConsoleMailer) or settings.is_production:
            raise ActionError(ErrorCode.NOT_FOUND, "Only available with MAIL_BACKEND=console.")
        return [m.__dict__ for m in reversed(container.mailer.sent)]

    # -- client (the call page) --------------------------------------------------------------

    @app.post("/api/client/open")
    def open_call(body: OpenBody) -> dict:
        opened = container.calls.open_call(body.link_token)
        principal = container.signer.client_principal(opened.session_token)
        out = container.gateway.start(principal)
        transcript = container.gateway.transcript(principal)
        return {**opened.model_dump(), "firm_name": settings.firm_name, "turn": _turn_json(out),
                "transcript": [t.model_dump(mode="json") for t in transcript]}

    @app.post("/api/client/say")
    def say(body: SayBody, p: Principal = Depends(client)) -> dict:
        text = body.text.strip()
        if not text:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "Say something first.")
        return _turn_json(container.gateway.hear(p, text[:1000]))

    @app.get("/api/client/transcript")
    def transcript(p: Principal = Depends(client)) -> list:
        return [t.model_dump(mode="json") for t in container.gateway.transcript(p)]

    @app.post("/api/client/end")
    def end(p: Principal = Depends(client)) -> dict:
        return container.calls.end_call(p)

    # -- uploads ------------------------------------------------------------------------------

    @app.get("/api/upload/{token}")
    def upload_info(token: str) -> dict:
        from cadesk.domain.models import DOC_LABELS, Client

        _, link, req = container.voice.upload_link_for(token)
        c = container.repo.get(Client, link.firm_id, link.client_id)
        return {"doc_label": DOC_LABELS[req.doc_type], "period": req.period, "client_name": c.name if c else "",
                "firm_name": settings.firm_name, "used": link.used_at is not None,
                "expired": container.clock.now() >= link.expires_at}

    @app.post("/api/upload/{token}")
    async def upload(token: str, file: UploadFile = File(...)) -> dict:
        import anyio

        data = await file.read()
        result = await anyio.to_thread.run_sync(container.voice.receive_upload, token, file.filename or "upload", data)
        return result.model_dump()

    # -- MCP and the web app -----------------------------------------------------------------------

    app.mount("/mcp", mcp_app)

    static = Path(static_dir) if static_dir else None
    if static and (static / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            candidate = (static / path).resolve()
            if path and candidate.is_file() and static.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(static / "index.html")
    else:
        @app.get("/", include_in_schema=False)
        def root() -> dict:
            return {"message": "CA Desk API is running. Build the frontend (cd frontend && npm run build) "
                               "or run its dev server on :5173.", "docs": "/docs", "at": datetime.now().isoformat()}

    return app
