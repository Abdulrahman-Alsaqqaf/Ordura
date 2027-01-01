from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.app.core.config import API_CONTRACT_VERSION, settings
from backend.app.core.database import check_db_connection

router = APIRouter(tags=["Health"])


class DatabaseHealth(BaseModel):
    connected: bool
    details: str


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str
    version: str
    database: DatabaseHealth


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Application & Database Health Check",
    description="Returns current server status, environment, and PostgreSQL connection health.",
)
async def get_health():
    """Inspects service status and executes a lightweight database check."""
    db_connected, db_details = await check_db_connection()

    overall_status = "healthy" if db_connected else "degraded"
    status_code = status.HTTP_200_OK if db_connected else status.HTTP_503_SERVICE_UNAVAILABLE

    payload = {
        "status": overall_status,
        "service": settings.PROJECT_NAME,
        "environment": settings.ENVIRONMENT,
        "version": API_CONTRACT_VERSION,
        "database": {
            "connected": db_connected,
            "details": db_details,
        },
    }

    return JSONResponse(status_code=status_code, content=payload)
