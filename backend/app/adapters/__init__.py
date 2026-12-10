"""
ORDURA Pure Partner Adapters Package (Phase 2 — Slice 2, MP-1).

Exports the adapter interface, immutable parse context, Partner A & B mock adapters,
and fail-closed adapter registry.
"""

from __future__ import annotations

from backend.app.adapters.base import AdapterParseContext, BasePartnerAdapter
from backend.app.adapters.partner_a import MockPartnerAAdapter
from backend.app.adapters.partner_b import MockPartnerBAdapter
from backend.app.adapters.registry import (
    DEFAULT_ADAPTER_REGISTRY,
    AdapterRegistry,
    create_default_adapter_registry,
)

__all__ = [
    "AdapterParseContext",
    "BasePartnerAdapter",
    "MockPartnerAAdapter",
    "MockPartnerBAdapter",
    "AdapterRegistry",
    "create_default_adapter_registry",
    "DEFAULT_ADAPTER_REGISTRY",
]
