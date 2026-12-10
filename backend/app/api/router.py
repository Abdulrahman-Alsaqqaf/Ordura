from fastapi import APIRouter

from backend.app.api.v1.auth import router as auth_router
from backend.app.api.v1.health import router as health_router
from backend.app.api.v1.ingest import router as ingest_router

api_router = APIRouter()

# Include version 1 routers
api_router.include_router(health_router, prefix="", tags=["Health"])
api_router.include_router(auth_router, prefix="/auth", tags=["Authentication"])
api_router.include_router(ingest_router, prefix="/ingest", tags=["Ingestion"])
