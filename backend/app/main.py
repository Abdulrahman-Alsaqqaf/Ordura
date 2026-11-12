from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.router import api_router
from backend.app.api.v1.health import router as health_router
from backend.app.core.config import settings
from backend.app.core.database import engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup and shutdown routines."""
    # Startup: engine is lazily initialized on first connect
    yield
    # Shutdown: cleanly dispose of database connection pools
    await engine.dispose()


def create_application() -> FastAPI:
    """FastAPI application factory."""
    app = FastAPI(
        title=settings.PROJECT_NAME,
        version="0.1.0",
        description="ORDURA - Order Data Integration & Analytics Platform for Multi-Delivery Restaurants",
        debug=settings.DEBUG,
        lifespan=lifespan,
    )

    # Basic CORS setup for local development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if settings.DEBUG else [],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Root-level health check endpoint
    app.include_router(health_router, prefix="", tags=["Root Health"])

    # Versioned API routes (/api/v1)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    return app


app = create_application()
