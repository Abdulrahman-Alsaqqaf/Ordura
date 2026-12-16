"""
ORDURA Active Partner Integration Read API Schema (Pre-Phase 3 Gate — Slice 4).

Provides an explicit, immutable allowlist DTO for `GET /api/v1/integrations/active`
so the Restaurant Dashboard can render partner/source filters safely without ever
exposing credentials, webhook secrets, signing keys, `source_configs`, `adapter_name`,
or internal tenant routing fields.

Architectural Boundaries:
- Pure schema module: ZERO imports from SQLAlchemy, FastAPI, Starlette, adapters, or workers.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, field_validator

from backend.app.schemas.common import validate_nonempty_trimmed_str


class ActiveIntegrationSummaryDTO(BaseModel):
    """
    Minimal non-secret active delivery partner integration summary returned by
    `GET /api/v1/integrations/active`.

    Allowlisted fields aligned 1-to-1 with physical columns of `public.integrations`
    joined with `public.delivery_partners`:
    - `integration_id`: `integrations.id`
    - `source_id`: `integrations.source_id` (`delivery_partners.id`)
    - `source_code`: `delivery_partners.code` (filter key for `GET /api/v1/orders?source_code=...`)
    - `source_name`: `delivery_partners.name` (human-readable partner display name)
    - `is_active`: `integrations.is_active` (always `true` for active endpoint results)

    Strictly forbids extra/secret fields (`extra="forbid"`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    integration_id: uuid.UUID
    source_id: uuid.UUID
    source_code: str
    source_name: str
    is_active: bool

    @field_validator("source_code", mode="before")
    @classmethod
    def _val_source_code(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="source_code", max_length=50)

    @field_validator("source_name", mode="before")
    @classmethod
    def _val_source_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="source_name", max_length=100)

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> bool:
        if not isinstance(v, bool):
            raise ValueError("'is_active' must be a strict boolean.")
        return v


__all__ = [
    "ActiveIntegrationSummaryDTO",
]
