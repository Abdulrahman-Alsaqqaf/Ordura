"""Outbound partner catalog & promotions synchronization adapters (`ADR-007`, Slice S6)."""

from backend.app.adapters.outbound.base import (
    OutboundCapabilityMatrix,
    OutboundDispatchResult,
    OutboundReconcileResult,
    OutboundSyncAdapter,
    PartnerEndpointConfig,
    decimal_to_minor,
    sanitize_sync_error,
)
from backend.app.adapters.outbound.partner_a_outbound import PartnerAOutboundAdapter
from backend.app.adapters.outbound.partner_b_outbound import PartnerBOutboundAdapter
from backend.app.adapters.outbound.registry import (
    DEFAULT_OUTBOUND_ADAPTER_REGISTRY,
    OutboundAdapterRegistry,
    load_outbound_endpoints_from_env,
)

__all__ = [
    "OutboundCapabilityMatrix",
    "OutboundDispatchResult",
    "OutboundReconcileResult",
    "OutboundSyncAdapter",
    "PartnerEndpointConfig",
    "PartnerAOutboundAdapter",
    "PartnerBOutboundAdapter",
    "OutboundAdapterRegistry",
    "DEFAULT_OUTBOUND_ADAPTER_REGISTRY",
    "decimal_to_minor",
    "sanitize_sync_error",
    "load_outbound_endpoints_from_env",
]
