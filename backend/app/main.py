"""FastAPI application entry point."""
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import (
    admin,
    auth,
    evaluation,
    incidents,
    investigations,
    knowledge,
    telemetry,
)
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger

log = get_logger("api")


def _reindex_if_embedding_model_changed() -> None:
    """Switching Demo <-> AI mode changes the embedding model; stored vectors from the
    other model are not comparable, so re-embed the knowledge base once at startup."""
    from sqlalchemy import func, select

    from app.db import session_scope
    from app.models import KnowledgeChunk
    from app.rag.embeddings import get_embedder
    from app.rag.store import reindex_all

    try:
        model = get_embedder().model_name
        with session_scope() as db:
            stale = db.scalar(select(func.count()).select_from(KnowledgeChunk).where(KnowledgeChunk.embedding_model != model))
            if stale:
                result = reindex_all(db)
                log.info("startup.kb_reindexed", stale_chunks=stale, **result)
    except Exception:  # noqa: BLE001
        log.exception("startup.kb_reindex_failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings = get_settings()
    if settings.seed_on_startup:
        from app.simulation.seed import seed_all

        try:
            seed_all()
        except Exception:  # noqa: BLE001
            log.exception("startup.seed_failed")
        _reindex_if_embedding_model_changed()
    log.info("api.started", mode=settings.effective_mode, inline_worker=settings.inline_worker)
    yield


DESCRIPTION = """
**OpsPulse** - AI incident investigation platform.

Authenticate with `POST /api/auth/login` (or the *Authorize* button, which uses `/api/auth/token`).
Demo users: `admin@opspulse.dev / admin123`, `engineer@opspulse.dev / engineer123`, `viewer@opspulse.dev / viewer123`.
"""

app = FastAPI(title="OpsPulse API", version=admin.VERSION, description=DESCRIPTION, lifespan=lifespan,
              docs_url="/api/docs", redoc_url="/api/redoc", openapi_url="/api/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    structlog.contextvars.bind_contextvars(request_id=request_id)
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:  # noqa: BLE001
        log.exception("request.unhandled", path=request.url.path)
        response = JSONResponse({"detail": "Internal server error", "request_id": request_id}, status_code=500)
    ms = int((time.perf_counter() - t0) * 1000)
    if not request.url.path.endswith("/stream"):
        log.info("request", method=request.method, path=request.url.path, status=response.status_code, ms=ms)
    response.headers["x-request-id"] = request_id
    structlog.contextvars.clear_contextvars()
    return response


for r in (auth.router, incidents.router, investigations.router, telemetry.router, knowledge.router,
          evaluation.router, admin.router):
    app.include_router(r)
