"""Mizan API: accounts (JWT), the onboarding profile, and the legal workbench. Also serves the frontend.

    uvicorn mizan_api.main:create_app --factory --port 8000        (from backend/, see README.md)
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles

from mizan_api import google
from mizan_api.db import User, UsernameTaken, UserStore
from mizan_api.followup import parse_history
from mizan_api.pdfs import NotAnIssue, PdfLibrary, Unavailable
from mizan_api.schemas import Credentials, Profile, Session, UserOut, WorkbenchAnswer
from mizan_api.security import check_password, hash_password, make_token, read_token
from mizan_api.settings import Settings
from mizan_api.workbench import DOCUMENT_TYPES, NotReady, Workbench

log = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)


def current_user(request: Request, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> User:
    """The user of a valid bearer token, else 401."""
    user_id = read_token(creds.credentials, request.app.state.settings.jwt_secret) if creds else None
    user = request.app.state.users.get(user_id) if user_id is not None else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in", {"WWW-Authenticate": "Bearer"})
    return user


Me = Annotated[User, Depends(current_user)]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    users = UserStore(settings.db_path)
    workbench = Workbench(settings.workbench_mode, settings.workbench_config)
    pdfs = PdfLibrary(settings.pdf_dir, settings.pdf_cache)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await workbench.start()
        yield

    app = FastAPI(title="Mizan API", version="0.1.0", lifespan=lifespan)
    app.state.settings, app.state.users, app.state.workbench, app.state.pdfs = settings, users, workbench, pdfs
    app.state.google_transport = None                  # tests replace Google with a mock transport

    def session(user: User) -> Session:
        return Session(access_token=make_token(user.id, settings.jwt_secret, settings.token_hours), user=UserOut.of(user))

    # ------------------------------------------------------------------ accounts

    @app.post("/api/auth/signup", status_code=status.HTTP_201_CREATED)
    def signup(body: Credentials) -> Session:
        try:
            return session(users.create(body.username, hash_password(body.password)))
        except UsernameTaken:
            raise HTTPException(status.HTTP_409_CONFLICT, "username taken") from None

    @app.post("/api/auth/login")
    def login(body: Credentials) -> Session:
        user = users.by_username(body.username)
        if user is None or not check_password(body.password, user.password_hash):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong username or password")
        return session(user)

    # ------------------------------------------------------------------ Google sign-in

    def redirect_uri(request: Request) -> str:
        base = settings.public_url or str(request.base_url).rstrip("/")
        return f"{base}/api/auth/google/callback"

    @app.get("/api/auth/providers")
    def providers() -> dict[str, bool]:
        """Sign-in methods offered; the page shows the Google button only when it is configured."""
        return {"password": True, "google": bool(settings.google_client_id and settings.google_client_secret)}

    @app.get("/api/auth/google", include_in_schema=False)
    def google_start(request: Request) -> RedirectResponse:
        if not providers()["google"]:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Google sign-in is not configured")
        url, cookie = google.start(settings.google_client_id, redirect_uri(request), settings.jwt_secret)
        out = RedirectResponse(url, status.HTTP_302_FOUND)
        out.set_cookie(google.COOKIE, cookie, max_age=google.COOKIE_MINUTES * 60, httponly=True, samesite="lax",
                       secure=request.url.scheme == "https", path="/api/auth/google")
        return out

    @app.get("/api/auth/google/callback", include_in_schema=False)
    async def google_callback(request: Request, code: str = "", state: str = "", error: str = "") -> RedirectResponse:
        def back(fragment: str) -> RedirectResponse:
            out = RedirectResponse("/#" + fragment, status.HTTP_302_FOUND)
            out.delete_cookie(google.COOKIE, path="/api/auth/google")
            return out

        if error or not code or not providers()["google"]:
            return back("google_error=" + ("cancelled" if error == "access_denied" else "failed"))
        try:
            verifier = google.check_state(request.cookies.get(google.COOKIE), state, settings.jwt_secret)
            acc = await google.account(code, verifier, settings.google_client_id, settings.google_client_secret,
                                       redirect_uri(request), transport=request.app.state.google_transport)
        except google.GoogleError as exc:
            log.warning("Google sign-in failed: %s", exc)
            return back("google_error=failed")
        user = users.by_google(acc.sub) or users.create_google(
            acc.sub, acc.email, acc.name, (acc.email or "").split("@")[0] or (acc.name or "user"))
        return back("google_token=" + session(user).access_token)

    @app.get("/api/me")
    def me(user: Me) -> UserOut:
        return UserOut.of(user)

    @app.put("/api/profile")
    def save_profile(body: Profile, user: Me) -> UserOut:
        return UserOut.of(users.save_profile(user.id, body.name, body.background, list(body.intents), list(body.domains)))

    # ------------------------------------------------------------------ workbench

    @app.get("/api/health")
    def health() -> dict[str, object]:
        return {"ok": True, "workbench": "ready" if workbench.ready else (workbench.error or "loading")}

    @app.post("/api/workbench")
    async def ask(user: Me, question: Annotated[str, Form()] = "", lang: Annotated[str, Form()] = "fr",
                  history: Annotated[str, Form()] = "",
                  files: Annotated[list[UploadFile] | None, File()] = None) -> WorkbenchAnswer:
        """One chat message. `history`: the earlier turns of this chat, a JSON list of {question, answer}
        (the last 4 are used), so that a follow-up question is understood."""
        files = files or []
        if not question.strip() and not files:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a question or a document is required")
        if len(files) > settings.max_files:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"at most {settings.max_files} documents")
        documents = []
        for f in files:
            if Path(f.filename or "").suffix.lower() not in DOCUMENT_TYPES:
                raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "documents must be PDF or Word (.docx)")
            data = await f.read(settings.max_file_mb * 1024 * 1024 + 1)
            if len(data) > settings.max_file_mb * 1024 * 1024:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"documents are limited to {settings.max_file_mb} MB")
            documents.append((f.filename or "document", data))
        try:
            return await workbench.ask(question.strip(), documents, lang if lang in ("fr", "ar") else "fr",
                                       parse_history(history))
        except NotReady as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None

    @app.get("/api/pdf")
    async def pdf(url: str) -> FileResponse:
        """A Journal Officiel issue, same-origin, for the source viewer (joradp.dz blocks cross-origin reads).
        Public, like the gazette itself: PDF.js fetches it without the session."""
        try:
            path = await pdfs.get(url)
        except NotAnIssue:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "not a Journal Officiel issue URL") from None
        except Unavailable as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
        return FileResponse(path, media_type="application/pdf", filename=path.name, content_disposition_type="inline",
                            headers={"Cache-Control": "public, max-age=604800"})

    # ------------------------------------------------------------------ frontend

    page = settings.frontend_dir / "mizan-workbench.html"

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(page)

    if settings.frontend_dir.is_dir():
        app.mount("/static", StaticFiles(directory=settings.frontend_dir), name="static")
    return app
