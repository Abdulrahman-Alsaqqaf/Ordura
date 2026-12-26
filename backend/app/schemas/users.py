"""Pydantic v2 schemas for Restaurant User & Branch Assignment Management (`/api/v1/users`)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, EmailStr, Field

TenantManageableRole = Literal["RESTAURANT_ADMIN", "BRANCH_SUPERVISOR", "CASHIER"]


class UserSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    email: str
    full_name: str
    phone: Optional[str] = None
    role: TenantManageableRole
    is_active: bool
    assigned_branch_ids: list[uuid.UUID] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=150)
    phone: Optional[str] = Field(default=None, max_length=30)
    password: str = Field(..., min_length=8, max_length=128)
    role: TenantManageableRole
    branch_ids: list[uuid.UUID] = Field(default_factory=list)
    is_active: bool = True


class UpdateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: Optional[str] = Field(default=None, min_length=2, max_length=150)
    phone: Optional[str] = Field(default=None, max_length=30)
    role: Optional[TenantManageableRole] = None
    is_active: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)


class AssignUserBranchesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_ids: list[uuid.UUID] = Field(default_factory=list)
