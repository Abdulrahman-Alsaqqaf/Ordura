"""Reusable partner adapter contract tests proving Partner C extensibility
without modifying Cashier / Order Operations core code.
"""

from __future__ import annotations

from decimal import Decimal
import os
from pathlib import Path
from typing import Any, Optional

import pytest

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.adapters.base import BasePartnerAdapter
from backend.app.adapters.outbound.base import (
    OutboundCapabilityMatrix,
    OutboundDispatchResult,
    OutboundReconcileResult,
    OutboundSyncAdapter,
    PartnerEndpointConfig,
    classify_http_status,
    decimal_to_minor,
    sanitize_sync_error,
)
from backend.app.adapters.outbound.registry import (
    DEFAULT_OUTBOUND_ADAPTER_REGISTRY,
    OutboundAdapterRegistry,
)
from backend.app.adapters.registry import AdapterRegistry, DEFAULT_ADAPTER_REGISTRY
from backend.app.core.exceptions import ParseError

REPO_ROOT = Path(__file__).resolve().parent.parent


class _DummyInboundPartnerC(BasePartnerAdapter):
    @property
    def adapter_name(self) -> str:
        return "partner_c_contract_test"

    @property
    def adapter_version(self) -> str:
        return "1.0.0"

    def parse(self, raw_payload: bytes, source_config: Any, received_at: Any) -> Any:
        raise ParseError("not implemented in contract stub", reason_code="UNSUPPORTED_EVENT")


class _DummyOutboundPartnerC(OutboundSyncAdapter):
    @property
    def source_code(self) -> str:
        return "partner_c_contract_test"

    @property
    def brand_key(self) -> str:
        return "partner_c"

    @property
    def capabilities(self) -> OutboundCapabilityMatrix:
        return OutboundCapabilityMatrix(
            catalog_sync_mode="ITEM_DELTA",
            supports_price_update=True,
            supports_availability_toggle=True,
            promotions_mode="UNSUPPORTED",
            supports_scheduled_promos=False,
            supports_reconciliation_pull=False,
        )

    async def dispatch(
        self,
        *,
        endpoint: PartnerEndpointConfig,
        entity_type: str,
        operation: str,
        payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
        client: Any = None,
    ) -> OutboundDispatchResult:
        return OutboundDispatchResult(ok=True, http_status=200, retryable=False, ack_outcome="APPLIED")

    async def reconcile(
        self,
        *,
        endpoint: PartnerEndpointConfig,
        tenant_id: str,
        external_store_ids: list[str],
        client: Optional[Any] = None,
    ) -> OutboundReconcileResult:
        return OutboundReconcileResult(ok=False, error_message="CAPABILITY_UNSUPPORTED")


def test_default_inbound_and_outbound_registries_cover_partners_and_fail_closed():
    assert [name for name, _ in DEFAULT_ADAPTER_REGISTRY.list_registered()] == [
        "mock_partner_a",
        "mock_partner_b",
    ]
    assert DEFAULT_OUTBOUND_ADAPTER_REGISTRY.list_codes() == [
        "mock_partner_a",
        "mock_partner_b",
    ]
    assert DEFAULT_ADAPTER_REGISTRY.has("unknown_partner") is False
    with pytest.raises(ParseError) as exc_info:
        DEFAULT_ADAPTER_REGISTRY.get("unknown_partner")
    assert exc_info.value.reason_code == "UNSUPPORTED_EVENT"
    assert DEFAULT_OUTBOUND_ADAPTER_REGISTRY.get("unknown_partner") is None


def test_third_partner_registers_via_contract_without_touching_core():
    inbound_reg = AdapterRegistry([*([DEFAULT_ADAPTER_REGISTRY.get(n) for n, _ in DEFAULT_ADAPTER_REGISTRY.list_registered()]), _DummyInboundPartnerC()])
    assert inbound_reg.has("partner_c_contract_test") is True
    assert inbound_reg.get_version("partner_c_contract_test") == "1.0.0"

    outbound_reg = OutboundAdapterRegistry()
    outbound_reg.register(_DummyOutboundPartnerC())
    assert "partner_c_contract_test" in outbound_reg.list_codes()
    caps = outbound_reg.get("partner_c_contract_test").capabilities  # type: ignore[union-attr]
    assert caps.promotions_mode == "UNSUPPORTED"
    assert caps.supports_availability_toggle is True


def test_outbound_decimal_error_redaction_and_status_classification():
    assert decimal_to_minor(Decimal("2200.500")) == 2200500
    assert decimal_to_minor(Decimal("0.001")) == 1
    assert decimal_to_minor(Decimal("1999.999")) == 1999999

    scrubbed = sanitize_sync_error(
        "Bearer SuperSecretToken999 failed with password=my_db_pass token=abcdef1234",
        secret_values=("SuperSecretToken999",),
    )
    assert scrubbed is not None
    assert "SuperSecretToken999" not in scrubbed
    assert "my_db_pass" not in scrubbed
    assert "abcdef1234" not in scrubbed
    assert "<REDACTED>" in scrubbed

    assert classify_http_status(200)[0:2] == (True, False)
    assert classify_http_status(429)[0:2] == (False, True)
    assert classify_http_status(408)[0:2] == (False, True)
    assert classify_http_status(503)[0:2] == (False, True)
    assert classify_http_status(400)[0:2] == (False, False)
    assert classify_http_status(401)[0:2] == (False, False)
    assert classify_http_status(422)[0:2] == (False, False)


def test_cashier_order_ops_core_is_partner_agnostic():
    src = (REPO_ROOT / "backend" / "app" / "services" / "order_ops_service.py").read_text(encoding="utf-8")
    assert "mock_partner_a" not in src
    assert "mock_partner_b" not in src
    assert "wassali" not in src.lower()
    assert "luqma" not in src.lower()
