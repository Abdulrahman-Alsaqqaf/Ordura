from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app.api.router import api_router
from backend.app.api.v1.health import router as health_router
from backend.app.core.config import API_CONTRACT_VERSION, Settings, settings, validate_production_fail_closed
from backend.app.core.database import engine


class SecurityHeadersMiddleware:
    """Pure ASGI middleware attaching baseline HTTP security headers without buffering."""

    def __init__(self, app: Any, *, is_production: bool) -> None:
        self._app = app
        self._is_production = is_production

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        sensitive_no_store = (
            path.startswith("/api/v1/auth")
            or path.startswith("/api/v1/ingest")
            or path.startswith("/api/v1/settlements")
        )

        async def _send_with_headers(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers: list[tuple[bytes, bytes]] = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in headers}

                def _add(name: bytes, value: bytes) -> None:
                    if name.lower() not in existing:
                        headers.append((name, value))
                        existing.add(name.lower())

                _add(b"x-content-type-options", b"nosniff")
                _add(b"x-frame-options", b"DENY")
                _add(b"referrer-policy", b"strict-origin-when-cross-origin")
                _add(b"permissions-policy", b"camera=(), microphone=(), geolocation=()")
                if sensitive_no_store:
                    _add(b"cache-control", b"no-store")
                if self._is_production:
                    _add(
                        b"strict-transport-security",
                        b"max-age=31536000; includeSubDomains",
                    )
                message["headers"] = headers
            await send(message)

        await self._app(scope, receive, _send_with_headers)


# No route takes files; the largest legitimate body, a partner event, has its own 256 KiB limit.
MAX_REQUEST_BODY_BYTES = 1024 * 1024


class RequestBodyLimitMiddleware:
    """Refuses oversized bodies with 413 before a route holds them in memory, whatever length was declared."""

    def __init__(self, app: Any) -> None:
        self._app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        declared = dict(scope.get("headers") or ()).get(b"content-length", b"0")
        if declared.isdigit() and int(declared) > MAX_REQUEST_BODY_BYTES:
            await JSONResponse({"detail": "Request body too large."}, status_code=413)(scope, receive, send)
            return

        received = 0

        async def _limited_receive() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_REQUEST_BODY_BYTES:
                raise HTTPException(413, detail="Request body too large.")
            return message

        await self._app(scope, _limited_receive, send)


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
    """FastAPI application factory with fail-closed security config, headers, and explicit CORS."""
    active_settings = settings_obj if settings_obj is not None else settings
    validate_production_fail_closed(active_settings)
    is_prod = active_settings.ENVIRONMENT == "production"

    app = FastAPI(
        title=active_settings.PROJECT_NAME,
        version=API_CONTRACT_VERSION,
        description="ORDURA - Order Data Integration & Analytics Platform for Multi-Delivery Restaurants",
        debug=False if is_prod else active_settings.DEBUG,
        # Disable interactive OpenAPI/Swagger surfaces strictly in production
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
        # Sent by RequestBodyLimitMiddleware, so no route declares it.
        responses={413: {"description": "Request body over 1 MiB (256 KiB on partner intake)."}},
    )
    app.state.settings = active_settings

    # Added first, so it runs inside the header and CORS layers and its 413 carries their headers.
    app.add_middleware(RequestBodyLimitMiddleware)

    # Baseline HTTP security headers (HSTS enabled strictly in production)
    app.add_middleware(SecurityHeadersMiddleware, is_production=is_prod)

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
