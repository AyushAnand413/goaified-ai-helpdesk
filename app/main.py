import asyncio
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import tracing, voice
from app.accounts import COOKIE, SESSION_SECONDS, Accounts, Login
from app.contracts import Action, AskRequest, Reply
from app.graph import Dependencies, Helpdesk
from app.history import display_question
from app.mcp_client import LeaveSessions
from app.model import get_provider
from app.retrieval import encoder, read_policies
from app.safety import blocked, redact
from app.settings import Settings
from app.tickets import DuplicateTicket


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger = logging.getLogger("uvicorn.error")
    # ASGI lifespan state is local to one event loop, even for a shared app.
    sessions = LeaveSessions()
    desk = getattr(app.state, "desk", None)
    prepare = desk is None and bool(os.getenv("LEAVE_PASSWORD"))
    if desk is None:
        desk = Helpdesk(replace(app.state.deps, leave=sessions.lookup))
    if prepare:
        sessions.prepare("E102")  # Demo account, no tool call or employee read.
    warm = None
    if os.getenv("POLICY_PASSWORD"):
        warm = asyncio.create_task(asyncio.to_thread(encoder))
    logger.info("Ready")
    try:
        yield {"desk": desk, "leave_sessions": sessions if prepare else None}
    finally:
        await sessions.close()
        if warm:
            await asyncio.gather(warm, return_exceptions=True)


ACCOUNT_DIR = Path(".local/desk")


def create_app(*, evaluation: bool = False) -> FastAPI:
    settings = Settings()
    settings.validate_web()
    app = FastAPI(title="HR and IT Helpdesk", lifespan=lifespan)

    from app.local_models import LocalModels

    app.state.deps = Dependencies(
        get_provider(settings), LocalModels(settings.model_dir)
    )

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(
            {"detail": "Check the request format and length."}, status_code=422
        )

    accounts = Accounts(ACCOUNT_DIR)
    app.state.accounts = accounts

    @app.middleware("http")
    async def privacy(request: Request, call_next):
        if request.method == "POST":
            origin = request.headers.get("origin")
            if (
                origin and origin != str(request.base_url).rstrip("/")
            ) or request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
                return JSONResponse(
                    {"detail": "Use the helpdesk tab to submit requests."},
                    status_code=403,
                )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    def current(request: Request):
        session = accounts.require(request.cookies.get(COOKIE, ""))
        if request.headers.get("X-Desk-View", session.view) != session.view:
            raise HTTPException(401, "This account has changed. Refresh to continue.")
        return session

    def start(request: Request, response: Response, employee: str, guest: bool):
        sid, session = accounts.start(request.cookies.get(COOKIE, ""), employee, guest)
        response.set_cookie(
            COOKIE,
            sid,
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        return session.profile()

    @app.post("/api/auth/login")
    def login(form: Login, request: Request, response: Response):
        employee = accounts.authenticate(
            form, request.client.host if request.client else "local"
        )
        return start(request, response, employee, False)

    @app.post("/api/auth/demo")
    def demo(request: Request, response: Response):
        return start(request, response, "E102", True)

    @app.get("/api/auth/session")
    def profile(request: Request):
        return current(request).profile()

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        current(request)
        accounts.logout(request.cookies[COOKIE])
        response.delete_cookie(COOKIE)
        return {"signed_out": True}

    @app.get("/api/history")
    async def history(request: Request):
        session = current(request)
        if request.state.leave_sessions:
            request.state.leave_sessions.prepare(session.employee)
        return session.workspace.history(session.view)

    @app.get("/api/policies/{section_id}")
    def policy(section_id: str, request: Request):
        current(request)
        # Resolve a citation against approved documents, never a client path.
        try:
            handbook = read_policies(Path("data/policies"))
        except (ValueError, OSError):
            raise HTTPException(503, "The handbook is unavailable.") from None
        source = handbook.get(section_id)
        if not source:
            raise HTTPException(404, "This policy section is unavailable.")
        sections = []
        for part in handbook.values():
            if (part.title, part.version, part.effective) != (
                source.title,
                source.version,
                source.effective,
            ):
                continue
            for value in (part.title, part.version, part.heading, part.text):
                if blocked(value) or redact(value) != value:
                    raise HTTPException(503, "This policy could not be verified.")
            sections.append(part.model_dump(include={"section_id", "heading", "text"}))
        return dict(
            title=source.title,
            version=source.version,
            effective=source.effective,
            sections=sections,
        )

    async def submit(text, request, spoken=False):
        session = current(request)
        chat = request.headers.get("X-Conversation")
        question = session.workspace.resolve_question(chat, text)
        if question is None:
            reply = Reply(
                status="unknown",
                answer="Could you specify the leave question or ticket number?",
            )
        else:
            reply = await request.state.desk.ask(
                question,
                employee=session.employee,
                evaluate=evaluation,
                tickets=session.workspace.tickets,
                session_id=request.cookies[COOKIE],
            )
        current(request)
        if not evaluation:
            reply.display_question = display_question(text)
            session.workspace.add(chat, reply, spoken, session.view)
        return reply

    @app.post("/api/tickets/{action}")
    def ticket(action: str, body: Action, request: Request):
        session = current(request)
        store = session.workspace.tickets
        sid = request.cookies[COOKIE]
        try:
            if action == "confirm":
                with tracing.confirmed_ticket(settings, evaluation):
                    receipt = store.create_ticket(body.token, sid, body.acknowledge)
                session.workspace.finish(body.token, receipt)
                return receipt
            if action == "cancel":
                store.cancel(body.token, sid)
                session.workspace.finish(body.token, None)
                return {"status": "Cancelled"}
        except DuplicateTicket:
            raise HTTPException(
                409, "Review the similar open ticket before creating another."
            ) from None
        except ValueError:
            raise HTTPException(
                409, "Draft unavailable. Request a new ticket."
            ) from None
        except Exception:
            raise HTTPException(503, "Could not finish. Please retry.") from None
        raise HTTPException(404, "Unknown action")

    @app.post("/api/ask")
    async def ask(body: AskRequest, request: Request) -> Reply:
        return await submit(body.question, request)

    @app.get("/health")
    def health(response: Response):
        response.headers["X-Helpdesk-Model"] = settings.model_id
        return {"status": "ok"}

    @app.post("/api/voice")
    async def speak(request: Request) -> Reply:
        current(request)
        audio = await voice.upload(request)
        try:
            transcript = await asyncio.to_thread(voice.transcribe, audio)
        except ValueError:
            raise HTTPException(
                422,
                "No usable audio. Speak clearly for up to two minutes and try again.",
            ) from None
        except Exception:
            raise HTTPException(
                503, "Speech unavailable. Please type instead."
            ) from None
        if not transcript.strip():
            raise HTTPException(422, "No speech heard. Please try again.")
        return await submit(transcript, request, True)

    app.mount("/", StaticFiles(directory="app/static", html=True))
    return app
