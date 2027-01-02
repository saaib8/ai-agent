"""ZORY AI Commerce Agent — application factory.

Run: ``uvicorn app.main:create_app --factory``

There is deliberately no module-level ``app``: building it would read settings
at import time, so merely importing this module would require a fully
configured environment.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.errors import register_exception_handlers
from app.api.middleware import TraceContextMiddleware
from app.api.routes.capabilities import router as capabilities_router
from app.api.routes.cart import router as cart_router
from app.api.routes.catalog import router as catalog_router
from app.api.routes.chat import router as chat_router
from app.api.routes.comparisons import router as comparisons_router
from app.api.routes.furniture_finder import router as furniture_finder_router
from app.api.routes.health import router as health_router
from app.api.routes.labels import router as labels_router
from app.api.routes.picks import router as picks_router
from app.api.routes.service_health import router as service_health_router
from app.api.routes.sessions import router as sessions_router
from app.api.routes.speech import router as speech_router
from app.api.routes.support import router as support_router
from app.api.routes.visualization import router as visualization_router
from app.core.config import Settings, get_settings
from app.core.lifespan import lifespan


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    # Interactive docs publish the whole API surface; off unless asked for.
    docs_on = settings.api.enable_docs
    app = FastAPI(
        title="ZORY AI Commerce Agent",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_on else None,
        redoc_url="/redoc" if docs_on else None,
        openapi_url="/openapi.json" if docs_on else None,
    )

    register_exception_handlers(app)

    # Added first so CORS (added last) wraps it, and so error responses still
    # carry the trace header.
    app.add_middleware(TraceContextMiddleware, header=settings.observability.trace_header)
    if settings.api.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.api.cors_origins),
            # Auth is not cookie-based, so credentialed CORS is never needed.
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["*"],
            expose_headers=[settings.observability.trace_header],
        )

    # Health sits outside the versioned prefix so probes are stable across
    # API versions (CLAUDE.md 25).
    app.include_router(health_router)
    # The public health check, reachable where the host proxies only the
    # versioned prefix; it adds the outside services /health does not probe.
    app.include_router(service_health_router, prefix=settings.api.prefix)
    app.include_router(capabilities_router, prefix=settings.api.prefix)
    # Everything a customer touches is versioned, so a later contract change is
    # a new prefix rather than a silent change under the old one.
    app.include_router(chat_router, prefix=settings.api.prefix)
    app.include_router(furniture_finder_router, prefix=settings.api.prefix)
    app.include_router(visualization_router, prefix=settings.api.prefix)
    app.include_router(catalog_router, prefix=settings.api.prefix)
    app.include_router(picks_router, prefix=settings.api.prefix)
    app.include_router(cart_router, prefix=settings.api.prefix)
    app.include_router(comparisons_router, prefix=settings.api.prefix)
    app.include_router(labels_router, prefix=settings.api.prefix)
    app.include_router(support_router, prefix=settings.api.prefix)
    app.include_router(sessions_router, prefix=settings.api.prefix)
    app.include_router(speech_router, prefix=settings.api.prefix)
    return app
