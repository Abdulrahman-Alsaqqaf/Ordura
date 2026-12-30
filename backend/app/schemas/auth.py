"""
ORDURA Authentication & Token Pydantic Schemas (Pre-Phase 3 Gate — Slice 2).

Security Contract (`ORDURA_Decision_Freeze_Pre_Phase_3_v1.0.md §3`, Final CSRF Cookie Contract):
- Refresh tokens are transported strictly in `HttpOnly` host-only cookie `ordura_refresh_token`
  (`Path=/api/v1/auth`) and are NEVER included in JSON request or response bodies.
- Session-bound CSRF tokens are transported strictly via the host-only Double-Submit cookie
  `ordura_csrf_token` (`HttpOnly=False`, `Path=/`) and echoed in header `X-CSRF-Token` — NEVER
  returned in JSON responses.
- `TokenResponse` returns only the short-lived `access_token` and user profile claims.
"""

from datetime import datetime
from typing import List, Optional
import uuid

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class LoginRequest(BaseModel):
    """User login request payload."""

    email: EmailStr
    password: str = Field(..., min_length=1, description="Plaintext user password")


class TokenResponse(BaseModel):
    """
    Token response returned upon successful login or refresh.

    NEVER includes `refresh_token` or `csrf_token` (transported exclusively via cookies).
    """

    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(..., description="Access token expiration in seconds")
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    tenant_id: Optional[uuid.UUID] = None


class LogoutResponse(BaseModel):
    """Generic safe response for POST /api/v1/auth/logout."""

    model_config = ConfigDict(extra="forbid")

    status: str = "logged_out"


class PasswordResetRequestCreate(BaseModel):
    """Signed-out request for a new password."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr


class PasswordResetRequestReceipt(BaseModel):
    """Same answer for every email, so it never tells whether an account exists."""

    received: bool = True


class PasswordResetRequestDTO(BaseModel):
    """An open request, shown only to the admin who may set that account's password."""

    user_id: uuid.UUID
    full_name: str
    email: str
    role: str
    restaurant_name: str
    requested_at: datetime


class CurrentUserResponse(BaseModel):
    """Authenticated user profile with tenant display name and assigned branches."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: str
    tenant_id: Optional[uuid.UUID] = None
    tenant_name: Optional[str] = Field(
        default=None,
        description="Display name of the authenticated user's restaurant tenant, or null for platform-level users",
    )
    is_active: bool
    assigned_branch_ids: List[uuid.UUID] = Field(
        default_factory=list,
        description="List of branch IDs this user is authorized to supervise",
    )
