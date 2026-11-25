"""
ORDURA Authentication & Token Pydantic Schemas.
"""

from typing import List, Optional
import uuid
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class LoginRequest(BaseModel):
    """User login request payload."""
    email: EmailStr
    password: str = Field(..., min_length=1, description="Plaintext user password")


class TokenResponse(BaseModel):
    """Token response returned upon successful authentication or refresh."""
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(..., description="Access token expiration in seconds")
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    tenant_id: Optional[uuid.UUID] = None


class RefreshTokenRequest(BaseModel):
    """Payload to refresh an expired access token."""
    refresh_token: str = Field(..., description="Valid JWT refresh token")


class CurrentUserResponse(BaseModel):
    """Authenticated user profile with assigned branches."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: str
    tenant_id: Optional[uuid.UUID] = None
    is_active: bool
    assigned_branch_ids: List[uuid.UUID] = Field(
        default_factory=list,
        description="List of branch IDs this user is authorized to supervise",
    )
