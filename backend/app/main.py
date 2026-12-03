from __future__ import annotations

import importlib.util
import logging
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import sqlalchemy as sa
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.auth import auth_router, users_router
from app.db import (
    ACTIVE_JOB_STATUSES,
    AppError,
    Job,
    get_db,
    get_intelligence_callable,
    get_settings,
)
from app.document_agent import assistant_router
from app.documents import documents_router
from app.graph import graph_router
from app.notifications import notifications_router
from app.routing_routes import routing_router
from app.search import audit_router, search_router

logger = logging.getLogger("campusvault.api")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.storage_root()
    if settings.jwt_secret.startswith("dev-only-"):
        logger.warning("Using development default JWT_SECRET; set JWT_SECRET in environment for deployment.")
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="CampusVault API",
        version="1.0.0",
        description="Offline-first intelligent departmental document management backend.",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Range"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Disposition", "Content-Length"],
    )

    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        body = {"detail": exc.detail, "code": exc.code}
        if exc.extra:
            body.update(exc.extra)
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        safe_errors = [
            {"loc": list(err.get("loc", ())), "msg": str(err.get("msg", "")), "type": str(err.get("type", ""))}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Request validation failed",
                "code": "VALIDATION_ERROR",
                "errors": safe_errors,
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled API exception: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "code": "INTERNAL_SERVER_ERROR"},
        )

    @app.get("/api/health", tags=["health"])
    def health_check(db: Session = Depends(get_db)) -> JSONResponse:
        db_ok = False
        queued_jobs = 0
        active_jobs = 0
        try:
            db.execute(sa.text("SELECT 1"))
            db_ok = True
            queued_jobs = int(db.scalar(sa.select(sa.func.count(Job.id)).where(Job.status == "QUEUED")) or 0)
            active_jobs = int(
                db.scalar(
                    sa.select(sa.func.count(Job.id)).where(
                        Job.status.in_(tuple(s for s in ACTIVE_JOB_STATUSES if s != "QUEUED"))
                    )
                )
                or 0
            )
        except Exception:
            db_ok = False

        callables_ok = (
            get_intelligence_callable("process_document") is not None
            and get_intelligence_callable("embed_query") is not None
            and get_intelligence_callable("build_links") is not None
        )
        tesseract_ok = shutil.which("tesseract") is not None
        spacy_ok = importlib.util.find_spec("en_core_web_sm") is not None
        model_root = Path(settings.model_dir)
        minilm_ok = (model_root / "minilm" / "config.json").is_file() or (model_root / "config.json").is_file()
        intelligence_ready = callables_ok and tesseract_ok and spacy_ok and minilm_ok

        payload = {
            "status": "ok" if db_ok else "degraded",
            "database": "connected" if db_ok else "unavailable",
            "worker_queue": {
                "queued_jobs": queued_jobs,
                "active_jobs": active_jobs,
            },
            "intelligence_ready": intelligence_ready,
            "intelligence_components": {
                "module": callables_ok,
                "tesseract": tesseract_ok,
                "spacy_model": spacy_ok,
                "minilm_model": minilm_ok,
            },
        }
        return JSONResponse(status_code=200 if db_ok else 503, content=payload)

    app.include_router(auth_router, prefix="/api")
    app.include_router(users_router, prefix="/api")
    app.include_router(documents_router, prefix="/api")
    app.include_router(search_router, prefix="/api")
    app.include_router(graph_router, prefix="/api")
    app.include_router(audit_router, prefix="/api")
    app.include_router(assistant_router, prefix="/api")
    app.include_router(notifications_router, prefix="/api")
    app.include_router(routing_router, prefix="/api")

    return app


app = create_app()
