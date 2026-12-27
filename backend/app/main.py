from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.router import api_router
from backend.app.api.v1.health import router as health_router
from backend.app.core.config import Settings, settings, validate_production_fail_closed
from backend.app.core.database import engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup and shutdown routines."""
    # Startup: re-validate active security invariants fail-closed before serving traffic
    active_settings: Settings = getattr(app.state, "settings", settings)
    validate_production_fail_closed(active_settings)
    try:
        if active_settings.EMBED_WORKERS_IN_API:
            from backend.app.core.embedded_workers import embedded_workers

            async with embedded_workers(active_settings):
                yield
        else:
            yield
    finally:
        await engine.dispose()


def create_application(settings_obj: Optional[Settings] = None) -> FastAPI:
    """FastAPI application factory with fail-closed security config and explicit CORS."""
    active_settings = settings_obj if settings_obj is not None else settings
    validate_production_fail_closed(active_settings)

    app = FastAPI(
        title=active_settings.PROJECT_NAME,
        version="0.1.0",
        description="ORDURA - Order Data Integration & Analytics Platform for Multi-Delivery Restaurants",
        debug=active_settings.DEBUG,
        lifespan=lifespan,
    )
    app.state.settings = active_settings

    # Explicit Origin allowlist unified with Auth Origin checks (NEVER '*' with credentials)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            active_settings.AUTH_CSRF_HEADER_NAME,
            "X-Request-Id",
        ],
    )

    # Root-level health check endpoint
    app.include_router(health_router, prefix="", tags=["Root Health"])

    # Versioned API routes (/api/v1)
    app.include_router(api_router, prefix=active_settings.API_V1_PREFIX)

    return app


app = create_application()
