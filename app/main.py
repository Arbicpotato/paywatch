import logging
import os
import re
import uuid
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import db as dbm
from . import extraction, jobqueue, settings_store, watchers
from .config import get_settings
from .deps import get_db
from .routers import audit, auth, demo, invoices, ops, review, settings, stats, users, whatsapp

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

_TRACE_OK = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    dbm.init_engine()
    dbm.init_db()
    with dbm.SessionLocal() as db:
        settings_store.apply_integrations(db)  # app-saved Slack/SMTP/etc. override .env before anything reads them
    s = get_settings()
    os.makedirs(s.storage_dir, exist_ok=True)
    with dbm.SessionLocal() as db:
        extraction.set_mode(settings_store.get(db, "extractor"))
    if s.worker_enabled:
        jobqueue.start_workers()
        watchers.start()
    try:
        yield
    finally:
        jobqueue.stop_workers()
        watchers.stop()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="PayWatch API",
        version="0.2.0",
        lifespan=lifespan,
        docs_url=None if s.env == "prod" else "/docs",
        redoc_url=None,
        openapi_url=None if s.env == "prod" else "/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(s.cors_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT"],
        allow_headers=["Content-Type", "Authorization", "X-Trace-Id"],
    )

    @app.middleware("http")
    async def trace_and_headers(request: Request, call_next):
        # Every request gets a trace id; it is echoed back and written into the audit trail.
        incoming = request.headers.get("x-trace-id", "")
        request.state.trace_id = incoming if _TRACE_OK.match(incoming) else uuid.uuid4().hex[:16]
        response = await call_next(request)
        response.headers["X-Trace-Id"] = request.state.trace_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(audit.router)
    app.include_router(invoices.router)
    app.include_router(review.router)
    app.include_router(stats.router)
    app.include_router(ops.router)
    app.include_router(settings.router)
    app.include_router(demo.router)
    app.include_router(whatsapp.router)

    # The web app: plain HTML, CSS and JavaScript, no build step. Same origin as the API, so cookies just work.
    web = Path(__file__).resolve().parent.parent / "frontend"
    if web.is_dir():
        app.mount("/app", StaticFiles(directory=str(web), html=True), name="web")

        @app.get("/", include_in_schema=False)
        def home():
            return RedirectResponse("/app/")

    @app.get("/health", tags=["system"])
    def health(db: Session = Depends(get_db)):
        try:
            db.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse(status_code=503, content={"status": "down", "db": False})
        return {"status": "ok", "db": True}

    return app


app = create_app()
