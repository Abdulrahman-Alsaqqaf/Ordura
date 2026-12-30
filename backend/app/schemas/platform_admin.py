"""Schemas of the platform administration read API. They carry no orders, sales, or settlement amounts."""
from datetime import datetime
from typing import Optional
import uuid

from pydantic import BaseModel, ConfigDict


class PlatformBranchDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    name: str
    code: str
    district: Optional[str] = None
    is_active: bool


class PlatformConnectedAppDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_code: str
    source_name: str
    is_active: bool


class PlatformRestaurantDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    name: str
    is_active: bool
    created_at: datetime
    branches: list[PlatformBranchDTO]
    apps: list[PlatformConnectedAppDTO]
    active_users_by_role: dict[str, int]


class PlatformOverviewDTO(BaseModel):
    """Restaurants with their branches, connected delivery apps, and number of active users by role."""

    model_config = ConfigDict(extra="forbid")
    restaurants: list[PlatformRestaurantDTO]


class PlatformAuditEventDTO(BaseModel):
    """A security event without the address, device, or stored details of the person behind it."""

    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    created_at: datetime
    action: str
    status: str
    restaurant_name: Optional[str] = None
