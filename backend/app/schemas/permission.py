"""Pydantic v2 schemas for Dynamic Permissions (`ADR-008`, Slice S1)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field


class PermissionDefinitionDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    key: str
    category: str
    description_ar: str


class UserPermissionOverrideDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    user_id: uuid.UUID
    permission_key: str
    branch_id: Optional[uuid.UUID] = None
    is_granted: bool
    granted_by_user_id: Optional[uuid.UUID] = None
    created_at: datetime
    updated_at: datetime


class EffectivePermissionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    role: str
    branch_id: Optional[uuid.UUID] = None
    effective_permissions: list[str]
    overrides: list[UserPermissionOverrideDTO] = Field(default_factory=list)


class UpsertUserPermissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permission_key: str = Field(..., min_length=1, max_length=64)
    branch_id: Optional[uuid.UUID] = None
    is_granted: bool = True
