"""Registry resolving S6 outbound adapters & env-only endpoint credentials (never in DB)."""

from __future__ import annotations

import json
import os
from typing import Optional

from backend.app.adapters.outbound.base import OutboundSyncAdapter, PartnerEndpointConfig
from backend.app.adapters.outbound.partner_a_outbound import PartnerAOutboundAdapter
from backend.app.adapters.outbound.partner_b_outbound import PartnerBOutboundAdapter


def load_outbound_endpoints_from_env(
    *,
    timeout_seconds: float = 5.0,
) -> dict[str, PartnerEndpointConfig]:
    """
    Reads partner outbound sync URLs & shared tokens strictly from environment variables.
    Supports `OUTBOUND_SYNC_ENDPOINTS_JSON` (`{source_code: {base_url, sync_token, timeout_seconds?}}`)
    or per-partner env vars (`PARTNER_A_SYNC_URL`, `PARTNER_B_SYNC_URL`, `PARTNER_SYNC_SHARED_TOKEN`).
    """
    resolved: dict[str, PartnerEndpointConfig] = {}
    raw_json = os.environ.get("OUTBOUND_SYNC_ENDPOINTS_JSON", "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, dict):
                for code, entry in parsed.items():
                    if not isinstance(entry, dict):
                        continue
                    resolved[str(code).strip()] = PartnerEndpointConfig(
                        source_code=str(code).strip(),
                        base_url=str(entry.get("base_url") or "").strip(),
                        sync_token=str(entry.get("sync_token") or "").strip(),
                        timeout_seconds=float(entry.get("timeout_seconds") or timeout_seconds),
                    )
        except Exception:
            pass

    shared_token = os.environ.get("PARTNER_SYNC_SHARED_TOKEN", "").strip()
    for code, env_key in (
        ("mock_partner_a", "PARTNER_A_SYNC_URL"),
        ("mock_partner_b", "PARTNER_B_SYNC_URL"),
    ):
        url = os.environ.get(env_key, "").strip()
        if url and code not in resolved:
            resolved[code] = PartnerEndpointConfig(
                source_code=code,
                base_url=url,
                sync_token=shared_token,
                timeout_seconds=timeout_seconds,
            )
    return resolved


class OutboundAdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, OutboundSyncAdapter] = {}
        self.register(PartnerAOutboundAdapter())
        self.register(PartnerBOutboundAdapter())

    def register(self, adapter: OutboundSyncAdapter) -> None:
        self._adapters[adapter.source_code] = adapter

    def get(self, source_code: str) -> Optional[OutboundSyncAdapter]:
        return self._adapters.get(source_code.strip())

    def list_codes(self) -> list[str]:
        return sorted(self._adapters.keys())

    def resolve_endpoint(
        self,
        source_code: str,
        *,
        overrides: Optional[dict[str, PartnerEndpointConfig]] = None,
        timeout_seconds: float = 5.0,
    ) -> PartnerEndpointConfig:
        mapping = overrides if overrides is not None else load_outbound_endpoints_from_env(timeout_seconds=timeout_seconds)
        return mapping.get(
            source_code,
            PartnerEndpointConfig(source_code=source_code, base_url="", sync_token="", timeout_seconds=timeout_seconds),
        )


DEFAULT_OUTBOUND_ADAPTER_REGISTRY = OutboundAdapterRegistry()
