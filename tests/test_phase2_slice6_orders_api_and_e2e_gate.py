"""
ORDURA Phase 2 — Slice 6: Restaurant Dashboard Read APIs & Phase 2 E2E Exit Gate Suite.

Organized strictly into two isolated groups guarded by `F-14` (`tests/conftest.py`):

Part A — Offline Unit, Contract, Auth/RLS, OpenAPI & AST Purity Tests (`@pytest.mark.structural`):
1. `test_slice6_dto_schemas_exact_fields_3dp_money_and_exclusions_offline`
2. `test_slice6_require_tenant_dashboard_user_s6_d5_auth_rls_and_consistency_offline`
3. `test_slice6_order_query_service_branch_scope_filters_sorting_and_rls_offline`
4. `test_slice6_http_endpoints_rbac_validation_errors_and_serialization_offline`
5. `test_slice6_openapi_contract_and_docs_parity_offline`
6. `test_slice6_ast_boundaries_no_set_role_and_f14_zero_pg_offline`

ZERO PostgreSQL connections are opened in Part A (`engine.is_initialized is False`).

Part B — Live Phase 2 End-to-End 16-Scenario Acceptance Exit Gate (`@pytest.mark.db_integration`):
1. `test_live_slice6_exit_gate_scenarios_01_to_06_intake_parse_t2_and_tz_guard`
2. `test_live_slice6_exit_gate_scenarios_07_to_12_revisions_fsm_read_apis_rbac_and_idm`
3. `test_live_slice6_exit_gate_scenarios_13_14abc_15_16_t45_dual_path_freshness_and_invariants`
4. `test_live_slice6_exit_gate_scenario_14d_fail_closed_downgrade_004_under_migrator` (isolated `S6-D6`)

NEVER executed in Stage 6-A (`--collect-only` only); runs exclusively in Stage 6-B against the
isolated PostgreSQL 18.4 instance (`127.0.0.1:15432 / ordura_test`).
"""

from __future__ import annotations

import ast
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable, Optional
import uuid

import asyncpg
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.adapters.base import AdapterParseContext, BasePartnerAdapter
from backend.app.adapters.registry import AdapterRegistry
from backend.app.api import deps as api_deps
from backend.app.api.deps import (
    _extract_dashboard_token_claims,
    get_current_active_user,
    get_current_user,
    get_db,
    require_roles,
    require_tenant_dashboard_user,
)
from backend.app.api.v1.branches import get_order_query_service as get_branches_query_service
from backend.app.api.v1.ingest import get_intake_service
from backend.app.api.v1.orders import get_order_query_service as get_orders_query_service, require_orders_reader
from backend.app.core.config import (
    REQUIRED_WORKER_APPLY_ROLE,
    REQUIRED_WORKER_PARSE_ROLE,
    REQUIRED_WORKER_QUEUE_ROLE,
    Settings,
    validate_production_fail_closed,
)
from backend.app.core.database import (
    create_heartbeat_autocommit_engine,
    create_worker_session_factory,
    engine as app_engine_proxy,
)
from backend.app.core.exceptions import ConfigurationError
from backend.app.core.rls import SETTING_PLATFORM_ADMIN, SETTING_TENANT_ID
from backend.app.core.security import create_access_token, create_refresh_token
from backend.app.main import app
from backend.app.models.branch import Branch
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.order_models import Order, OrderItem, OrderStatusHistory
from backend.app.schemas.common import CANONICAL_ORDER_STATUSES, PaginatedResponse
from backend.app.schemas.ingestion import CanonicalEvent
from backend.app.schemas.order import (
    ORDER_SORT_FIELDS,
    ORDER_SORT_ORDERS,
    BranchSummaryDTO,
    OrderDetailDTO,
    OrderItemDTO,
    OrderListFilterParams,
    OrderStatusHistoryEntryDTO,
    OrderSummaryDTO,
    TenantDashboardPrincipal,
)
from backend.app.services.intake_service import (
    IntakeService,
    ProcessLocalRateLimiter,
    ReceiptResponse,
)
from backend.app.services.order_query_service import (
    BranchAccessDeniedError,
    OrderNotFoundError,
    OrderQueryService,
    escape_ilike_pattern,
)
from backend.app.workers.apply_event_processor import execute_apply_event
from backend.app.workers.dispatcher import JobDispatcher
from backend.app.workers.lifecycle import claim_next_job, record_transient_failure
from backend.app.workers.maintenance import (
    check_slice4_invariants,
    run_releaser_batch,
)
from backend.app.workers.parse_raw_processor import execute_parse_raw
from scripts.mock_partner_a_sender import (
    build_partner_a_order_upsert_payload,
    build_partner_a_status_change_payload,
    build_signed_ingest_request as build_partner_a_signed_request,
    fetch_partner_a_receipt,
    send_partner_a_event,
)
from scripts.mock_partner_b_sender import (
    build_partner_b_ticket_state_payload,
    build_partner_b_ticket_upsert_payload,
    fetch_partner_b_receipt,
    send_partner_b_event,
)
from scripts.seed_phase2_mvp_fixtures import (
    SYNTHETIC_EMAIL_DOMAIN,
    build_synthetic_dev_credentials_json,
    seed_phase2_mvp_fixtures_on_session,
)
from tests.conftest import (
    EXPLICIT_OFFLINE_TESTS_BY_PATH,
    PER_TEST_REQUIRED_DSNS,
    require_test_alembic_database_url,
    require_test_app_database_url,
    require_test_worker_database_url,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
API_CONTRACT_DOC_PATH = REPO_ROOT / "docs" / "api" / "phase2_backend_api_contract.md"

SLICE6_PRODUCTION_FILES: tuple[Path, ...] = (
    REPO_ROOT / "backend" / "app" / "schemas" / "order.py",
    REPO_ROOT / "backend" / "app" / "services" / "order_query_service.py",
    REPO_ROOT / "backend" / "app" / "api" / "v1" / "orders.py",
    REPO_ROOT / "backend" / "app" / "api" / "v1" / "branches.py",
    REPO_ROOT / "backend" / "app" / "api" / "deps.py",
    REPO_ROOT / "backend" / "app" / "api" / "router.py",
)

FORBIDDEN_API_FIELDS: frozenset[str] = frozenset(
    {
        "raw_payload",
        "source_extras",
        "content_hash",
        "content_hash_version",
        "menu_item_id",
        "tenant_id",
        "integration_id",
        "hashed_password",
        "dev_secret",
    }
)


# =============================================================================
# Offline Fake AsyncSession & Helper Builders (ZERO PostgreSQL)
# =============================================================================


class _FakeMappings:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def one(self) -> dict[str, Any]:
        if len(self._rows) != 1:
            raise AssertionError(f"Expected 1 row, got {len(self._rows)}")
        return self._rows[0]

    def one_or_none(self) -> Optional[dict[str, Any]]:
        if not self._rows:
            return None
        if len(self._rows) > 1:
            raise AssertionError(f"Expected <= 1 row, got {len(self._rows)}")
        return self._rows[0]


class _FakeResult:
    def __init__(
        self,
        *,
        rows: Optional[list[dict[str, Any]]] = None,
        tuples: Optional[list[tuple[Any, ...]]] = None,
        scalar_value: Any = None,
        has_scalar: bool = False,
    ) -> None:
        self._rows = rows or []
        self._tuples = tuples or []
        self._scalar_value = scalar_value
        self._has_scalar = has_scalar

    def mappings(self) -> _FakeMappings:
        return _FakeMappings(self._rows)

    def scalar_one_or_none(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        if not self._rows:
            return None
        first_vals = list(self._rows[0].values())
        return first_vals[0] if first_vals else None

    def scalar_one(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        if len(self._rows) != 1:
            raise AssertionError(f"Expected 1 scalar row, got {len(self._rows)}")
        return next(iter(self._rows[0].values()))

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._tuples)


class _RecordingFakeAsyncSession:
    """In-memory fake AsyncSession recording SQL statements, RLS set_config calls, and tx state."""

    def __init__(
        self,
        handler: Callable[[str, dict[str, Any], Any], _FakeResult],
        *,
        role_name: str = "ordura_app",
    ) -> None:
        self._handler = handler
        self._role_name = role_name
        self._in_tx = False
        self.executed_sql: list[tuple[str, dict[str, Any]]] = []
        self.config_calls: list[tuple[str, str]] = []
        self.role_verified: bool = False

    def in_transaction(self) -> bool:
        return self._in_tx

    async def begin(self) -> None:
        self._in_tx = True

    async def execute(self, statement: Any, params: Optional[dict[str, Any]] = None) -> _FakeResult:
        compiled_sql = str(
            statement.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": False},
            )
        )
        bound_params = dict(params or {})
        self.executed_sql.append((compiled_sql, bound_params))

        # 1. Intercept direct ordura_app role verification (`switch_to_app_role`)
        if "FROM pg_catalog.pg_roles sr" in compiled_sql:
            self.role_verified = True
            return _FakeResult(
                rows=[
                    {
                        "session_role": self._role_name,
                        "current_role": self._role_name,
                        "session_rolsuper": False,
                        "session_rolbypassrls": False,
                        "current_rolsuper": False,
                        "current_rolbypassrls": False,
                    }
                ]
            )

        # 2. Intercept transaction-local `set_config`
        if "pg_catalog.set_config" in compiled_sql:
            self.config_calls.append((str(bound_params["name"]), str(bound_params["val"])))
            return _FakeResult(scalar_value=bound_params.get("val"), has_scalar=True)

        return self._handler(compiled_sql, bound_params, statement)


@dataclass
class _FakeUserRow:
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    email: str
    role: str
    is_active: bool = True


def _sample_order_summary(
    *,
    order_id: Optional[uuid.UUID] = None,
    branch_id: Optional[uuid.UUID] = None,
    source_id: Optional[uuid.UUID] = None,
    external_order_id: str = "PA-ORD-1001",
    total_amount: Decimal = Decimal("95.500"),
) -> OrderSummaryDTO:
    return OrderSummaryDTO(
        id=order_id or uuid.uuid4(),
        external_order_id=external_order_id,
        source_id=source_id or uuid.uuid4(),
        source_code="mock_partner_a",
        source_name="Synthetic Mock Partner A",
        branch_id=branch_id or uuid.uuid4(),
        branch_code="ALP-RYD-01",
        branch_name="Branch Alpha-Main",
        status="PREPARING",
        placed_at=datetime(2026, 12, 7, 11, 29, 45, tzinfo=timezone.utc),
        status_event_time=datetime(2026, 12, 7, 11, 35, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 7, 11, 35, 2, tzinfo=timezone.utc),
        currency="SAR",
        total_amount=total_amount,
        items_count=1,
        has_quality_warning=False,
        status_conflict=False,
    )


def _sample_order_detail(
    *,
    order_id: Optional[uuid.UUID] = None,
    branch_id: Optional[uuid.UUID] = None,
) -> OrderDetailDTO:
    oid = order_id or uuid.uuid4()
    bid = branch_id or uuid.uuid4()
    item = OrderItemDTO(
        id=uuid.uuid4(),
        line_no=1,
        external_item_id="SKU-BURGER-01",
        item_name="Classic Beef Burger",
        item_description="Chargrilled patty with aged cheddar",
        unit_price=Decimal("40.000"),
        quantity=2,
        line_total=Decimal("80.000"),
        options=[{"name": "Extra Cheddar", "price_delta": "5.000", "quantity": 1}],
    )
    return OrderDetailDTO(
        id=oid,
        external_order_id="PA-ORD-1001",
        source_id=uuid.uuid4(),
        source_code="mock_partner_a",
        source_name="Synthetic Mock Partner A",
        branch_id=bid,
        branch_code="ALP-RYD-01",
        branch_name="Branch Alpha-Main",
        status="PREPARING",
        placed_at=datetime(2026, 12, 7, 11, 29, 45, tzinfo=timezone.utc),
        status_event_time=datetime(2026, 12, 7, 11, 35, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 7, 11, 35, 2, tzinfo=timezone.utc),
        currency="SAR ",
        total_amount=Decimal("95.5"),
        items_count=1,
        has_quality_warning=False,
        status_conflict=False,
        received_at=datetime(2026, 12, 7, 11, 30, 1, tzinfo=timezone.utc),
        source_status_raw="KITCHEN_PREPARING",
        status_received_at=datetime(2026, 12, 7, 11, 35, 1, tzinfo=timezone.utc),
        status_origin="SOURCE",
        subtotal_amount=Decimal("80"),
        discount_total=Decimal("5.0"),
        delivery_fee=Decimal("10.00"),
        tax_total=Decimal("10.500"),
        source_version=2,
        source_updated_at=None,
        cancelled_at=None,
        cancel_reason_raw=None,
        items=[item],
    )


# =============================================================================
# PART A — OFFLINE TESTS (`@pytest.mark.structural`, ZERO PostgreSQL)
# =============================================================================


@pytest.mark.structural
def test_slice6_dto_schemas_exact_fields_3dp_money_and_exclusions_offline():
    """
    Verifies S6-D1, S6-D3, and S6-D4 contracts offline:
    - Exact 1-to-1 field alignment with physical SQLAlchemy models (Branch, Order, OrderItem,
      OrderStatusHistory, DeliveryPartner).
    - Strict exclusion of `raw_payload`, `source_extras`, `content_hash`, `content_hash_version`,
      `menu_item_id`, `tenant_id`, `integration_id` (`extra='forbid'`).
    - Monetary `Decimal` in Python memory and fixed 3-decimal JSON strings in JSON output.
    - Full `OrderListFilterParams` validation matrix (mutually exclusive source filters, no CSV
      statuses, timezone-aware inclusive `placed_from`/`placed_to`, `sort_by`/`sort_order`, `search`).
    """
    assert app_engine_proxy.is_initialized is False

    # 1. Exact physical schema column alignment
    branch_cols = set(Branch.__table__.c.keys())
    order_cols = set(Order.__table__.c.keys())
    item_cols = set(OrderItem.__table__.c.keys())
    history_cols = set(OrderStatusHistory.__table__.c.keys())
    partner_cols = set(DeliveryPartner.__table__.c.keys())

    assert set(BranchSummaryDTO.model_fields.keys()) == {
        "id", "code", "name", "city", "district", "is_active"
    }
    assert set(BranchSummaryDTO.model_fields.keys()).issubset(branch_cols)

    expected_summary_fields = {
        "id", "external_order_id", "source_id", "source_code", "source_name",
        "branch_id", "branch_code", "branch_name", "status", "placed_at",
        "status_event_time", "updated_at", "currency", "total_amount", "delivery_fee",
        "items_count", "has_quality_warning", "status_conflict",
    }
    assert set(OrderSummaryDTO.model_fields.keys()) == expected_summary_fields
    assert {"code", "name"}.issubset(partner_cols)
    assert {"code", "name"}.issubset(branch_cols)
    direct_summary_order_cols = expected_summary_fields - {
        "source_code", "source_name", "branch_code", "branch_name", "items_count"
    }
    assert direct_summary_order_cols.issubset(order_cols)

    expected_item_fields = {
        "id", "line_no", "external_item_id", "item_name", "item_description",
        "unit_price", "quantity", "line_total", "options",
    }
    assert set(OrderItemDTO.model_fields.keys()) == expected_item_fields
    assert expected_item_fields.issubset(item_cols)
    assert "menu_item_id" not in expected_item_fields

    expected_detail_only_fields = {
        "received_at", "source_status_raw", "status_received_at", "status_origin",
        "subtotal_amount", "discount_total", "tax_total",
        "source_version", "source_updated_at", "cancelled_at", "cancel_reason_raw",
        "items",
    }
    assert set(OrderDetailDTO.model_fields.keys()) == (
        expected_summary_fields | expected_detail_only_fields
    )
    assert (expected_detail_only_fields - {"items"}).issubset(order_cols)
    # Complete 29-column accounting of `orders`: 24 exposed + 5 explicitly excluded
    excluded_order_cols = {
        "tenant_id", "integration_id", "content_hash", "content_hash_version", "source_extras"
    }
    assert (direct_summary_order_cols | (expected_detail_only_fields - {"items"}) | excluded_order_cols) == order_cols
    assert len(order_cols) == 29

    expected_history_fields = {
        "id", "status", "previous_status", "origin", "source_status_raw",
        "mapping_version", "event_time", "received_at", "clock_skew_ms",
        "applied", "transition_kind", "ignored_reason",
    }
    assert set(OrderStatusHistoryEntryDTO.model_fields.keys()) == expected_history_fields
    assert expected_history_fields.issubset(history_cols)

    # Zero forbidden fields in ANY DTO
    for dto_cls in (
        BranchSummaryDTO,
        OrderSummaryDTO,
        OrderItemDTO,
        OrderDetailDTO,
        OrderStatusHistoryEntryDTO,
    ):
        assert set(dto_cls.model_fields.keys()).isdisjoint(FORBIDDEN_API_FIELDS)

    # 2. Monetary Decimal in Python + exact fixed 3-decimal JSON strings
    detail = _sample_order_detail()
    assert isinstance(detail.total_amount, Decimal)
    assert detail.total_amount == Decimal("95.500")
    assert detail.currency == "SAR"  # trimmed CHAR(3)
    assert detail.subtotal_amount == Decimal("80.000")
    assert detail.discount_total == Decimal("5.000")
    assert detail.delivery_fee == Decimal("10.000")
    assert detail.tax_total == Decimal("10.500")

    json_dict = detail.model_dump(mode="json")
    assert json_dict["total_amount"] == "95.500"
    assert isinstance(json_dict["total_amount"], str)
    assert json_dict["subtotal_amount"] == "80.000"
    assert json_dict["discount_total"] == "5.000"
    assert json_dict["delivery_fee"] == "10.000"
    assert json_dict["tax_total"] == "10.500"
    assert json_dict["items"][0]["unit_price"] == "40.000"
    assert json_dict["items"][0]["line_total"] == "80.000"
    assert json_dict["items"][0]["quantity"] == 2
    assert isinstance(json_dict["items"][0]["quantity"], int)
    assert json_dict["items"][0]["item_description"] == "Chargrilled patty with aged cheddar"
    assert FORBIDDEN_API_FIELDS.isdisjoint(set(json_dict.keys()))
    assert FORBIDDEN_API_FIELDS.isdisjoint(set(json_dict["items"][0].keys()))

    # Reject binary float and extra forbidden fields
    with pytest.raises(ValidationError):
        OrderItemDTO(
            id=uuid.uuid4(),
            line_no=1,
            item_name="Float Rejected",
            unit_price=12.5,  # type: ignore[arg-type]
            quantity=1,
            line_total=Decimal("12.500"),
        )
    with pytest.raises(ValidationError):
        OrderDetailDTO(**detail.model_dump(mode="python"), source_extras={"foo": "bar"})  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        OrderItemDTO(**detail.items[0].model_dump(mode="python"), menu_item_id=uuid.uuid4())  # type: ignore[call-arg]

    # 3. OrderListFilterParams rules (`S6-D3`)
    f_ok = OrderListFilterParams(
        page=2,
        page_size=50,
        statuses=("PREPARING", "READY", "PREPARING"),
        source_code=" mock_partner_a ",
        search="  ORD_100%\\X  ",
        placed_from=datetime(2026, 12, 7, 14, 0, 0, tzinfo=timezone(timedelta(hours=3))),
        placed_to=datetime(2026, 12, 7, 11, 0, 0, tzinfo=timezone.utc),  # equal inclusive bound!
        sort_by="total_amount",
        sort_order="asc",
    )
    assert f_ok.statuses == ("PREPARING", "READY")
    assert f_ok.source_code == "mock_partner_a"
    assert f_ok.search == "ORD_100%\\X"
    assert f_ok.placed_from == datetime(2026, 12, 7, 11, 0, 0, tzinfo=timezone.utc)
    assert f_ok.placed_to == datetime(2026, 12, 7, 11, 0, 0, tzinfo=timezone.utc)
    assert escape_ilike_pattern("ORD_100%\\X") == "ORD\\_100\\%\\\\X"

    # Blank search normalizes to None
    assert OrderListFilterParams(search="   ").search is None

    # Mutually exclusive source_code & source_id rejected
    with pytest.raises(ValidationError, match="mutually exclusive"):
        OrderListFilterParams(source_code="mock_partner_a", source_id=uuid.uuid4())

    # CSV status string rejected
    with pytest.raises(ValidationError):
        OrderListFilterParams(statuses="PREPARING,READY")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        OrderListFilterParams(statuses=("PREPARING,READY",))  # type: ignore[arg-type]

    # Naive placed_from / placed_to rejected
    with pytest.raises(ValidationError):
        OrderListFilterParams(placed_from=datetime(2026, 12, 7, 11, 0, 0))
    with pytest.raises(ValidationError):
        OrderListFilterParams(placed_to=datetime(2026, 12, 7, 11, 0, 0))

    # Reversed bounds rejected
    with pytest.raises(ValidationError, match="placed_from"):
        OrderListFilterParams(
            placed_from=datetime(2026, 12, 8, 0, 0, 0, tzinfo=timezone.utc),
            placed_to=datetime(2026, 12, 7, 0, 0, 0, tzinfo=timezone.utc),
        )

    # Unsupported sort_by / sort_order rejected
    assert ORDER_SORT_FIELDS == ("placed_at", "updated_at", "total_amount")
    assert ORDER_SORT_ORDERS == ("desc", "asc")
    with pytest.raises(ValidationError):
        OrderListFilterParams(sort_by="status")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        OrderListFilterParams(sort_order="random")  # type: ignore[arg-type]

    # History entry supports negative clock_skew_ms and rejects float
    hist = OrderStatusHistoryEntryDTO(
        id=uuid.uuid4(),
        status="NEW",
        previous_status=None,
        origin="SOURCE",
        source_status_raw=None,
        mapping_version=None,
        event_time=datetime(2026, 12, 7, 11, 30, 0, tzinfo=timezone.utc),
        received_at=datetime(2026, 12, 7, 11, 30, 1, tzinfo=timezone.utc),
        clock_skew_ms=-1250,
        applied=True,
        transition_kind="NORMAL",
        ignored_reason=None,
    )
    assert hist.clock_skew_ms == -1250
    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice6_require_tenant_dashboard_user_s6_d5_auth_rls_and_consistency_offline():
    """
    Verifies S6-D5 & extra JWT/DB tenant_id consistency guard offline without PostgreSQL:
    - Missing / invalid / expired / refresh JWT -> 401 BEFORE opening DB session.
    - PLATFORM_SUPER_ADMIN -> verifies DB identity, resets RLS context, raises 403 Forbidden.
    - DB tenant_id mismatch vs JWT -> 401 Unauthorized.
    - Inactive DB user -> 403 Forbidden.
    - Stale JWT role (`RESTAURANT_ADMIN`) when DB demoted to `BRANCH_SUPERVISOR` -> enforces DB role!
    - Stale JWT role (`RESTAURANT_ADMIN`) when DB changed to `PLATFORM_SUPER_ADMIN` -> 403 Forbidden!
    - Valid `RESTAURANT_ADMIN` / `BRANCH_SUPERVISOR` -> verifies `switch_to_app_role`,
      sets transaction-local `ordura.is_platform_admin='false'` & `ordura.current_tenant_id`,
      loads DB `assigned_branch_ids`, returns immutable `TenantDashboardPrincipal`.
    - Confirms existing `get_current_user`, `get_current_active_user`, `require_roles` are intact.
    """
    assert app_engine_proxy.is_initialized is False
    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
    uid = uuid.uuid4()
    bid_1 = uuid.uuid4()

    # 1. Existing Phase 1 dependencies remain untouched and callable
    assert callable(get_current_user)
    assert callable(get_current_active_user)
    assert callable(require_roles("RESTAURANT_ADMIN"))

    # 2. Missing / malformed / refresh / expired JWT fails fast at `_extract_dashboard_token_claims`
    with pytest.raises(HTTPException) as exc_missing:
        _extract_dashboard_token_claims(auth_header=None)
    assert exc_missing.value.status_code == 401

    refresh_tok = create_refresh_token(uid, tid_a, "RESTAURANT_ADMIN", f"a@{SYNTHETIC_EMAIL_DOMAIN}")
    with pytest.raises(HTTPException) as exc_refresh:
        _extract_dashboard_token_claims(
            auth_header=HTTPAuthorizationCredentials(scheme="Bearer", credentials=refresh_tok)
        )
    assert exc_refresh.value.status_code == 401

    expired_tok = create_access_token(
        uid, tid_a, "RESTAURANT_ADMIN", f"a@{SYNTHETIC_EMAIL_DOMAIN}",
        expires_delta=timedelta(seconds=-10),
    )
    with pytest.raises(HTTPException) as exc_exp:
        _extract_dashboard_token_claims(
            auth_header=HTTPAuthorizationCredentials(scheme="Bearer", credentials=expired_tok)
        )
    assert exc_exp.value.status_code == 401

    # Structural inconsistency: PLATFORM_SUPER_ADMIN with non-null tenant_id -> 401
    bad_sa_tok = create_access_token(uid, tid_a, "PLATFORM_SUPER_ADMIN", f"sa@{SYNTHETIC_EMAIL_DOMAIN}")
    with pytest.raises(HTTPException) as exc_bad_sa:
        _extract_dashboard_token_claims(
            auth_header=HTTPAuthorizationCredentials(scheme="Bearer", credentials=bad_sa_tok)
        )
    assert exc_bad_sa.value.status_code == 401

    # Structural inconsistency: RESTAURANT_ADMIN with tenant_id=None -> 401
    bad_admin_tok = create_access_token(uid, None, "RESTAURANT_ADMIN", f"a@{SYNTHETIC_EMAIL_DOMAIN}")
    with pytest.raises(HTTPException) as exc_bad_admin:
        _extract_dashboard_token_claims(
            auth_header=HTTPAuthorizationCredentials(scheme="Bearer", credentials=bad_admin_tok)
        )
    assert exc_bad_admin.value.status_code == 401

    def _make_session_for_user(
        user_obj: Optional[_FakeUserRow],
        branch_ids: list[uuid.UUID] | None = None,
    ) -> _RecordingFakeAsyncSession:
        def _handler(sql: str, params: dict[str, Any], stmt: Any) -> _FakeResult:
            if "FROM users" in sql:
                return _FakeResult(scalar_value=user_obj, has_scalar=True)
            if "FROM user_branch_assignments" in sql:
                return _FakeResult(tuples=[(b,) for b in (branch_ids or [])])
            raise AssertionError(f"Unexpected SQL in deps test: {sql}")

        return _RecordingFakeAsyncSession(_handler)

    # 3. Valid PLATFORM_SUPER_ADMIN -> 403 Forbidden AND RLS context cleared immediately
    sa_tok = create_access_token(uid, None, "PLATFORM_SUPER_ADMIN", f"sa@{SYNTHETIC_EMAIL_DOMAIN}")
    sa_claims = _extract_dashboard_token_claims(
        HTTPAuthorizationCredentials(scheme="Bearer", credentials=sa_tok)
    )
    sa_sess = _make_session_for_user(
        _FakeUserRow(id=uid, tenant_id=None, email=f"sa@{SYNTHETIC_EMAIL_DOMAIN}", role="PLATFORM_SUPER_ADMIN")
    )
    with pytest.raises(HTTPException) as exc_sa:
        await require_tenant_dashboard_user(token_claims=sa_claims, db=sa_sess)  # type: ignore[arg-type]
    assert exc_sa.value.status_code == 403
    assert sa_sess.role_verified is True
    # Final platform admin setting MUST be reset to 'false'
    admin_settings = [val for name, val in sa_sess.config_calls if name == SETTING_PLATFORM_ADMIN]
    assert admin_settings[-1] == "false"

    # 4. Deleted PLATFORM_SUPER_ADMIN (None in DB) -> 401 Unauthorized
    sa_missing_sess = _make_session_for_user(None)
    with pytest.raises(HTTPException) as exc_sa_missing:
        await require_tenant_dashboard_user(token_claims=sa_claims, db=sa_missing_sess)  # type: ignore[arg-type]
    assert exc_sa_missing.value.status_code == 401
    assert [v for k, v in sa_missing_sess.config_calls if k == SETTING_PLATFORM_ADMIN][-1] == "false"

    # 5. Tenant user JWT where DB tenant_id disagrees with JWT tenant_id -> 401 Unauthorized (`S6-D5`)
    admin_tok = create_access_token(uid, tid_a, "RESTAURANT_ADMIN", f"admin@{SYNTHETIC_EMAIL_DOMAIN}")
    admin_claims = _extract_dashboard_token_claims(
        HTTPAuthorizationCredentials(scheme="Bearer", credentials=admin_tok)
    )
    drift_sess = _make_session_for_user(
        _FakeUserRow(id=uid, tenant_id=tid_b, email=f"admin@{SYNTHETIC_EMAIL_DOMAIN}", role="RESTAURANT_ADMIN")
    )
    with pytest.raises(HTTPException) as exc_drift:
        await require_tenant_dashboard_user(token_claims=admin_claims, db=drift_sess)  # type: ignore[arg-type]
    assert exc_drift.value.status_code == 401

    # 6. Inactive DB user -> 403 Forbidden
    inactive_sess = _make_session_for_user(
        _FakeUserRow(
            id=uid, tenant_id=tid_a, email=f"admin@{SYNTHETIC_EMAIL_DOMAIN}",
            role="RESTAURANT_ADMIN", is_active=False,
        )
    )
    with pytest.raises(HTTPException) as exc_inactive:
        await require_tenant_dashboard_user(token_claims=admin_claims, db=inactive_sess)  # type: ignore[arg-type]
    assert exc_inactive.value.status_code == 403

    # 7. Stale JWT says RESTAURANT_ADMIN, DB role changed to BRANCH_SUPERVISOR -> enforces DB role!
    demoted_sess = _make_session_for_user(
        _FakeUserRow(
            id=uid, tenant_id=tid_a, email=f"admin@{SYNTHETIC_EMAIL_DOMAIN}",
            role="BRANCH_SUPERVISOR", is_active=True,
        ),
        branch_ids=[bid_1],
    )
    principal = await require_tenant_dashboard_user(token_claims=admin_claims, db=demoted_sess)  # type: ignore[arg-type]
    assert isinstance(principal, TenantDashboardPrincipal)
    assert principal.role == "BRANCH_SUPERVISOR"
    assert principal.tenant_id == tid_a
    assert principal.assigned_branch_ids == frozenset({bid_1})
    assert demoted_sess.role_verified is True
    assert (SETTING_PLATFORM_ADMIN, "false") in demoted_sess.config_calls
    assert (SETTING_TENANT_ID, str(tid_a)) in demoted_sess.config_calls
    for sql_text, _ in demoted_sess.executed_sql:
        assert "SET ROLE" not in sql_text.upper()
        assert "SET LOCAL ROLE" not in sql_text.upper()

    # 8. Stale JWT says RESTAURANT_ADMIN, DB role is PLATFORM_SUPER_ADMIN -> 403 Forbidden
    elevated_sess = _make_session_for_user(
        _FakeUserRow(
            id=uid, tenant_id=tid_a, email=f"admin@{SYNTHETIC_EMAIL_DOMAIN}",
            role="PLATFORM_SUPER_ADMIN", is_active=True,
        )
    )
    with pytest.raises(HTTPException) as exc_elev:
        await require_tenant_dashboard_user(token_claims=admin_claims, db=elevated_sess)  # type: ignore[arg-type]
    assert exc_elev.value.status_code == 403
    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice6_order_query_service_branch_scope_filters_sorting_and_rls_offline():
    """
    Verifies `OrderQueryService` SQL generation, RLS enforcement, branch isolation (`S6-D1`,
    `S6-D2`), query filters (`S6-D3`), deterministic sorting + tie-breaker, and excluded column
    omission completely offline without PostgreSQL.
    """
    assert app_engine_proxy.is_initialized is False
    svc = OrderQueryService()
    tid = uuid.uuid4()
    b1 = uuid.uuid4()
    b2 = uuid.uuid4()
    b_foreign = uuid.uuid4()
    sid = uuid.uuid4()
    oid = uuid.uuid4()

    admin_p = TenantDashboardPrincipal(
        user_id=uuid.uuid4(), tenant_id=tid, role="RESTAURANT_ADMIN",
        email=f"alpha_admin@{SYNTHETIC_EMAIL_DOMAIN}",
    )
    sup_p = TenantDashboardPrincipal(
        user_id=uuid.uuid4(), tenant_id=tid, role="BRANCH_SUPERVISOR",
        email=f"alpha_sup@{SYNTHETIC_EMAIL_DOMAIN}", assigned_branch_ids=frozenset({b1}),
    )
    sup_empty = TenantDashboardPrincipal(
        user_id=uuid.uuid4(), tenant_id=tid, role="BRANCH_SUPERVISOR",
        email=f"alpha_empty@{SYNTHETIC_EMAIL_DOMAIN}", assigned_branch_ids=frozenset(),
    )

    # 1. list_accessible_branches: active + inactive returned, ordered (code ASC, id ASC)
    branch_rows = [
        {"id": b1, "code": "ALP-RYD-01", "name": "Main", "city": "Riyadh", "district": "Olaya", "is_active": True},
        {"id": b2, "code": "ALP-RYD-02", "name": "North", "city": "Riyadh", "district": None, "is_active": False},
    ]
    sess_b = _RecordingFakeAsyncSession(lambda sql, p, s: _FakeResult(rows=branch_rows))
    res_branches = await svc.list_accessible_branches(sess_b, admin_p)  # type: ignore[arg-type]
    assert len(res_branches) == 2
    assert res_branches[1].is_active is False
    assert (SETTING_PLATFORM_ADMIN, "false") in sess_b.config_calls
    assert (SETTING_TENANT_ID, str(tid)) in sess_b.config_calls
    b_sql = sess_b.executed_sql[-1][0]
    assert "ORDER BY branches.code ASC, branches.id ASC" in b_sql
    assert "is_active =" not in b_sql

    # Zero-branch supervisor returns [] cleanly without unnecessary branch query
    sess_b_empty = _RecordingFakeAsyncSession(lambda sql, p, s: _FakeResult(rows=[]))
    assert await svc.list_accessible_branches(sess_b_empty, sup_empty) == []  # type: ignore[arg-type]
    assert all("FROM branches" not in sql for sql, _ in sess_b_empty.executed_sql)

    # 2. list_orders: zero-branch supervisor returns empty PaginatedResponse
    sess_o_empty = _RecordingFakeAsyncSession(lambda sql, p, s: _FakeResult(scalar_value=0, has_scalar=True))
    empty_page = await svc.list_orders(sess_o_empty, sup_empty)  # type: ignore[arg-type]
    assert empty_page.items == () and empty_page.total == 0 and empty_page.total_pages == 0

    # 3. S6-D2: BRANCH_SUPERVISOR passing unassigned / foreign / non-existent branch_id -> BranchAccessDeniedError
    for bad_branch in (b2, b_foreign, uuid.uuid4()):
        sess_deny = _RecordingFakeAsyncSession(lambda sql, p, s: _FakeResult(rows=[]))
        with pytest.raises(BranchAccessDeniedError):
            await svc.list_orders(
                sess_deny,  # type: ignore[arg-type]
                sup_p,
                OrderListFilterParams(branch_id=bad_branch),
            )

    # 4. S6-D2: RESTAURANT_ADMIN passing foreign or non-existent branch_id -> identical BranchAccessDeniedError (403)
    sess_admin_deny = _RecordingFakeAsyncSession(
        lambda sql, p, s: _FakeResult(scalar_value=None, has_scalar=True)
    )
    with pytest.raises(BranchAccessDeniedError):
        await svc.list_orders(
            sess_admin_deny,  # type: ignore[arg-type]
            admin_p,
            OrderListFilterParams(branch_id=b_foreign),
        )

    # 5. Deterministic sort matrix (3 sort_by x 2 sort_order) + filters + excluded column check
    summary_row = {
        "id": oid,
        "external_order_id": "PA-ORD-1001",
        "source_id": sid,
        "source_code": "mock_partner_a",
        "source_name": "Synthetic Mock Partner A",
        "branch_id": b1,
        "branch_code": "ALP-RYD-01",
        "branch_name": "Main",
        "status": "PREPARING",
        "placed_at": datetime(2026, 12, 7, 11, 29, 45, tzinfo=timezone.utc),
        "status_event_time": datetime(2026, 12, 7, 11, 35, 0, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 12, 7, 11, 35, 2, tzinfo=timezone.utc),
        "currency": "SAR",
        "total_amount": Decimal("95.500"),
        "items_count": 2,
        "has_quality_warning": True,
        "status_conflict": False,
    }
    for sort_by in ORDER_SORT_FIELDS:
        for sort_order in ORDER_SORT_ORDERS:
            def _order_handler(sql: str, p: dict[str, Any], s: Any) -> _FakeResult:
                if "count(orders.id)" in sql.lower():
                    return _FakeResult(scalar_value=1, has_scalar=True)
                return _FakeResult(rows=[summary_row])

            sess_sort = _RecordingFakeAsyncSession(_order_handler)
            flt = OrderListFilterParams(
                statuses=("PREPARING", "READY"),
                source_code="mock_partner_a",
                search="100%_\\test",
                placed_from=datetime(2026, 12, 7, 0, 0, 0, tzinfo=timezone.utc),
                placed_to=datetime(2026, 12, 8, 0, 0, 0, tzinfo=timezone.utc),
                has_quality_warning=True,
                status_conflict=False,
                sort_by=sort_by,  # type: ignore[arg-type]
                sort_order=sort_order,  # type: ignore[arg-type]
            )
            page_res = await svc.list_orders(sess_sort, admin_p, flt)  # type: ignore[arg-type]
            assert page_res.total == 1 and len(page_res.items) == 1
            page_sql = sess_sort.executed_sql[-1][0]
            dir_upper = sort_order.upper()
            if sort_by == "total_amount":
                assert "ORDER BY orders.total_amount - coalesce(orders.delivery_fee," in page_sql
                assert f") {dir_upper}, orders.id {dir_upper}" in page_sql
            else:
                assert f"ORDER BY orders.{sort_by} {dir_upper}, orders.id {dir_upper}" in page_sql
            assert "ILIKE" in page_sql.upper()
            assert "ESCAPE" in page_sql.upper()
            assert "orders.placed_at >=" in page_sql
            assert "orders.placed_at <=" in page_sql
            for forbidden_col in ("source_extras", "content_hash", "raw_payload", "menu_item_id"):
                assert forbidden_col not in page_sql

    # 6. get_order_detail & get_order_status_history: 404 (RLS miss) vs 403 (unassigned branch)
    sess_404 = _RecordingFakeAsyncSession(lambda sql, p, s: _FakeResult(rows=[]))
    with pytest.raises(OrderNotFoundError):
        await svc.get_order_detail(sess_404, admin_p, oid)  # type: ignore[arg-type]
    with pytest.raises(OrderNotFoundError):
        await svc.get_order_status_history(sess_404, admin_p, oid)  # type: ignore[arg-type]

    sess_403_detail = _RecordingFakeAsyncSession(
        lambda sql, p, s: _FakeResult(rows=[{**summary_row, "branch_id": b2}])
    )
    with pytest.raises(BranchAccessDeniedError):
        await svc.get_order_detail(sess_403_detail, sup_p, oid)  # type: ignore[arg-type]

    sess_403_hist = _RecordingFakeAsyncSession(
        lambda sql, p, s: _FakeResult(rows=[{"id": oid, "branch_id": b2}])
    )
    with pytest.raises(BranchAccessDeniedError):
        await svc.get_order_status_history(sess_403_hist, sup_p, oid)  # type: ignore[arg-type]

    # 7. get_order_status_history deterministic ordering: (event_time ASC, received_at ASC, id ASC)
    def _hist_handler(sql: str, p: dict[str, Any], s: Any) -> _FakeResult:
        if "FROM orders" in sql:
            return _FakeResult(rows=[{"id": oid, "branch_id": b1}])
        return _FakeResult(
            rows=[
                {
                    "id": uuid.uuid4(),
                    "status": "NEW",
                    "previous_status": None,
                    "origin": "SOURCE",
                    "source_status_raw": "ORDER_CREATED",
                    "mapping_version": 1,
                    "event_time": datetime(2026, 12, 7, 11, 30, 0, tzinfo=timezone.utc),
                    "received_at": datetime(2026, 12, 7, 11, 30, 1, tzinfo=timezone.utc),
                    "clock_skew_ms": -1000,
                    "applied": True,
                    "transition_kind": "NORMAL",
                    "ignored_reason": None,
                }
            ]
        )

    sess_hist_ok = _RecordingFakeAsyncSession(_hist_handler)
    hist_res = await svc.get_order_status_history(sess_hist_ok, sup_p, oid)  # type: ignore[arg-type]
    assert len(hist_res) == 1
    hist_sql = sess_hist_ok.executed_sql[-1][0]
    assert (
        "ORDER BY order_status_history.event_time ASC, "
        "order_status_history.received_at ASC, order_status_history.id ASC"
    ) in hist_sql
    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice6_http_endpoints_rbac_validation_errors_and_serialization_offline():
    """
    Exercises the real FastAPI `app` via `httpx.AsyncClient(ASGITransport(app=app))` completely
    offline (ZERO PostgreSQL connections; `engine.is_initialized is False`):
    - 401 on missing Bearer token across all 4 Read APIs without touching `get_db`.
    - 403 for `PLATFORM_SUPER_ADMIN` on all 4 Read APIs (even with `?tenant_id=...`).
    - 422 on CSV `status`, invalid `status`, `source_code`+`source_id` together, naive `placed_from`,
      reversed `placed_from > placed_to`, unsupported `sort_by`/`sort_order`.
    - 200 JSON wire format checks (3-decimal string money, zero forbidden fields, list branches
      without pagination, detail items & history).
    - 403 / 404 exception translation from `OrderQueryService`.
    """
    assert app_engine_proxy.is_initialized is False
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    b1 = uuid.uuid4()
    oid = uuid.uuid4()
    missing_oid = uuid.uuid4()
    forbidden_oid = uuid.uuid4()
    forbidden_branch = uuid.uuid4()

    class _FakeReadService(OrderQueryService):
        def __init__(self) -> None:
            self.last_filters: Optional[OrderListFilterParams] = None

        async def list_accessible_branches(
            self, db: AsyncSession, principal: TenantDashboardPrincipal, *, verify_role: bool = False
        ) -> list[BranchSummaryDTO]:
            return [
                BranchSummaryDTO(
                    id=b1, code="ALP-RYD-01", name="Main", city="Riyadh", district="Olaya", is_active=True
                ),
                BranchSummaryDTO(
                    id=uuid.uuid4(), code="ALP-RYD-02", name="Closed", city="Riyadh", district=None, is_active=False
                ),
            ]

        async def list_orders(
            self,
            db: AsyncSession,
            principal: TenantDashboardPrincipal,
            filters: Optional[OrderListFilterParams] = None,
            *,
            verify_role: bool = False,
        ) -> PaginatedResponse[OrderSummaryDTO]:
            self.last_filters = filters
            if filters and filters.branch_id == forbidden_branch:
                raise BranchAccessDeniedError("Branch access denied")
            if filters and filters.source_code == "unknown_partner":
                return PaginatedResponse[OrderSummaryDTO](
                    items=(), total=0, page=filters.page, page_size=filters.page_size, total_pages=0
                )
            return PaginatedResponse[OrderSummaryDTO](
                items=(_sample_order_summary(order_id=oid, branch_id=b1),),
                total=1,
                page=filters.page if filters else 1,
                page_size=filters.page_size if filters else 20,
                total_pages=1,
            )

        async def get_order_detail(
            self, db: AsyncSession, principal: TenantDashboardPrincipal, order_id: uuid.UUID, *, verify_role: bool = False
        ) -> OrderDetailDTO:
            if order_id == missing_oid:
                raise OrderNotFoundError("Not found")
            if order_id == forbidden_oid:
                raise BranchAccessDeniedError("Forbidden branch")
            return _sample_order_detail(order_id=order_id, branch_id=b1)

        async def get_order_status_history(
            self, db: AsyncSession, principal: TenantDashboardPrincipal, order_id: uuid.UUID, *, verify_role: bool = False
        ) -> list[OrderStatusHistoryEntryDTO]:
            if order_id == missing_oid:
                raise OrderNotFoundError("Not found")
            if order_id == forbidden_oid:
                raise BranchAccessDeniedError("Forbidden branch")
            return [
                OrderStatusHistoryEntryDTO(
                    id=uuid.uuid4(),
                    status="NEW",
                    previous_status=None,
                    origin="SOURCE",
                    source_status_raw="ORDER_CREATED",
                    mapping_version=1,
                    event_time=datetime(2026, 12, 7, 11, 30, 0, tzinfo=timezone.utc),
                    received_at=datetime(2026, 12, 7, 11, 30, 1, tzinfo=timezone.utc),
                    clock_skew_ms=-500,
                    applied=True,
                    transition_kind="NORMAL",
                    ignored_reason=None,
                )
            ]

    fake_svc = _FakeReadService()
    admin_principal = TenantDashboardPrincipal(
        user_id=uid, tenant_id=tid, role="RESTAURANT_ADMIN",
        email=f"alpha_admin@{SYNTHETIC_EMAIL_DOMAIN}",
    )

    # 1. Unauthenticated requests -> 401 across ALL 4 endpoints WITHOUT touching get_db or engine
    try:
        app.dependency_overrides.clear()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for path in (
                "/api/v1/branches",
                "/api/v1/orders",
                f"/api/v1/orders/{oid}",
                f"/api/v1/orders/{oid}/history",
            ):
                resp = await client.get(path)
                assert resp.status_code == 401, f"Expected 401 on {path}, got {resp.status_code}"
        assert app_engine_proxy.is_initialized is False

        # 2. PLATFORM_SUPER_ADMIN JWT -> 403 across ALL 4 endpoints (even with ?tenant_id=...)
        sa_tok = create_access_token(uid, None, "PLATFORM_SUPER_ADMIN", f"sa@{SYNTHETIC_EMAIL_DOMAIN}")
        sa_fake_db = _RecordingFakeAsyncSession(
            lambda sql, p, s: _FakeResult(
                scalar_value=_FakeUserRow(
                    id=uid, tenant_id=None, email=f"sa@{SYNTHETIC_EMAIL_DOMAIN}", role="PLATFORM_SUPER_ADMIN"
                ),
                has_scalar=True,
            )
        )

        async def _fake_sa_get_db():
            yield sa_fake_db

        app.dependency_overrides[get_db] = _fake_sa_get_db
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = {"Authorization": f"Bearer {sa_tok}"}
            for path in (
                f"/api/v1/branches?tenant_id={tid}",
                f"/api/v1/orders?tenant_id={tid}",
                f"/api/v1/orders/{oid}?tenant_id={tid}",
                f"/api/v1/orders/{oid}/history?tenant_id={tid}",
            ):
                resp = await client.get(path, headers=headers)
                assert resp.status_code == 403, f"Expected 403 for PLATFORM_SUPER_ADMIN on {path}"

        # 3. Authenticated tenant user HTTP contract checks
        dummy_db = _RecordingFakeAsyncSession(lambda sql, p, s: _FakeResult(rows=[]))

        async def _fake_tenant_get_db():
            yield dummy_db

        app.dependency_overrides[get_db] = _fake_tenant_get_db
        app.dependency_overrides[require_tenant_dashboard_user] = lambda: admin_principal
        app.dependency_overrides[require_orders_reader] = lambda: admin_principal
        app.dependency_overrides[get_branches_query_service] = lambda: fake_svc
        app.dependency_overrides[get_orders_query_service] = lambda: fake_svc

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # GET /api/v1/branches -> JSON array (not paginated), includes inactive branch
            r_br = await client.get("/api/v1/branches")
            assert r_br.status_code == 200
            br_body = r_br.json()
            assert isinstance(br_body, list) and len(br_body) == 2
            assert br_body[1]["is_active"] is False

            # GET /api/v1/orders -> repeated status works, 3dp string total_amount, zero forbidden fields
            r_ord = await client.get(
                "/api/v1/orders?status=PREPARING&status=READY&sort_by=total_amount&sort_order=asc"
            )
            assert r_ord.status_code == 200
            ord_body = r_ord.json()
            assert ord_body["total"] == 1 and ord_body["total_pages"] == 1
            assert ord_body["items"][0]["total_amount"] == "95.500"
            assert FORBIDDEN_API_FIELDS.isdisjoint(set(ord_body["items"][0].keys()))
            assert fake_svc.last_filters is not None
            assert fake_svc.last_filters.statuses == ("PREPARING", "READY")
            assert fake_svc.last_filters.sort_by == "total_amount"
            assert fake_svc.last_filters.sort_order == "asc"

            # Unknown valid source_code -> 200 empty PaginatedResponse
            r_unk = await client.get("/api/v1/orders?source_code=unknown_partner")
            assert r_unk.status_code == 200
            assert r_unk.json()["total"] == 0 and r_unk.json()["items"] == []

            # 422 validation rejections (`S6-D3`)
            for bad_qs in (
                "status=PREPARING,READY",  # CSV forbidden
                "status=NOT_A_STATUS",
                f"source_code=mock_partner_a&source_id={uuid.uuid4()}",  # mutually exclusive
                "placed_from=2026-12-07T10:00:00",  # naive datetime forbidden
                "placed_to=2026-12-07T10:00:00",  # naive datetime forbidden
                "placed_from=2026-12-08T00:00:00Z&placed_to=2026-12-07T00:00:00Z",  # reversed
                "sort_by=status",
                "sort_order=random",
                "page=0",
                "page_size=101",
            ):
                r_bad = await client.get(f"/api/v1/orders?{bad_qs}")
                assert r_bad.status_code == 422, f"Expected 422 for ?{bad_qs}, got {r_bad.status_code}"

            # 403 on unauthorized/foreign/non-existent branch_id filter
            r_b403 = await client.get(f"/api/v1/orders?branch_id={forbidden_branch}")
            assert r_b403.status_code == 403

            # GET /api/v1/orders/{id} -> 200, 403, 404
            r_det = await client.get(f"/api/v1/orders/{oid}")
            assert r_det.status_code == 200
            det_json = r_det.json()
            assert det_json["total_amount"] == "95.500"
            assert det_json["items"][0]["unit_price"] == "40.000"
            assert det_json["items"][0]["item_description"] == "Chargrilled patty with aged cheddar"
            assert FORBIDDEN_API_FIELDS.isdisjoint(set(det_json.keys()))
            assert FORBIDDEN_API_FIELDS.isdisjoint(set(det_json["items"][0].keys()))

            assert (await client.get(f"/api/v1/orders/{forbidden_oid}")).status_code == 403
            assert (await client.get(f"/api/v1/orders/{missing_oid}")).status_code == 404

            # GET /api/v1/orders/{id}/history -> 200, 403, 404
            r_hist = await client.get(f"/api/v1/orders/{oid}/history")
            assert r_hist.status_code == 200
            hist_json = r_hist.json()
            assert isinstance(hist_json, list) and len(hist_json) == 1
            assert set(hist_json[0].keys()) == set(OrderStatusHistoryEntryDTO.model_fields.keys())
            assert (await client.get(f"/api/v1/orders/{forbidden_oid}/history")).status_code == 403
            assert (await client.get(f"/api/v1/orders/{missing_oid}/history")).status_code == 404
    finally:
        app.dependency_overrides.clear()

    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
def test_slice6_openapi_contract_and_docs_parity_offline():
    """
    Verifies live OpenAPI 3.1 schema generated by FastAPI `app.openapi()` matches Slice 6
    requirements and `docs/api/phase2_backend_api_contract.md` verbatim.
    """
    assert app_engine_proxy.is_initialized is False
    schema = app.openapi()
    paths = schema["paths"]

    # 1. Exact route inventory: 4 Slice 6 GET routes exist, zero mutations, zero forbidden sub-routes
    expected_read_paths = {
        "/api/v1/branches",
        "/api/v1/orders",
        "/api/v1/orders/{order_id}",
        "/api/v1/orders/{order_id}/history",
    }
    for p in expected_read_paths:
        assert p in paths, f"Missing OpenAPI route: {p}"
        assert set(paths[p].keys()) == {"get"}, f"Read endpoint {p} must expose GET only"

    # Zero forbidden sub-routes under /api/v1/ingest
    ingest_paths = {p for p in paths if p.startswith("/api/v1/ingest")}
    assert ingest_paths == {
        "/api/v1/ingest/{source_code}",
        "/api/v1/ingest/events/{raw_event_id}",
    }

    # 2. GET /api/v1/branches has ZERO query parameters (no `is_active`, no `tenant_id`)
    branches_params = paths["/api/v1/branches"]["get"].get("parameters", [])
    assert branches_params == []

    # 3. GET /api/v1/orders query parameters match S6-D2/S6-D3 exactly (no `tenant_id`)
    orders_params = {
        p["name"]: p for p in paths["/api/v1/orders"]["get"].get("parameters", [])
    }
    expected_order_query_names = {
        "page", "page_size", "status", "branch_id", "source_code", "source_id",
        "search", "placed_from", "placed_to", "has_quality_warning",
        "status_conflict", "sort_by", "sort_order", "include_training",
    }
    assert set(orders_params.keys()) == expected_order_query_names
    assert "tenant_id" not in orders_params
    assert set(orders_params["sort_by"]["schema"]["enum"]) == set(ORDER_SORT_FIELDS)
    assert orders_params["include_training"]["schema"]["default"] is False
    assert set(orders_params["sort_order"]["schema"]["enum"]) == set(ORDER_SORT_ORDERS)

    # 4. Component schemas match exact DTO fields and exclude all forbidden fields
    components = schema["components"]["schemas"]
    for dto_name, dto_cls in (
        ("BranchSummaryDTO", BranchSummaryDTO),
        ("OrderSummaryDTO", OrderSummaryDTO),
        ("OrderDetailDTO", OrderDetailDTO),
        ("OrderItemDTO", OrderItemDTO),
        ("OrderStatusHistoryEntryDTO", OrderStatusHistoryEntryDTO),
        ("ReceiptResponse", ReceiptResponse),
    ):
        assert dto_name in components, f"Missing OpenAPI component schema: {dto_name}"
        props = set(components[dto_name]["properties"].keys())
        assert props == set(dto_cls.model_fields.keys())
        assert props.isdisjoint(FORBIDDEN_API_FIELDS)

    # Monetary OpenAPI serialization schema emits string type (and string|null for optional money)
    assert components["OrderSummaryDTO"]["properties"]["total_amount"]["type"] == "string"
    assert components["OrderItemDTO"]["properties"]["unit_price"]["type"] == "string"
    assert components["OrderItemDTO"]["properties"]["line_total"]["type"] == "string"
    subtotal_anyof = components["OrderDetailDTO"]["properties"]["subtotal_amount"]["anyOf"]
    assert {entry.get("type") for entry in subtotal_anyof} == {"string", "null"}

    # 5. Documentation contract parity (`docs/api/phase2_backend_api_contract.md`)
    assert API_CONTRACT_DOC_PATH.is_file(), "Missing docs/api/phase2_backend_api_contract.md"
    doc_text = API_CONTRACT_DOC_PATH.read_text(encoding="utf-8")
    for required_marker in (
        "POST /api/v1/ingest/{source_code}",
        "GET /api/v1/ingest/events/{raw_event_id}",
        "GET /api/v1/branches",
        "GET /api/v1/orders",
        "GET /api/v1/orders/{order_id}",
        "GET /api/v1/orders/{order_id}/history",
        "PLATFORM_SUPER_ADMIN",
        "403 Forbidden",
        "placed_at",
        "updated_at",
        "total_amount",
        "BranchSummaryDTO",
        "OrderSummaryDTO",
        "OrderDetailDTO",
        "OrderItemDTO",
        "OrderStatusHistoryEntryDTO",
        "ReceiptResponse",
        "SOURCE_CONFIG_NOT_READY",
        "ORDURA-DEV-AUTH-v1",
        "source_extras",
        "raw_payload",
    ):
        assert required_marker in doc_text, f"API contract doc missing marker: {required_marker!r}"
    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
def test_slice6_ast_boundaries_no_set_role_and_f14_zero_pg_offline():
    """
    Static AST & architecture boundary verification for all 6 Slice 6 production files:
    - ZERO `SET ROLE` / `SET LOCAL ROLE` statements anywhere.
    - ZERO bare `assert` statements in production code (`python -O` / `F-16` parity).
    - Strict module layering boundaries (`schemas` pure; `order_query_service` HTTP-free &
      decoupled from adapters/workers/intake/order_management; `api/v1/*` decoupled from
      adapters/workers/BackgroundTasks).
    - Exact `conftest.py` `F-14` registrations for Slice 6 Offline & Live (including isolated 14(d)).
    """
    assert app_engine_proxy.is_initialized is False
    forbidden_sql_re = re.compile(r"\bSET\s+(?:LOCAL\s+|SESSION\s+)?ROLE\b", re.IGNORECASE)

    def _collect_imports(tree: ast.AST) -> set[str]:
        mods: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    mods.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module)
        return mods

    for path in SLICE6_PRODUCTION_FILES:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))
        imports = _collect_imports(tree)

        # Zero bare `assert` in production Slice 6 modules (`F-16`)
        assert_nodes = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
        assert assert_nodes == [], f"Forbidden bare assert in {path}"

        # Zero executable SET ROLE / SET LOCAL ROLE string literals
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                # Skip docstrings
                if forbidden_sql_re.search(node.value):
                    is_docstring = any(
                        isinstance(parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                        and parent.body
                        and isinstance(parent.body[0], ast.Expr)
                        and parent.body[0].value is node
                        for parent in ast.walk(tree)
                    )
                    assert is_docstring, f"Forbidden SET ROLE SQL literal in {path}: {node.value!r}"

        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel == "backend/app/schemas/order.py":
            for forbidden_prefix in ("sqlalchemy", "fastapi", "starlette", "asyncpg", "backend.app.adapters", "backend.app.workers"):
                assert not any(m == forbidden_prefix or m.startswith(f"{forbidden_prefix}.") for m in imports), (
                    f"{rel} must not import {forbidden_prefix}"
                )
        elif rel == "backend/app/services/order_query_service.py":
            for forbidden_prefix in (
                "fastapi", "starlette", "backend.app.api", "backend.app.adapters",
                "backend.app.workers", "backend.app.services.intake_service",
                "backend.app.services.order_management_service",
            ):
                assert not any(m == forbidden_prefix or m.startswith(f"{forbidden_prefix}.") for m in imports), (
                    f"{rel} must not import {forbidden_prefix}"
                )
        elif rel in {"backend/app/api/v1/orders.py", "backend/app/api/v1/branches.py"}:
            assert "BackgroundTasks" not in src
            for forbidden_prefix in (
                "backend.app.adapters", "backend.app.workers",
                "backend.app.services.intake_service", "backend.app.services.order_management_service",
            ):
                assert not any(m == forbidden_prefix or m.startswith(f"{forbidden_prefix}.") for m in imports), (
                    f"{rel} must not import {forbidden_prefix}"
                )

    # Verify exact F-14 registration in tests/conftest.py
    slice6_rel = "tests/test_phase2_slice6_orders_api_and_e2e_gate.py"
    assert slice6_rel in EXPLICIT_OFFLINE_TESTS_BY_PATH
    assert EXPLICIT_OFFLINE_TESTS_BY_PATH[slice6_rel] == frozenset(
        {
            "test_slice6_dto_schemas_exact_fields_3dp_money_and_exclusions_offline",
            "test_slice6_require_tenant_dashboard_user_s6_d5_auth_rls_and_consistency_offline",
            "test_slice6_order_query_service_branch_scope_filters_sorting_and_rls_offline",
            "test_slice6_http_endpoints_rbac_validation_errors_and_serialization_offline",
            "test_slice6_openapi_contract_and_docs_parity_offline",
            "test_slice6_ast_boundaries_no_set_role_and_f14_zero_pg_offline",
        }
    )
    # Isolated Scenario 14(d) MUST require `alembic` explicitly (`S6-D6`)
    assert (
        slice6_rel,
        "test_live_slice6_exit_gate_scenario_14d_fail_closed_downgrade_004_under_migrator",
    ) in PER_TEST_REQUIRED_DSNS
    assert "alembic" in PER_TEST_REQUIRED_DSNS[
        (
            slice6_rel,
            "test_live_slice6_exit_gate_scenario_14d_fail_closed_downgrade_004_under_migrator",
        )
    ]
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# PART B — LIVE PHASE 2 END-TO-END 16-SCENARIO EXIT GATE (`Stage 6-B` ONLY)
# =============================================================================


def _to_asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


@asynccontextmanager
async def _live_worker_runtime_factories():
    """Creates validated, role-isolated worker engines & session factories for Live Exit Gate."""
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", REQUIRED_WORKER_QUEUE_ROLE)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", REQUIRED_WORKER_PARSE_ROLE)
    a_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", REQUIRED_WORKER_APPLY_ROLE)
    q_eng, q_sf = create_worker_session_factory(q_url, expected_role=REQUIRED_WORKER_QUEUE_ROLE, testing=True)
    hb_eng = create_heartbeat_autocommit_engine(
        q_url, expected_role=REQUIRED_WORKER_QUEUE_ROLE, testing=True
    )
    p_eng, p_sf = create_worker_session_factory(p_url, expected_role=REQUIRED_WORKER_PARSE_ROLE, testing=True)
    a_eng, a_sf = create_worker_session_factory(a_url, expected_role=REQUIRED_WORKER_APPLY_ROLE, testing=True)
    try:
        yield q_sf, hb_eng, p_sf, a_sf
    finally:
        await a_eng.dispose()
        await p_eng.dispose()
        await hb_eng.dispose()
        await q_eng.dispose()


async def _live_drain_all_queued_jobs(
    queue_sf: Any,
    hb_engine: Any,
    parse_sf: Any,
    apply_sf: Any,
    *,
    max_steps: int = 200,
    allowed_job_types: tuple[str, ...] = ("PARSE_RAW", "APPLY_EVENT"),
) -> int:
    """Drains all QUEUED jobs via real `claim_next_job` + `JobDispatcher` (parse + apply)."""
    dispatcher = JobDispatcher(
        queue_session_factory=queue_sf,
        heartbeat_autocommit_engine=hb_engine,
        parse_raw_session_factory=parse_sf,
        t2_session_factory=apply_sf,
    )
    processed = 0
    for _ in range(max_steps):
        claimed = await claim_next_job(
            queue_sf,
            worker_id="exit-gate-worker",
            allowed_job_types=allowed_job_types,
        )
        if claimed is None:
            break
        await dispatcher.dispatch_claimed_job(claimed)
        processed += 1
    return processed


class _SyntheticCanonicalPassthroughAdapter(BasePartnerAdapter):
    """Test-only adapter decoding a pre-validated CanonicalEvent JSON payload during PARSE_RAW."""

    def __init__(self, adapter_name: str, adapter_version: str = "1.0.0") -> None:
        self._adapter_name = adapter_name
        self._adapter_version = adapter_version

    @property
    def adapter_name(self) -> str:
        return self._adapter_name

    @property
    def adapter_version(self) -> str:
        return self._adapter_version

    def parse(self, raw_bytes: bytes, context: AdapterParseContext) -> list[CanonicalEvent]:
        return [CanonicalEvent.model_validate(json.loads(raw_bytes.decode("utf-8")))]


async def _live_enqueue_synthetic_apply_event_via_real_roles(
    app_conn: asyncpg.Connection,
    queue_sf: Any,
    parse_sf: Any,
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    integration_id: uuid.UUID,
    adapter_name: str,
    canonical_event_dict: dict[str, Any],
    signature_seed: str,
) -> uuid.UUID:
    """
    Role-correct synthetic `APPLY_EVENT` staging helper (`Fix 4`):
    1. Validates `CanonicalEvent` against the real Pydantic schema.
    2. Inserts `raw_events(derived_state='RECEIVED')` and `processing_jobs(PARSE_RAW, QUEUED)`
       strictly under `ordura_app` single-tenant RLS (`raw_events_app_insert_rls`, `jobs_app_insert_t1_rls`).
    3. Claims the `PARSE_RAW` job strictly via `ordura_worker_queue` (`claim_next_job`).
    4. Completes `PARSE_RAW -> SUCCEEDED` and creates `APPLY_EVENT(QUEUED)` strictly via
       `ordura_worker_parse` (`execute_parse_raw`).
    Zero `ordura_migrator`, zero `SUPERUSER`/`BYPASSRLS`, zero `SET ROLE`, zero RLS bypass.
    """
    validated_ce = CanonicalEvent.model_validate(canonical_event_dict)
    raw_bytes = json.dumps(
        validated_ce.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    payload_sha = hashlib.sha256(raw_bytes).hexdigest()
    sig_fp = hashlib.sha256(signature_seed.encode("utf-8")).hexdigest()

    async with app_conn.transaction():
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
        )
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
            str(tenant_id),
        )
        raw_id = await app_conn.fetchval(
            "INSERT INTO public.raw_events (tenant_id, source_id, integration_id, raw_payload, "
            "payload_sha256, payload_size_bytes, filtered_headers, signature_fingerprint, derived_state) "
            "VALUES ($1, $2, $3, $4, $5, $6, '{}'::jsonb, $7, 'RECEIVED') RETURNING id",
            tenant_id,
            source_id,
            integration_id,
            raw_bytes,
            payload_sha,
            len(raw_bytes),
            sig_fp,
        )
        await app_conn.execute(
            "INSERT INTO public.processing_jobs (tenant_id, source_id, integration_id, raw_event_id, "
            "job_type, state) VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED')",
            tenant_id,
            source_id,
            integration_id,
            raw_id,
        )

    claimed_parse = await claim_next_job(
        queue_sf,
        worker_id="exit-gate-synth-parse",
        allowed_job_types=("PARSE_RAW",),
    )
    assert claimed_parse is not None and claimed_parse.raw_event_id == raw_id, (
        f"Expected to claim synthetic PARSE_RAW for raw_event_id={raw_id}, got {claimed_parse}"
    )

    synth_registry = AdapterRegistry([_SyntheticCanonicalPassthroughAdapter(adapter_name)])
    parse_res = await execute_parse_raw(
        claimed_parse,
        parse_raw_session_factory=parse_sf,
        adapter_registry=synth_registry,
    )
    assert parse_res.final_job_state == "SUCCEEDED", f"Synthetic PARSE_RAW failed: {parse_res}"
    assert len(parse_res.created_apply_job_ids) == 1
    return parse_res.created_apply_job_ids[0]


async def _live_assert_invariants_zero(
    app_conn: asyncpg.Connection,
    queue_sf: Any,
    tenant_ids: tuple[uuid.UUID, ...],
) -> None:
    """
    Verifies ALL Phase 2 pipeline & Order Core invariants (`I1..I7` and full row-level
    bidirectional `I10`) equal ZERO:
    - `I1, I2, I3, I5`: via `check_slice4_invariants(queue_sf)` (`ordura_worker_queue`).
    - `I4, I6, I7, I10`: per-tenant under verified direct `ordura_app`
      (`session_user == current_user == 'ordura_app'`, `rolsuper = false`, `rolbypassrls = false`,
      transaction-local `ordura.is_platform_admin = 'false'` and `ordura.current_tenant_id = tid`):
      * `I10 (a)` Gapless `revision_no` (`1..N`) per `order_id`.
      * `I10 (b)` Forward row-level 1-to-1: every `SUCCEEDED/UPDATED APPLY_EVENT` job has
        EXACTLY ONE matching `order_content_revisions` row (same `tenant_id`, `order_id`, `job_id`).
      * `I10 (c)` Reverse row-level 1-to-1: every `order_content_revisions` row links to a valid
        same-tenant, same-order `SUCCEEDED/UPDATED APPLY_EVENT` job with no duplicate `job_id`.
      * `I10 (d)` Aggregate parity cross-check: total `SUCCEEDED/UPDATED APPLY_EVENT` jobs ==
        total `order_content_revisions` rows.
    """
    s4_inv = await check_slice4_invariants(queue_sf)
    assert s4_inv.all_zero, f"Slice 4 invariants violated: {s4_inv}"

    for tid in tenant_ids:
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(tid),
            )

            # Fail-closed live audit role & transaction-local RLS context verification
            ident = await app_conn.fetchrow(
                """
                SELECT
                    session_user::text AS session_role,
                    current_user::text AS current_role,
                    sr.rolsuper AS session_super,
                    sr.rolbypassrls AS session_bypassrls,
                    cr.rolsuper AS current_super,
                    cr.rolbypassrls AS current_bypassrls,
                    pg_catalog.current_setting('ordura.is_platform_admin', true) AS is_platform_admin_cfg,
                    pg_catalog.current_setting('ordura.current_tenant_id', true) AS current_tenant_cfg
                FROM pg_catalog.pg_roles sr
                JOIN pg_catalog.pg_roles cr ON cr.rolname = current_user
                WHERE sr.rolname = session_user
                """
            )
            if (
                ident is None
                or ident["session_role"] != "ordura_app"
                or ident["current_role"] != "ordura_app"
                or ident["session_super"]
                or ident["session_bypassrls"]
                or ident["current_super"]
                or ident["current_bypassrls"]
                or ident["is_platform_admin_cfg"] != "false"
                or ident["current_tenant_cfg"] != str(tid)
            ):
                raise RuntimeError(
                    "FAIL-CLOSED INVARIANT AUDIT GUARD: Expected direct 'ordura_app' "
                    f"(non-super, nobypassrls, is_platform_admin='false', tenant_id={tid}), "
                    f"got {dict(ident) if ident is not None else None}."
                )

            # Confirm RLS confines visibility strictly to `tid`
            cross_tenant_leaks = await app_conn.fetchval(
                "SELECT COUNT(*)::int FROM public.order_content_revisions WHERE tenant_id <> $1",
                tid,
            )
            assert cross_tenant_leaks == 0, f"RLS leak detected during audit for tenant {tid}"

            # I4: Every order has at least one order_status_history row
            i4 = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.orders o
                WHERE NOT EXISTS (
                    SELECT 1 FROM public.order_status_history h
                    WHERE h.tenant_id = o.tenant_id AND h.order_id = o.id
                )
                """
            )
            assert i4 == 0, f"I4 violation for tenant {tid}: {i4}"

            # I6: Every SUCCEEDED APPLY_EVENT with CREATED/UPDATED/STATUS_* links to an existing order_id
            i6 = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.processing_jobs j
                WHERE j.job_type = 'APPLY_EVENT'
                  AND j.state = 'SUCCEEDED'
                  AND j.last_outcome IN ('CREATED', 'UPDATED', 'STATUS_APPLIED', 'STATUS_RECORDED_ONLY')
                  AND (j.order_id IS NULL OR NOT EXISTS (
                      SELECT 1 FROM public.orders o WHERE o.tenant_id = j.tenant_id AND o.id = j.order_id
                  ))
                """
            )
            assert i6 == 0, f"I6 violation for tenant {tid}: {i6}"

            # I7: Every order has >= 1 order_items row
            i7 = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.orders o
                WHERE NOT EXISTS (
                    SELECT 1 FROM public.order_items oi
                    WHERE oi.tenant_id = o.tenant_id AND oi.order_id = o.id
                )
                """
            )
            assert i7 == 0, f"I7 violation for tenant {tid}: {i7}"

            # I10 (a): Every revision_no sequence per order is gapless 1..N
            i10_gaps = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM (
                    SELECT
                        order_id,
                        COUNT(*)::int AS cnt,
                        COUNT(DISTINCT revision_no)::int AS distinct_cnt,
                        MIN(revision_no)::int AS min_r,
                        MAX(revision_no)::int AS max_r
                    FROM public.order_content_revisions
                    WHERE tenant_id = $1
                    GROUP BY order_id
                ) r
                WHERE r.min_r <> 1 OR r.max_r <> r.cnt OR r.distinct_cnt <> r.cnt
                """,
                tid,
            )
            assert i10_gaps == 0, f"I10 gapless sequence violation for tenant {tid}: {i10_gaps}"

            # I10 (b) Forward row-level 1-to-1: every SUCCEEDED/UPDATED APPLY_EVENT has EXACTLY 1 Revision
            i10_forward_violations = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int
                FROM public.processing_jobs j
                WHERE j.tenant_id = $1
                  AND j.job_type = 'APPLY_EVENT'
                  AND j.state = 'SUCCEEDED'
                  AND j.last_outcome = 'UPDATED'
                  AND (
                      j.order_id IS NULL
                      OR (
                          SELECT COUNT(*)::int
                          FROM public.order_content_revisions r
                          WHERE r.tenant_id = j.tenant_id
                            AND r.order_id = j.order_id
                            AND r.job_id = j.id
                      ) <> 1
                  )
                """,
                tid,
            )
            assert i10_forward_violations == 0, (
                f"I10 forward (job -> revision 1:1) violation for tenant {tid}: "
                f"{i10_forward_violations}"
            )

            # I10 (c) Reverse row-level 1-to-1: every Revision links to a valid same-tenant,
            # same-order SUCCEEDED/UPDATED APPLY_EVENT job and no two revisions share a job_id
            i10_reverse_violations = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int
                FROM public.order_content_revisions r
                WHERE r.tenant_id = $1
                  AND (
                      r.job_id IS NULL
                      OR NOT EXISTS (
                          SELECT 1
                          FROM public.processing_jobs j
                          WHERE j.tenant_id = r.tenant_id
                            AND j.id = r.job_id
                            AND j.order_id = r.order_id
                            AND j.job_type = 'APPLY_EVENT'
                            AND j.state = 'SUCCEEDED'
                            AND j.last_outcome = 'UPDATED'
                      )
                      OR (
                          SELECT COUNT(*)::int
                          FROM public.order_content_revisions r2
                          WHERE r2.tenant_id = r.tenant_id
                            AND r2.job_id = r.job_id
                      ) <> 1
                  )
                """,
                tid,
            )
            assert i10_reverse_violations == 0, (
                f"I10 reverse (revision -> valid same-tenant UPDATED job 1:1) violation "
                f"for tenant {tid}: {i10_reverse_violations}"
            )

            # I10 (d) Additional aggregate parity cross-check: total UPDATED jobs == total revisions
            updated_jobs_cnt = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.processing_jobs
                WHERE tenant_id = $1
                  AND job_type = 'APPLY_EVENT'
                  AND state = 'SUCCEEDED'
                  AND last_outcome = 'UPDATED'
                """,
                tid,
            )
            revisions_cnt = await app_conn.fetchval(
                "SELECT COUNT(*)::int FROM public.order_content_revisions WHERE tenant_id = $1",
                tid,
            )
            assert updated_jobs_cnt == revisions_cnt, (
                f"I10 aggregate count parity mismatch for tenant {tid}: "
                f"updated_jobs={updated_jobs_cnt} != revisions={revisions_cnt}"
            )


async def _live_seed_and_build_intake(
    app_url: str,
) -> tuple[Any, IntakeService, str, dict[str, str]]:
    """Seeds §10 synthetic MVP fixtures idempotently and builds an isolated test IntakeService."""
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from backend.app.core.database import create_app_async_engine

    synth_pw = "Ordura-Synth-P2-ExitGate-2026!"
    secrets_map = {
        "alpha_a": "synth-secret-alpha-a-exitgate-01",
        "alpha_b": "synth-secret-alpha-b-exitgate-02",
        "beta_a": "synth-secret-beta-a-exitgate-03",
    }
    eng = create_app_async_engine(app_url, testing=True)
    try:
        sf = async_sessionmaker(eng, expire_on_commit=False)
        async with sf() as session:
            fixtures = await seed_phase2_mvp_fixtures_on_session(
                session, synthetic_user_password=synth_pw
            )
    finally:
        await eng.dispose()

    creds_json = build_synthetic_dev_credentials_json(
        fixtures,
        alpha_a_secret=secrets_map["alpha_a"],
        alpha_b_secret=secrets_map["alpha_b"],
        beta_a_secret=secrets_map["beta_a"],
    )
    intake_settings = Settings(
        ENVIRONMENT="testing",
        ALLOW_DEV_MOCK_PARTNER_AUTH=True,
        DEV_MOCK_PARTNER_CREDENTIALS_JSON=creds_json,
        APP_DATABASE_URL=app_url,
    )
    intake_svc = IntakeService(
        settings_provider=lambda: intake_settings,
        rate_limiter=ProcessLocalRateLimiter(),
    )
    return fixtures, intake_svc, synth_pw, secrets_map


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice6_exit_gate_scenarios_01_to_06_intake_parse_t2_and_tz_guard():
    """
    Phase 2 Exit Gate Scenarios 1–6 (Live PostgreSQL 18.4 `127.0.0.1:15432 / ordura_test`):
    - Scenario 1: Unconfigured SourceConfig -> 503 SOURCE_CONFIG_NOT_READY (0 rows); unified
      POST /api/v1/ingest/{source_code} for Mock Partner A (nested + UTC) & Mock Partner B
      (flat + local naive timestamp + item_description + missing line_total) -> 202 + SHA-256.
    - Scenario 2: Production Fail-Closed (`ENVIRONMENT='production'` / invalid env / disabled flag).
    - Scenario 3: Scoped Receipt lookup (`GET /api/v1/ingest/events/{raw_event_id}`) — 200 own,
      401 unauth, 404 cross-tenant, 404 cross-integration, zero raw_payload.
    - Scenario 4: Pure `PARSE_RAW` under `ordura_worker_parse` (no `source_configs` access).
    - Scenario 5: T2 sequence (`Contract Validator` -> `Branch Resolver` -> `Status Mapper` ->
      `Order Management content_hash v1`), Partner A without `source_status_raw` -> `NEW`,
      Partner A naive timestamp -> `REJECTED_INVALID`, Partner B `Asia/Riyadh` -> UTC.
    - Scenario 6: `trg_source_configs_timezone_immutable_guard` (`BEFORE INSERT OR UPDATE`,
      `IS DISTINCT FROM 'true'` fail-closed, allowed pre-raw-event, rejected post-raw-event).
    """
    app_url = require_test_app_database_url()
    fixtures, intake_svc, _pw, secrets_map = await _live_seed_and_build_intake(app_url)
    tag = uuid.uuid4().hex[:8]
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))

    try:
        async with _live_worker_runtime_factories() as (queue_sf, hb_engine, parse_sf, apply_sf):
            # --- Scenario 2: Production Fail-Closed Guard (`UD-P2-02 Option A`) ---
            with pytest.raises((ConfigurationError, ValidationError, RuntimeError)):
                validate_production_fail_closed(
                    Settings(
                        ENVIRONMENT="production",
                        ALLOW_DEV_MOCK_PARTNER_AUTH=True,
                        DEV_MOCK_PARTNER_CREDENTIALS_JSON="{}",
                    )
                )
            with pytest.raises((ConfigurationError, ValidationError, RuntimeError)):
                Settings(
                    ENVIRONMENT="staging",
                    ALLOW_DEV_MOCK_PARTNER_AUTH=True,
                    DEV_MOCK_PARTNER_CREDENTIALS_JSON="{}",
                )

            # --- Scenario 1(a): SourceConfig Readiness Gate (`503 SOURCE_CONFIG_NOT_READY`, 0 rows) ---
            unconf_code = f"unconf_{tag}"
            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
                )
                unconf_pid = await app_conn.fetchval(
                    "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
                    "VALUES ($1, $2, 'mock_partner_a', true) RETURNING id",
                    f"Unconfigured Partner {tag}",
                    unconf_code,
                )
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
                )
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(fixtures.tenant_alpha_id),
                )
                unconf_iid = await app_conn.fetchval(
                    "INSERT INTO public.integrations (tenant_id, source_id, is_active) "
                    "VALUES ($1, $2, true) RETURNING id",
                    fixtures.tenant_alpha_id,
                    unconf_pid,
                )

            creds_with_unconf = json.loads(
                intake_svc._settings_provider().DEV_MOCK_PARTNER_CREDENTIALS_JSON or "{}"
            )
            creds_with_unconf[f"dev-unconf-{tag}"] = {
                "tenant_id": str(fixtures.tenant_alpha_id),
                "integration_id": str(unconf_iid),
                "source_code": unconf_code,
                "dev_secret": f"unconf-secret-{tag}",
            }
            unconf_settings = Settings(
                ENVIRONMENT="testing",
                ALLOW_DEV_MOCK_PARTNER_AUTH=True,
                DEV_MOCK_PARTNER_CREDENTIALS_JSON=json.dumps(creds_with_unconf),
                APP_DATABASE_URL=app_url,
            )
            intake_with_unconf = IntakeService(
                settings_provider=lambda: unconf_settings,
                rate_limiter=ProcessLocalRateLimiter(),
            )
            app.dependency_overrides[get_intake_service] = lambda: intake_with_unconf
            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                    # Send to unconfigured partner -> 503 SOURCE_CONFIG_NOT_READY, 0 rows
                    _, hdrs_u, body_u = build_partner_a_signed_request(
                        sender_id=f"dev-unconf-{tag}",
                        dev_secret=f"unconf-secret-{tag}",
                        payload=build_partner_a_order_upsert_payload(
                            event_id=f"ev-u-{tag}", order_ref=f"ORD-U-{tag}"
                        ),
                        delivery_id=f"dlv-u-{tag}",
                    )
                    # Re-sign for the exact unconfigured target path
                    from backend.app.services.intake_service import (
                        HEADER_SIGNATURE,
                        HEADER_TIMESTAMP,
                        compute_dev_auth_signature,
                    )

                    unconf_path = f"/api/v1/ingest/{unconf_code}"
                    hdrs_u[HEADER_SIGNATURE] = compute_dev_auth_signature(
                        dev_secret=f"unconf-secret-{tag}",
                        sender_id=f"dev-unconf-{tag}",
                        method="POST",
                        request_target=unconf_path,
                        timestamp=int(hdrs_u[HEADER_TIMESTAMP]),
                        delivery_id=f"dlv-u-{tag}",
                        raw_body=body_u,
                    )
                    r_503 = await client.post(unconf_path, content=body_u, headers=hdrs_u)
                    assert r_503.status_code == 503
                    assert r_503.json()["reason_code"] == "SOURCE_CONFIG_NOT_READY"

                    # Verify 0 raw_events written for unconfigured partner
                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        u_cnt = await app_conn.fetchval(
                            "SELECT COUNT(*)::int FROM public.raw_events WHERE source_id = $1",
                            unconf_pid,
                        )
                        assert u_cnt == 0

                    # --- Scenario 1(b) + Scenario 5: Partner A (no source_status_raw -> NEW) & Partner B (local naive + missing line_total) ---
                    pa_payload_no_status = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s1-a-{tag}",
                        order_ref=f"EG-PA-{tag}",
                        store_id="MOCK-A-STORE-101",
                        revision_seq=1,
                        occurred_at="2026-12-07T11:30:00Z",
                        placed_at="2026-12-07T11:29:45Z",
                        status=None,  # Omitted source_status_raw -> defaults to NEW in T2!
                    )
                    r_pa = await send_partner_a_event(
                        client,
                        sender_id="dev-sender-alpha-a",
                        dev_secret=secrets_map["alpha_a"],
                        payload=pa_payload_no_status,
                        delivery_id=f"dlv-s1-a-{tag}",
                    )
                    assert r_pa.status_code == 202
                    raw_id_pa = uuid.UUID(r_pa.json()["raw_event_id"])

                    # Partner A with naive timestamp -> accepted at Intake, rejected at T2 Contract Validator
                    pa_naive_payload = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s5-naive-{tag}",
                        order_ref=f"EG-PA-NAIVE-{tag}",
                        store_id="MOCK-A-STORE-101",
                        revision_seq=1,
                        occurred_at="2026-12-07T11:30:00",  # naive without offset!
                        placed_at="2026-12-07T11:29:45",
                        status="ORDER_CREATED",
                    )
                    r_pa_naive = await send_partner_a_event(
                        client,
                        sender_id="dev-sender-alpha-a",
                        dev_secret=secrets_map["alpha_a"],
                        payload=pa_naive_payload,
                        delivery_id=f"dlv-s5-naive-{tag}",
                    )
                    assert r_pa_naive.status_code == 202
                    raw_id_pa_naive = uuid.UUID(r_pa_naive.json()["raw_event_id"])

                    # Partner B: flat format, local Riyadh time without offset, item_description, omitted line_total
                    pb_payload = build_partner_b_ticket_upsert_payload(
                        ticket_no=f"EG-PB-{tag}",
                        vendor_outlet_code="MOCK-B-OUTLET-202",
                        notice_id=f"ntc-s1-b-{tag}",
                        state_code="10_NEW",
                        created_local_time="2026-12-07T14:30:00",
                        last_modified_local_time="2026-12-07T14:31:00",
                    )
                    pb_payload["basket"][0].pop("line_total", None)  # computed by Adapter B
                    r_pb = await send_partner_b_event(
                        client,
                        sender_id="dev-sender-alpha-b",
                        dev_secret=secrets_map["alpha_b"],
                        payload=pb_payload,
                        delivery_id=f"dlv-s1-b-{tag}",
                    )
                    assert r_pb.status_code == 202
                    raw_id_pb = uuid.UUID(r_pb.json()["raw_event_id"])

                    # Verify verbatim SHA-256 stored on raw_events
                    expected_pa_sha = hashlib.sha256(
                        json.dumps(pa_payload_no_status, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    ).hexdigest()
                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        stored_sha = await app_conn.fetchval(
                            "SELECT payload_sha256 FROM public.raw_events WHERE id = $1",
                            raw_id_pa,
                        )
                        assert stored_sha == expected_pa_sha

                    # --- Scenario 3: Scoped Receipt Lookup (`401`, `200`, `404` cross-tenant & cross-integration) ---
                    assert (await client.get(f"/api/v1/ingest/events/{raw_id_pa}")).status_code == 401
                    r_rec_own = await fetch_partner_a_receipt(
                        client,
                        sender_id="dev-sender-alpha-a",
                        dev_secret=secrets_map["alpha_a"],
                        raw_event_id=raw_id_pa,
                        delivery_id=f"rcpt-own-{tag}",
                    )
                    assert r_rec_own.status_code == 200
                    assert set(r_rec_own.json().keys()) == set(ReceiptResponse.model_fields.keys())
                    assert "raw_payload" not in r_rec_own.json()

                    # Cross-Tenant (Tenant Beta reading Tenant Alpha's receipt) -> 404
                    r_rec_xtenant = await fetch_partner_a_receipt(
                        client,
                        sender_id="dev-sender-beta-a",
                        dev_secret=secrets_map["beta_a"],
                        raw_event_id=raw_id_pa,
                        delivery_id=f"rcpt-xt-{tag}",
                    )
                    assert r_rec_xtenant.status_code == 404

                    # Cross-Integration (Alpha Partner B reading Alpha Partner A's receipt) -> 404
                    r_rec_xint = await fetch_partner_b_receipt(
                        client,
                        sender_id="dev-sender-alpha-b",
                        dev_secret=secrets_map["alpha_b"],
                        raw_event_id=raw_id_pa,
                        delivery_id=f"rcpt-xi-{tag}",
                    )
                    assert r_rec_xint.status_code == 404
            finally:
                app.dependency_overrides.clear()

            # --- Scenario 4: Pure PARSE_RAW first (verify canonical_event neutrality) ---
            parsed_cnt = await _live_drain_all_queued_jobs(
                queue_sf, hb_engine, parse_sf, apply_sf, allowed_job_types=("PARSE_RAW",)
            )
            assert parsed_cnt >= 3

            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(fixtures.tenant_alpha_id),
                )
                pb_ce_raw = await app_conn.fetchval(
                    "SELECT canonical_event FROM public.processing_jobs "
                    "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                    raw_id_pb,
                )
                pb_ce = json.loads(pb_ce_raw) if isinstance(pb_ce_raw, str) else pb_ce_raw
                assert pb_ce["placed_at"]["has_explicit_offset"] is False
                assert pb_ce["items"][0]["item_description"] == "Garlic sauce and pickles in flatbread"
                assert "content_hash" not in pb_ce

            # --- Scenario 5: Run APPLY_EVENT (T2) ---
            applied_cnt = await _live_drain_all_queued_jobs(
                queue_sf, hb_engine, parse_sf, apply_sf, allowed_job_types=("APPLY_EVENT",)
            )
            assert applied_cnt >= 3

            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(fixtures.tenant_alpha_id),
                )
                # Partner A omitted source_status_raw -> CREATED with status='NEW'
                pa_ord = await app_conn.fetchrow(
                    "SELECT id, status, source_status_raw, content_hash FROM public.orders "
                    "WHERE external_order_id = $1",
                    f"EG-PA-{tag}",
                )
                assert pa_ord is not None and pa_ord["status"] == "NEW" and pa_ord["source_status_raw"] is None
                pa_re_state = await app_conn.fetchval(
                    "SELECT derived_state FROM public.raw_events WHERE id = $1", raw_id_pa
                )
                assert pa_re_state == "SETTLED"

                # Partner A naive timestamp -> REJECTED_INVALID (MISSING_DECLARED_TIMEZONE)
                naive_job = await app_conn.fetchrow(
                    "SELECT state, last_outcome, reason_code FROM public.processing_jobs "
                    "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                    raw_id_pa_naive,
                )
                assert naive_job["state"] == "REJECTED"
                assert naive_job["last_outcome"] == "REJECTED_INVALID"
                assert naive_job["reason_code"] == "MISSING_DECLARED_TIMEZONE"

                # Partner B local 14:30 Asia/Riyadh -> 11:30 UTC
                pb_ord = await app_conn.fetchrow(
                    "SELECT id, status, placed_at FROM public.orders WHERE external_order_id = $1",
                    f"EG-PB-{tag}",
                )
                assert pb_ord is not None and pb_ord["status"] == "NEW"
                assert pb_ord["placed_at"] == datetime(2026, 12, 7, 11, 30, 0, tzinfo=timezone.utc)

            # --- Scenario 6: `declared_timezone` Immutability Guard (`BEFORE INSERT OR UPDATE`, fail-closed GUC) ---
            # 6a-1. Under `ordura_app` + FORCE RLS, `sc_app_admin_update_rls` filters UPDATE with missing/invalid GUC to `UPDATE 0` (row visible under tenant context; value unchanged)
            for bad_guc in (None, "", "false", "1", "TRUE"):
                async with app_conn.transaction():
                    await app_conn.execute(
                        "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                        str(fixtures.tenant_alpha_id),
                    )
                    if bad_guc is not None:
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.is_platform_admin', $1, true)",
                            bad_guc,
                        )
                    visible_before = await app_conn.fetchval(
                        "SELECT declared_timezone FROM public.source_configs WHERE source_id = $1",
                        fixtures.partner_b_id,
                    )
                    assert visible_before == "Asia/Riyadh", (
                        f"Expected source_configs row visible under tenant context for bad_guc={bad_guc!r}, "
                        f"got {visible_before!r}"
                    )
                    update_status = await app_conn.execute(
                        "UPDATE public.source_configs SET declared_timezone = 'UTC' WHERE source_id = $1",
                        fixtures.partner_b_id,
                    )
                    assert update_status == "UPDATE 0", (
                        f"Expected RLS UPDATE 0 for bad_guc={bad_guc!r}, got {update_status!r}"
                    )
                    unchanged_tz = await app_conn.fetchval(
                        "SELECT declared_timezone FROM public.source_configs WHERE source_id = $1",
                        fixtures.partner_b_id,
                    )
                    assert unchanged_tz == "Asia/Riyadh"

            # Prepare parent mapping version 1 for `unconf_pid` so FK passes and INSERT reaches `trg_source_configs_timezone_immutable_guard`
            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
                )
                await app_conn.execute(
                    "INSERT INTO public.source_status_mapping_versions (source_id, mapping_version, notes) "
                    "VALUES ($1, 1, 's6 test')",
                    unconf_pid,
                )

            # 6a-2. INSERT into `source_configs` with missing/invalid GUC is rejected directly by `BEFORE INSERT` declared_timezone guard (SQLSTATE P0001)
            for bad_guc in (None, "", "false", "1", "TRUE"):
                with pytest.raises(
                    asyncpg.RaiseError, match="Platform admin context required"
                ) as exc_ins:
                    async with app_conn.transaction():
                        if bad_guc is not None:
                            await app_conn.execute(
                                "SELECT pg_catalog.set_config('ordura.is_platform_admin', $1, true)",
                                bad_guc,
                            )
                        await app_conn.execute(
                            "INSERT INTO public.source_configs (source_id, active_mapping_version, freshness_mode, "
                            "require_freshness_token, latest_snapshot_guaranteed, declared_timezone) "
                            "VALUES ($1, 1, 'VERSION', false, true, 'UTC')",
                            unconf_pid,
                        )
                assert exc_ins.value.sqlstate == "P0001"
                async with app_conn.transaction(readonly=True):
                    await app_conn.execute(
                        "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
                    )
                    await app_conn.execute(
                        "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                        str(fixtures.tenant_alpha_id),
                    )
                    unconf_cfg_cnt = await app_conn.fetchval(
                        "SELECT COUNT(*)::int FROM public.source_configs WHERE source_id = $1",
                        unconf_pid,
                    )
                    assert unconf_cfg_cnt == 0

            # 6b. Pre-raw-event INSERT & UPDATE allowed under is_platform_admin='true' on `unconf_pid`
            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
                )
                await app_conn.execute(
                    "INSERT INTO public.source_configs (source_id, active_mapping_version, freshness_mode, "
                    "require_freshness_token, latest_snapshot_guaranteed, declared_timezone) "
                    "VALUES ($1, 1, 'VERSION', false, true, NULL)",
                    unconf_pid,
                )
                await app_conn.execute(
                    "UPDATE public.source_configs SET declared_timezone = 'Asia/Riyadh' WHERE source_id = $1",
                    unconf_pid,
                )

            # 6c. Post-raw-event UPDATE rejected physically for both Partner B (Asia/Riyadh->UTC) & Partner A (NULL->Asia/Riyadh)
            for pid_target, new_tz in (
                (fixtures.partner_b_id, "UTC"),
                (fixtures.partner_a_id, "Asia/Riyadh"),
            ):
                with pytest.raises(asyncpg.RaiseError):
                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
                        )
                        await app_conn.execute(
                            "UPDATE public.source_configs SET declared_timezone = $1 WHERE source_id = $2",
                            new_tz,
                            pid_target,
                        )

            await _live_assert_invariants_zero(
                app_conn, queue_sf, (fixtures.tenant_alpha_id, fixtures.tenant_beta_id)
            )
    finally:
        app.dependency_overrides.clear()
        await app_conn.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice6_exit_gate_scenarios_07_to_12_revisions_fsm_read_apis_rbac_and_idm():
    """
    Phase 2 Exit Gate Scenarios 7–12 (Live PostgreSQL 18.4 `127.0.0.1:15432 / ordura_test`):
    - Scenario 7: Canonical-only revision archive (zero `source_extras`), non-final replacement
      without `source_status_raw`, duplicate & stale no-ops, `IMMUTABLE_FIELD_CONFLICT`.
    - Scenario 8: 7-status FSM, `SKIPPED_STATES`, `WAITING_FOR_ORDER` + `Releaser` (`release_count=1`),
      terminal `DELIVERED` protection (`FINAL_ORDER_MODIFIED`, `ALREADY_FINAL`).
    - Scenario 9: Real signed JWT via `create_access_token()` from DB `public.users` rows
      (live `require_tenant_dashboard_user` DB verification per `S6-D5`) -> all 4 Read APIs,
      inactive branch visibility, all 3 `sort_by` x 2 `sort_order` with deterministic `id`
      tie-breaker, filters, 3dp JSON strings, replaced items with `item_description`,
      chronological status history.
    - Scenario 10: Real login as `platform_super_admin` -> `403 Forbidden` on ALL 4 Read APIs.
    - Scenario 11: Real login as `alpha_sup_main` (branch-scoped), zero-branch supervisor, and
      `beta_admin` (cross-tenant RLS `404` on orders, unified `403` on foreign/non-existent `branch_id`).
    - Scenario 12: Network (`IDM-5`) & logical (`IDM-1`/`IDM-2`) deduplication.
    """
    app_url = require_test_app_database_url()
    fixtures, intake_svc, synth_pw, secrets_map = await _live_seed_and_build_intake(app_url)
    tag = uuid.uuid4().hex[:8]
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))

    try:
        async with _live_worker_runtime_factories() as (queue_sf, hb_engine, parse_sf, apply_sf):
            # Create an inactive branch & zero-branch supervisor in Tenant Alpha to verify S6-D1 & S6-D2
            from backend.app.core.security import hash_password

            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
                )
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(fixtures.tenant_alpha_id),
                )
                inactive_branch_id = await app_conn.fetchval(
                    "INSERT INTO public.branches (tenant_id, name, code, city, district, is_active) "
                    "VALUES ($1, $2, $3, 'Riyadh', 'Al-Malqa', false) RETURNING id",
                    fixtures.tenant_alpha_id,
                    f"Branch Alpha-Closed-{tag}",
                    f"ALP-ZZ-{tag}",
                )
                zero_sup_email = f"alpha_sup_zero_{tag}@{SYNTHETIC_EMAIL_DOMAIN}"
                await app_conn.execute(
                    "INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role, is_active) "
                    "VALUES ($1, $2, $3, 'Zero Branch Sup', 'BRANCH_SUPERVISOR', true)",
                    fixtures.tenant_alpha_id,
                    zero_sup_email,
                    hash_password(synth_pw),
                )
                inactive_admin_email = f"alpha_inactive_admin_{tag}@{SYNTHETIC_EMAIL_DOMAIN}"
                await app_conn.execute(
                    "INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role, is_active) "
                    "VALUES ($1, $2, $3, 'Inactive Alpha Admin', 'RESTAURANT_ADMIN', false)",
                    fixtures.tenant_alpha_id,
                    inactive_admin_email,
                    hash_password(synth_pw),
                )

            app.dependency_overrides[get_intake_service] = lambda: intake_svc
            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                    # --- Scenario 7: Non-final order replacement without status + revision archive (I10) ---
                    ord_s7_ref = f"EG-S7-{tag}"
                    p_s7_v2 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s7-v2-{tag}",
                        order_ref=ord_s7_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=2,
                        occurred_at="2026-12-07T12:00:00Z",
                        placed_at="2026-12-07T11:59:00Z",
                        status="KITCHEN_PREPARING",
                    )
                    assert (
                        await send_partner_a_event(
                            client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                            payload=p_s7_v2, delivery_id=f"dlv-s7-v2-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # Identical content without status -> DUPLICATE_IGNORED
                    p_s7_dup = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s7-dup-{tag}",
                        order_ref=ord_s7_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=2,
                        occurred_at="2026-12-07T12:00:30Z",
                        placed_at="2026-12-07T11:59:00Z",
                        status=None,
                    )
                    assert (
                        await send_partner_a_event(
                            client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                            payload=p_s7_dup, delivery_id=f"dlv-s7-dup-{tag}",
                        )
                    ).status_code == 202

                    # Stale revision_seq=1 without status -> STALE_UPDATE
                    p_s7_stale = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s7-stale-{tag}",
                        order_ref=ord_s7_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=1,
                        occurred_at="2026-12-07T12:01:00Z",
                        placed_at="2026-12-07T11:59:00Z",
                        status=None,
                    )
                    p_s7_stale["order"]["totals"]["total"] = "85.000"
                    assert (
                        await send_partner_a_event(
                            client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                            payload=p_s7_stale, delivery_id=f"dlv-s7-stale-{tag}",
                        )
                    ).status_code == 202

                    # Newer revision_seq=3 WITHOUT source_status_raw -> archives rev 1 & replaces items
                    p_s7_v3 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s7-v3-{tag}",
                        order_ref=ord_s7_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=3,
                        occurred_at="2026-12-07T12:02:00Z",
                        placed_at="2026-12-07T11:59:00Z",
                        status=None,
                    )
                    p_s7_v3["order"]["totals"]["total"] = "120.500"
                    p_s7_v3["order"]["totals"]["subtotal"] = "105.000"
                    p_s7_v3["order"]["lines"][0]["item_name"] = "Double Wagyu Burger"
                    p_s7_v3["order"]["lines"][0]["item_description"] = "Replaced canonical item description"
                    p_s7_v3["order"]["lines"][0]["unit_price"] = "52.500"
                    p_s7_v3["order"]["lines"][0]["line_total"] = "105.000"
                    assert (
                        await send_partner_a_event(
                            client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                            payload=p_s7_v3, delivery_id=f"dlv-s7-v3-{tag}",
                        )
                    ).status_code == 202

                    # Branch change -> IMMUTABLE_FIELD_CONFLICT
                    p_s7_conflict = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s7-cf-{tag}",
                        order_ref=ord_s7_ref,
                        store_id="MOCK-A-STORE-102",  # different branch!
                        revision_seq=4,
                        occurred_at="2026-12-07T12:03:00Z",
                        placed_at="2026-12-07T11:59:00Z",
                        status=None,
                    )
                    r_cf = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_s7_conflict, delivery_id=f"dlv-s7-cf-{tag}",
                    )
                    assert r_cf.status_code == 202
                    raw_cf_id = uuid.UUID(r_cf.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # Verify S7 DB state: status stayed PREPARING, 1 revision archived, conflict REJECTED
                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        s7_ord = await app_conn.fetchrow(
                            "SELECT id, status, total_amount FROM public.orders WHERE external_order_id = $1",
                            ord_s7_ref,
                        )
                        assert s7_ord["status"] == "PREPARING"
                        assert s7_ord["total_amount"] == Decimal("120.500")
                        s7_order_id = s7_ord["id"]
                        rev_cnt = await app_conn.fetchval(
                            "SELECT COUNT(*)::int FROM public.order_content_revisions WHERE order_id = $1",
                            s7_order_id,
                        )
                        assert rev_cnt == 1
                        osh_cnt = await app_conn.fetchval(
                            "SELECT COUNT(*)::int FROM public.order_status_history WHERE order_id = $1",
                            s7_order_id,
                        )
                        assert osh_cnt == 1  # No fabricated status row on status-less replacement!
                        cf_job = await app_conn.fetchrow(
                            "SELECT state, last_outcome, reason_code FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_cf_id,
                        )
                        assert cf_job["state"] == "REJECTED"
                        assert cf_job["reason_code"] == "IMMUTABLE_FIELD_CONFLICT"

                    # --- Scenario 8: WAITING_FOR_ORDER + Releaser + SKIPPED_STATES + DELIVERED protection ---
                    ord_s8_ref = f"EG-S8-{tag}"
                    # 8a. STATUS_CHANGE arrives BEFORE ORDER_UPSERT -> WAITING_FOR_ORDER
                    r_wait = await send_partner_a_event(
                        client,
                        sender_id="dev-sender-alpha-a",
                        dev_secret=secrets_map["alpha_a"],
                        payload=build_partner_a_status_change_payload(
                            event_id=f"ev-s8-wait-{tag}",
                            order_ref=ord_s8_ref,
                            status="READY_FOR_COURIER",
                            store_id="MOCK-A-STORE-102",  # Alpha-North (unassigned to alpha_sup_main!)
                            occurred_at="2026-12-07T12:15:00Z",
                        ),
                        delivery_id=f"dlv-s8-wait-{tag}",
                    )
                    assert r_wait.status_code == 202
                    raw_wait_id = uuid.UUID(r_wait.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 8b. ORDER_UPSERT arrives -> Releaser releases WAITING job (release_count=1) -> READY (SKIPPED_STATES)
                    assert (
                        await send_partner_a_event(
                            client,
                            sender_id="dev-sender-alpha-a",
                            dev_secret=secrets_map["alpha_a"],
                            payload=build_partner_a_order_upsert_payload(
                                event_id=f"ev-s8-create-{tag}",
                                order_ref=ord_s8_ref,
                                store_id="MOCK-A-STORE-102",
                                revision_seq=1,
                                occurred_at="2026-12-07T12:10:00Z",
                                placed_at="2026-12-07T12:09:00Z",
                                status="ORDER_CREATED",
                            ),
                            delivery_id=f"dlv-s8-create-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)
                    rel_res = await run_releaser_batch(queue_sf)
                    assert rel_res.released >= 1
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 8c. Transition to DELIVERED, then send FINAL_ORDER_MODIFIED & backward status -> ALREADY_FINAL
                    assert (
                        await send_partner_a_event(
                            client,
                            sender_id="dev-sender-alpha-a",
                            dev_secret=secrets_map["alpha_a"],
                            payload=build_partner_a_status_change_payload(
                                event_id=f"ev-s8-deliv-{tag}",
                                order_ref=ord_s8_ref,
                                status="DELIVERED_TO_CUSTOMER",
                                store_id="MOCK-A-STORE-102",
                                occurred_at="2026-12-07T12:25:00Z",
                            ),
                            delivery_id=f"dlv-s8-deliv-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    p_final_mod = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s8-fmod-{tag}",
                        order_ref=ord_s8_ref,
                        store_id="MOCK-A-STORE-102",
                        revision_seq=2,
                        occurred_at="2026-12-07T12:26:00Z",
                        placed_at="2026-12-07T12:09:00Z",
                        status=None,
                    )
                    p_final_mod["order"]["totals"]["total"] = "200.000"
                    r_fmod = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_final_mod, delivery_id=f"dlv-s8-fmod-{tag}",
                    )
                    raw_fmod_id = uuid.UUID(r_fmod.json()["raw_event_id"])
                    assert (
                        await send_partner_a_event(
                            client,
                            sender_id="dev-sender-alpha-a",
                            dev_secret=secrets_map["alpha_a"],
                            payload=build_partner_a_status_change_payload(
                                event_id=f"ev-s8-back-{tag}",
                                order_ref=ord_s8_ref,
                                status="KITCHEN_PREPARING",
                                store_id="MOCK-A-STORE-102",
                                occurred_at="2026-12-07T12:27:00Z",
                            ),
                            delivery_id=f"dlv-s8-back-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # Also seed a Partner B order on Alpha-Main & a Tenant Beta order on Beta-Central
                    ord_pb_ref = f"EG-PB-S9-{tag}"
                    assert (
                        await send_partner_b_event(
                            client,
                            sender_id="dev-sender-alpha-b",
                            dev_secret=secrets_map["alpha_b"],
                            payload=build_partner_b_ticket_upsert_payload(
                                ticket_no=ord_pb_ref,
                                vendor_outlet_code="MOCK-B-OUTLET-202",
                                notice_id=f"ntc-s9-{tag}",
                                state_code="30_COOKING",
                                created_local_time="2026-12-07T15:09:00",  # 12:09 UTC — tie with ord_s8_ref!
                                last_modified_local_time="2026-12-07T15:10:00",
                            ),
                            delivery_id=f"dlv-pb-s9-{tag}",
                        )
                    ).status_code == 202
                    ord_beta_ref = f"EG-BETA-{tag}"
                    assert (
                        await send_partner_a_event(
                            client,
                            sender_id="dev-sender-beta-a",
                            dev_secret=secrets_map["beta_a"],
                            payload=build_partner_a_order_upsert_payload(
                                event_id=f"ev-beta-{tag}",
                                order_ref=ord_beta_ref,
                                store_id="MOCK-A-STORE-909",
                                revision_seq=1,
                                occurred_at="2026-12-07T12:30:00Z",
                                placed_at="2026-12-07T12:29:00Z",
                                status="ORDER_CREATED",
                            ),
                            delivery_id=f"dlv-beta-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        s8_ord = await app_conn.fetchrow(
                            "SELECT id, status, total_amount FROM public.orders WHERE external_order_id = $1",
                            ord_s8_ref,
                        )
                        assert s8_ord["status"] == "DELIVERED"
                        assert s8_ord["total_amount"] == Decimal("95.500")  # Unchanged by FINAL_ORDER_MODIFIED
                        north_order_id = s8_ord["id"]
                        fmod_job = await app_conn.fetchrow(
                            "SELECT state, reason_code FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_fmod_id,
                        )
                        assert fmod_job["state"] == "REJECTED" and fmod_job["reason_code"] == "FINAL_ORDER_MODIFIED"
                        wait_job = await app_conn.fetchrow(
                            "SELECT release_count, state FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_wait_id,
                        )
                        assert wait_job["release_count"] == 1 and wait_job["state"] == "SUCCEEDED"

                    # --- Scenario 12: Network (IDM-5) & Logical (IDM-1/IDM-2) deduplication ---
                    p_idm = build_partner_a_order_upsert_payload(
                        event_id=f"ev-idm12-{tag}",
                        order_ref=ord_s7_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=3,
                        occurred_at="2026-12-07T12:02:00Z",
                        placed_at="2026-12-07T11:59:00Z",
                        status=None,
                    )
                    p_idm["order"]["totals"]["total"] = "120.500"
                    p_idm["order"]["totals"]["subtotal"] = "105.000"
                    p_idm["order"]["lines"][0]["item_name"] = "Double Wagyu Burger"
                    p_idm["order"]["lines"][0]["item_description"] = "Replaced canonical item description"
                    p_idm["order"]["lines"][0]["unit_price"] = "52.500"
                    p_idm["order"]["lines"][0]["line_total"] = "105.000"
                    ts_idm = int(time.time())
                    r_idm_1 = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_idm, delivery_id=f"dlv-idm12-same-{tag}", timestamp=ts_idm,
                    )
                    r_idm_2 = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_idm, delivery_id=f"dlv-idm12-same-{tag}", timestamp=ts_idm,
                    )
                    assert r_idm_1.status_code == 202 and r_idm_2.status_code == 202
                    assert r_idm_1.json()["raw_event_id"] == r_idm_2.json()["raw_event_id"]  # IDM-5!
                    # Logical duplicate with new delivery_id -> DUPLICATE_IGNORED
                    r_idm_3 = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_idm, delivery_id=f"dlv-idm12-new-{tag}",
                    )
                    assert r_idm_3.status_code == 202
                    raw_idm3 = uuid.UUID(r_idm_3.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)
                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        idm3_out = await app_conn.fetchval(
                            "SELECT last_outcome FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_idm3,
                        )
                        assert idm3_out == "DUPLICATE_IGNORED"

                    # --- Helper: real signed JWT via `create_access_token()` from live DB `public.users` rows (`Option A`) ---
                    # Uses `ordura_app` + `ordura.auth_email` RLS context (identical to `auth.py`), preserving
                    # full live `require_tenant_dashboard_user` verification (`is_active`, `role`, `tenant_id`,
                    # `assigned_branch_ids`) per `S6-D5` with ZERO auth dependency overrides.
                    async def _issue_jwt_header_from_db_user(email: str) -> dict[str, str]:
                        normalized_email = email.strip().lower()
                        async with app_conn.transaction(readonly=True):
                            await app_conn.execute(
                                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
                            )
                            await app_conn.execute(
                                "SELECT pg_catalog.set_config('ordura.auth_email', $1, true)",
                                normalized_email,
                            )
                            user_row = await app_conn.fetchrow(
                                "SELECT id, tenant_id, role, email, is_active "
                                "FROM public.users WHERE LOWER(email) = LOWER($1)",
                                normalized_email,
                            )
                        assert user_row is not None, f"Seeded DB user row not found for {email}"
                        access_token = create_access_token(
                            subject=user_row["id"],
                            tenant_id=user_row["tenant_id"],
                            role=user_row["role"],
                            email=user_row["email"],
                        )
                        return {"Authorization": f"Bearer {access_token}"}

                    hdr_admin = await _issue_jwt_header_from_db_user(f"alpha_admin@{SYNTHETIC_EMAIL_DOMAIN}")
                    hdr_sup = await _issue_jwt_header_from_db_user(f"alpha_sup_main@{SYNTHETIC_EMAIL_DOMAIN}")
                    hdr_sup_zero = await _issue_jwt_header_from_db_user(zero_sup_email)
                    hdr_inactive = await _issue_jwt_header_from_db_user(inactive_admin_email)
                    hdr_beta = await _issue_jwt_header_from_db_user(f"beta_admin@{SYNTHETIC_EMAIL_DOMAIN}")
                    hdr_sa = await _issue_jwt_header_from_db_user(f"platform_super_admin@{SYNTHETIC_EMAIL_DOMAIN}")

                    # --- Scenario 9: RESTAURANT_ADMIN unified Read APIs & deterministic sorting ---
                    r_br = await client.get("/api/v1/branches", headers=hdr_admin)
                    assert r_br.status_code == 200
                    br_list = r_br.json()
                    assert [b["code"] for b in br_list] == sorted(b["code"] for b in br_list)
                    assert any(b["id"] == str(inactive_branch_id) and b["is_active"] is False for b in br_list)

                    # Unified orders from both Partner A and Partner B
                    r_ord_all = await client.get(f"/api/v1/orders?search={tag}", headers=hdr_admin)
                    assert r_ord_all.status_code == 200
                    items_all = r_ord_all.json()["items"]
                    source_codes_seen = {it["source_code"] for it in items_all}
                    assert {"mock_partner_a", "mock_partner_b"}.issubset(source_codes_seen)

                    # Verify ALL 3 sort_by x 2 sort_order + deterministic `id` tie-breaker
                    for sb in ORDER_SORT_FIELDS:
                        for so in ORDER_SORT_ORDERS:
                            r_s = await client.get(
                                f"/api/v1/orders?search={tag}&sort_by={sb}&sort_order={so}&page_size=50",
                                headers=hdr_admin,
                            )
                            assert r_s.status_code == 200
                            got_items = r_s.json()["items"]
                            key_fn = (
                                (lambda x: (Decimal(x["total_amount"]), uuid.UUID(x["id"])))
                                if sb == "total_amount"
                                else (lambda x, _sb=sb: (x[_sb], uuid.UUID(x["id"])))
                            )
                            expected_sorted = sorted(got_items, key=key_fn, reverse=(so == "desc"))
                            assert [x["id"] for x in got_items] == [x["id"] for x in expected_sorted]

                    # Replaced order detail reflects updated canonical items + item_description + 3dp money
                    r_det = await client.get(f"/api/v1/orders/{s7_order_id}", headers=hdr_admin)
                    assert r_det.status_code == 200
                    det = r_det.json()
                    assert det["total_amount"] == "120.500"
                    assert det["items"][0]["item_name"] == "Double Wagyu Burger"
                    assert det["items"][0]["item_description"] == "Replaced canonical item description"
                    assert det["items"][0]["quantity"] == 2
                    assert FORBIDDEN_API_FIELDS.isdisjoint(set(det.keys()))

                    # History of S8 order shows NORMAL, SKIPPED_STATES, DELIVERED, and ALREADY_FINAL (applied=False)
                    r_hist = await client.get(f"/api/v1/orders/{north_order_id}/history", headers=hdr_admin)
                    assert r_hist.status_code == 200
                    h_list = r_hist.json()
                    assert len(h_list) >= 4
                    assert any(h["applied"] is True and h["transition_kind"] == "SKIPPED_STATES" for h in h_list)
                    assert any(h["applied"] is False and h["ignored_reason"] == "ALREADY_FINAL" for h in h_list)

                    # --- Scenario 10: PLATFORM_SUPER_ADMIN & Inactive DB User -> 403 Forbidden on ALL 4 Read APIs ---
                    for path in (
                        "/api/v1/branches",
                        f"/api/v1/branches?tenant_id={fixtures.tenant_alpha_id}",
                        "/api/v1/orders",
                        f"/api/v1/orders?tenant_id={fixtures.tenant_alpha_id}",
                        f"/api/v1/orders/{s7_order_id}",
                        f"/api/v1/orders/{s7_order_id}/history",
                    ):
                        r_sa = await client.get(path, headers=hdr_sa)
                        assert r_sa.status_code == 403, f"Expected 403 for super_admin on {path}"

                    # Inactive DB user (`is_active = false`) with valid signed JWT -> 403 Forbidden via live DB check (`S6-D5`)
                    for path in (
                        "/api/v1/branches",
                        "/api/v1/orders",
                        f"/api/v1/orders/{s7_order_id}",
                        f"/api/v1/orders/{s7_order_id}/history",
                    ):
                        r_inact = await client.get(path, headers=hdr_inactive)
                        assert r_inact.status_code == 403, f"Expected 403 for inactive DB user on {path}"

                    # --- Scenario 11: BRANCH_SUPERVISOR isolation + Cross-Tenant RLS (`S6-D2`) ---
                    r_sup_br = await client.get("/api/v1/branches", headers=hdr_sup)
                    assert r_sup_br.status_code == 200
                    assert [b["id"] for b in r_sup_br.json()] == [str(fixtures.branch_alpha_main_id)]

                    r_sup_ords = await client.get(f"/api/v1/orders?search={tag}", headers=hdr_sup)
                    assert r_sup_ords.status_code == 200
                    assert all(o["branch_id"] == str(fixtures.branch_alpha_main_id) for o in r_sup_ords.json()["items"])

                    # Supervisor accessing unassigned branch inside same tenant -> 403
                    assert (
                        await client.get(f"/api/v1/orders?branch_id={fixtures.branch_alpha_north_id}", headers=hdr_sup)
                    ).status_code == 403
                    assert (
                        await client.get(f"/api/v1/orders/{north_order_id}", headers=hdr_sup)
                    ).status_code == 403
                    assert (
                        await client.get(f"/api/v1/orders/{north_order_id}/history", headers=hdr_sup)
                    ).status_code == 403

                    # Zero-branch supervisor -> 200 empty [] / PaginatedResponse; 403 on any branch_id
                    assert (await client.get("/api/v1/branches", headers=hdr_sup_zero)).json() == []
                    r_z_ords = await client.get("/api/v1/orders", headers=hdr_sup_zero)
                    assert r_z_ords.status_code == 200 and r_z_ords.json()["total"] == 0
                    assert (
                        await client.get(f"/api/v1/orders?branch_id={fixtures.branch_alpha_main_id}", headers=hdr_sup_zero)
                    ).status_code == 403

                    # Tenant Beta admin -> sees only Beta; 404 on Alpha order IDs; unified 403 on Alpha/missing branch_id
                    r_beta_ords = await client.get(f"/api/v1/orders?search={tag}", headers=hdr_beta)
                    assert r_beta_ords.status_code == 200
                    assert [o["external_order_id"] for o in r_beta_ords.json()["items"]] == [ord_beta_ref]
                    assert (await client.get(f"/api/v1/orders/{s7_order_id}", headers=hdr_beta)).status_code == 404
                    assert (await client.get(f"/api/v1/orders/{s7_order_id}/history", headers=hdr_beta)).status_code == 404
                    assert (
                        await client.get(f"/api/v1/orders?branch_id={fixtures.branch_alpha_main_id}", headers=hdr_beta)
                    ).status_code == 403
                    assert (
                        await client.get(f"/api/v1/orders?branch_id={uuid.uuid4()}", headers=hdr_beta)
                    ).status_code == 403
            finally:
                app.dependency_overrides.clear()

            await _live_assert_invariants_zero(
                app_conn, queue_sf, (fixtures.tenant_alpha_id, fixtures.tenant_beta_id)
            )
    finally:
        app.dependency_overrides.clear()
        await app_conn.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice6_exit_gate_scenarios_13_14abc_15_16_t45_dual_path_freshness_and_invariants():
    """
    Phase 2 Exit Gate Scenarios 13, 14(a)(b)(c), 15, and 16 (Live PostgreSQL 18.4):
    - Scenario 13: T45 60/60 direct table denials across 3 worker roles x 5 Order Core tables x
      4 operations + AU-5 integration mismatch early halt.
    - Scenario 14(a)(b)(c): Malformed JSON (`T1r -> 400`), `MISSING_REQUIRED_STATUS` (`REJECTED`)
      vs `UNMAPPED_STORE`/`UNMAPPED_STATUS` (`NEEDS_REVIEW`), 5-attempt `RETRIES_EXHAUSTED`.
    - Scenario 15 (`UD-P2-06 Option B`): Dual-path `ORDER_UPSERT` success pairs & `SAVEPOINT`
      atomic rollback on `NEEDS_REVIEW` / `REJECTED_CONFLICT` with `CanonicalEvent` preserved.
    - Scenario 16 (`UD-P2-07 Option A`): Full Freshness Token decision tree (new without token,
      duplicate without token + status, changed without token -> `MISSING_FRESHNESS_TOKEN` +
      `SAVEPOINT` rollback, `stored=NULL` with `latest_snapshot_guaranteed=true/false`,
      `FRESHNESS_MODE_MISMATCH`, `<`/`==`/`>`, and `I1..I7 == 0`, `I10 == 0`).
    """
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", REQUIRED_WORKER_QUEUE_ROLE)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", REQUIRED_WORKER_PARSE_ROLE)
    a_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", REQUIRED_WORKER_APPLY_ROLE)

    fixtures, intake_svc, _pw, secrets_map = await _live_seed_and_build_intake(app_url)
    tag = uuid.uuid4().hex[:8]
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))

    try:
        # --- Scenario 13(a): T45 full 60/60 denial matrix across 3 worker roles x 5 Order Core tables ---
        order_core_tables = (
            "orders",
            "order_items",
            "order_status_history",
            "order_content_revisions",
            "order_content_revision_items",
        )
        denials = 0
        for w_url in (q_url, p_url, a_url):
            w_conn = await asyncpg.connect(_to_asyncpg_dsn(w_url))
            try:
                for tbl in order_core_tables:
                    for sql_op in (
                        f"SELECT 1 FROM public.{tbl} LIMIT 1",
                        f"INSERT INTO public.{tbl} DEFAULT VALUES",
                        f"UPDATE public.{tbl} SET id = id WHERE false",
                        f"DELETE FROM public.{tbl} WHERE false",
                    ):
                        with pytest.raises(asyncpg.InsufficientPrivilegeError):
                            async with w_conn.transaction():
                                await w_conn.execute(sql_op)
                        denials += 1
            finally:
                await w_conn.close()
        assert denials == 60

        async with _live_worker_runtime_factories() as (queue_sf, hb_engine, parse_sf, apply_sf):
            # --- Scenario 13(b): AU-5 early halt on inactive integration (0 Order Core touches) ---
            # Create integration active for T1/PARSE_RAW, stage APPLY_EVENT via real roles, then
            # deactivate the integration strictly AFTER PARSE_RAW and BEFORE APPLY_EVENT.
            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
                )
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(fixtures.tenant_alpha_id),
                )
                inactive_iid = await app_conn.fetchval(
                    "INSERT INTO public.integrations (tenant_id, source_id, is_active) "
                    "VALUES ($1, $2, true) RETURNING id",
                    fixtures.tenant_alpha_id,
                    fixtures.partner_a_id,
                )
            au5_apply_id = await _live_enqueue_synthetic_apply_event_via_real_roles(
                app_conn,
                queue_sf,
                parse_sf,
                tenant_id=fixtures.tenant_alpha_id,
                source_id=fixtures.partner_a_id,
                integration_id=inactive_iid,
                adapter_name="mock_partner_a",
                canonical_event_dict={
                    "kind": "STATUS_CHANGE",
                    "source_code": "mock_partner_a",
                    "external_store_id": "MOCK-A-STORE-101",
                    "external_order_id": f"AU5-{tag}",
                    "external_event_id": f"ev-au5-{tag}",
                    "event_time": {"raw_value": "2026-12-07T12:00:00Z", "has_explicit_offset": True},
                    "source_status_raw": "KITCHEN_PREPARING",
                },
                signature_seed=f"au5-{tag}",
            )
            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
                )
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(fixtures.tenant_alpha_id),
                )
                await app_conn.execute(
                    "UPDATE public.integrations SET is_active = false WHERE id = $1",
                    inactive_iid,
                )
            await _live_drain_all_queued_jobs(
                queue_sf, hb_engine, parse_sf, apply_sf, allowed_job_types=("APPLY_EVENT",)
            )
            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(fixtures.tenant_alpha_id),
                )
                au5_row = await app_conn.fetchrow(
                    "SELECT state, last_outcome, reason_code, order_id FROM public.processing_jobs WHERE id = $1",
                    au5_apply_id,
                )
                assert au5_row["state"] == "REJECTED"
                assert au5_row["last_outcome"] == "REJECTED_INVALID"
                assert au5_row["reason_code"] == "INACTIVE_INTEGRATION"
                assert au5_row["order_id"] is None

            app.dependency_overrides[get_intake_service] = lambda: intake_svc
            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                    # --- Scenario 14(a): Malformed JSON -> T1r 400 ---
                    r_bad_json = await send_partner_a_event(
                        client,
                        sender_id="dev-sender-alpha-a",
                        dev_secret=secrets_map["alpha_a"],
                        payload=None,
                        raw_bytes_override=b"{broken-json",
                        delivery_id=f"dlv-s14a-{tag}",
                    )
                    assert r_bad_json.status_code == 400
                    assert r_bad_json.json()["reason_code"] == "MALFORMED_JSON"

                    # --- Scenario 14(b): MISSING_REQUIRED_STATUS (REJECTED) vs UNMAPPED_STORE/UNMAPPED_STATUS (NEEDS_REVIEW) ---
                    # 14(b-1): STATUS_CHANGE without source_status_raw -> REJECTED / REJECTED_INVALID / MISSING_REQUIRED_STATUS
                    mrs_apply_id = await _live_enqueue_synthetic_apply_event_via_real_roles(
                        app_conn,
                        queue_sf,
                        parse_sf,
                        tenant_id=fixtures.tenant_alpha_id,
                        source_id=fixtures.partner_a_id,
                        integration_id=fixtures.int_alpha_a_id,
                        adapter_name="mock_partner_a",
                        canonical_event_dict={
                            "kind": "STATUS_CHANGE",
                            "source_code": "mock_partner_a",
                            "external_store_id": "MOCK-A-STORE-101",
                            "external_order_id": f"EG-MRS-{tag}",
                            "external_event_id": f"ev-mrs-{tag}",
                            "event_time": {"raw_value": "2026-12-07T12:00:00Z", "has_explicit_offset": True},
                            "source_status_raw": None,
                        },
                        signature_seed=f"mrs-{tag}",
                    )

                    r_ustore = await send_partner_a_event(
                        client,
                        sender_id="dev-sender-alpha-a",
                        dev_secret=secrets_map["alpha_a"],
                        payload=build_partner_a_order_upsert_payload(
                            event_id=f"ev-s14-ustore-{tag}",
                            order_ref=f"EG-USTORE-{tag}",
                            store_id="UNKNOWN-STORE-999",
                            revision_seq=1,
                        ),
                        delivery_id=f"dlv-s14-ustore-{tag}",
                    )
                    raw_ustore_id = uuid.UUID(r_ustore.json()["raw_event_id"])

                    r_ustatus = await send_partner_a_event(
                        client,
                        sender_id="dev-sender-alpha-a",
                        dev_secret=secrets_map["alpha_a"],
                        payload=build_partner_a_order_upsert_payload(
                            event_id=f"ev-s14-ustatus-{tag}",
                            order_ref=f"EG-USTATUS-{tag}",
                            store_id="MOCK-A-STORE-101",
                            revision_seq=1,
                            status="UNMAPPED_PARTNER_CODE_XYZ",
                        ),
                        delivery_id=f"dlv-s14-ustatus-{tag}",
                    )
                    raw_ustatus_id = uuid.UUID(r_ustatus.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        mrs_row = await app_conn.fetchrow(
                            "SELECT state, last_outcome, reason_code FROM public.processing_jobs WHERE id = $1",
                            mrs_apply_id,
                        )
                        assert mrs_row["state"] == "REJECTED"
                        assert mrs_row["last_outcome"] == "REJECTED_INVALID"
                        assert mrs_row["reason_code"] == "MISSING_REQUIRED_STATUS"
                        us_row = await app_conn.fetchrow(
                            "SELECT state, reason_code FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_ustore_id,
                        )
                        assert us_row["state"] == "NEEDS_REVIEW" and us_row["reason_code"] == "UNMAPPED_STORE"
                        ust_row = await app_conn.fetchrow(
                            "SELECT state, reason_code FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_ustatus_id,
                        )
                        assert ust_row["state"] == "NEEDS_REVIEW" and ust_row["reason_code"] == "UNMAPPED_STATUS"

                    # --- Scenario 14(c): 5 transient failures -> NEEDS_REVIEW / RETRIES_EXHAUSTED ---
                    r_tf5 = await send_partner_a_event(
                        client,
                        sender_id="dev-sender-alpha-a",
                        dev_secret=secrets_map["alpha_a"],
                        payload=build_partner_a_order_upsert_payload(
                            event_id=f"ev-s14c-{tag}",
                            order_ref=f"EG-TF5-{tag}",
                            store_id="MOCK-A-STORE-101",
                            revision_seq=1,
                        ),
                        delivery_id=f"dlv-s14c-{tag}",
                    )
                    raw_tf5_id = uuid.UUID(r_tf5.json()["raw_event_id"])
                    for attempt_i in range(5):
                        claimed_tf = await claim_next_job(
                            queue_sf, worker_id=f"tf-w-{attempt_i}", allowed_job_types=("PARSE_RAW",)
                        )
                        assert claimed_tf is not None and claimed_tf.raw_event_id == raw_tf5_id
                        await record_transient_failure(
                            queue_sf,
                            job=claimed_tf,
                            reason_code="DB_TRANSIENT_ERROR",
                            backoff_schedule_seconds=(0, 0, 0, 0),
                        )
                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        tf5_row = await app_conn.fetchrow(
                            "SELECT state, reason_code, failed_attempts FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'PARSE_RAW'",
                            raw_tf5_id,
                        )
                        assert tf5_row["state"] == "NEEDS_REVIEW"
                        assert tf5_row["reason_code"] == "RETRIES_EXHAUSTED"
                        assert tf5_row["failed_attempts"] == 5

                    # --- Scenario 15 (`UD-P2-06 Option B`): Dual-path ORDER_UPSERT & SAVEPOINT rollback (cases 1..6) ---
                    ord_s15_ref = f"EG-S15-{tag}"
                    assert (
                        await send_partner_a_event(
                            client,
                            sender_id="dev-sender-alpha-a",
                            dev_secret=secrets_map["alpha_a"],
                            payload=build_partner_a_order_upsert_payload(
                                event_id=f"ev-s15-init-{tag}",
                                order_ref=ord_s15_ref,
                                store_id="MOCK-A-STORE-101",
                                revision_seq=2,
                                occurred_at="2026-12-07T13:00:00Z",
                                placed_at="2026-12-07T12:59:00Z",
                                status="KITCHEN_PREPARING",
                            ),
                            delivery_id=f"dlv-s15-init-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 15(1): DUPLICATE_IGNORED content + valid READY status -> STATUS_APPLIED (+ replay IDM-2)
                    p_s15_1 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s15-1-{tag}",
                        order_ref=ord_s15_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=2,
                        occurred_at="2026-12-07T13:05:00Z",
                        placed_at="2026-12-07T12:59:00Z",
                        status="READY_FOR_COURIER",
                    )
                    assert (
                        await send_partner_a_event(
                            client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                            payload=p_s15_1, delivery_id=f"dlv-s15-1-{tag}",
                        )
                    ).status_code == 202
                    assert (
                        await send_partner_a_event(
                            client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                            payload=p_s15_1, delivery_id=f"dlv-s15-1-replay-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 15(2): STALE_UPDATE content (rev 1 diff total) + valid OUT_FOR_DELIVERY -> STATUS_APPLIED
                    p_s15_2 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s15-2-{tag}",
                        order_ref=ord_s15_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=1,
                        occurred_at="2026-12-07T13:07:00Z",
                        placed_at="2026-12-07T12:59:00Z",
                        status="COURIER_PICKED_UP",
                    )
                    p_s15_2["order"]["totals"]["total"] = "88.000"
                    assert (
                        await send_partner_a_event(
                            client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                            payload=p_s15_2, delivery_id=f"dlv-s15-2-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 15(3): UPDATED content (rev 3) + STATUS_RECORDED_ONLY (backward KITCHEN_PREPARING) -> last_outcome='UPDATED'
                    p_s15_3 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s15-3-{tag}",
                        order_ref=ord_s15_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=3,
                        occurred_at="2026-12-07T13:08:00Z",
                        placed_at="2026-12-07T12:59:00Z",
                        status="KITCHEN_PREPARING",
                    )
                    p_s15_3["order"]["totals"]["total"] = "105.000"
                    r_s15_3 = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_s15_3, delivery_id=f"dlv-s15-3-{tag}",
                    )
                    raw_s15_3_id = uuid.UUID(r_s15_3.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 15(4): Content=NEEDS_REVIEW (FRESHNESS_TIE_CONFLICT: rev 3 diff content) + valid DELIVERED
                    # -> ROLLBACK TO SAVEPOINT: status stays OUT_FOR_DELIVERY, 0 extra revisions, CanonicalEvent preserved!
                    p_s15_4 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s15-4-{tag}",
                        order_ref=ord_s15_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=3,
                        occurred_at="2026-12-07T13:10:00Z",
                        placed_at="2026-12-07T12:59:00Z",
                        status="DELIVERED_TO_CUSTOMER",
                    )
                    p_s15_4["order"]["totals"]["total"] = "111.000"
                    r_s15_4 = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_s15_4, delivery_id=f"dlv-s15-4-{tag}",
                    )
                    raw_s15_4_id = uuid.UUID(r_s15_4.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 15(5): Content=UPDATED (rev 4) + Status=NEEDS_REVIEW (OUT_OF_ORDER_EVENT cancel with older event_time)
                    # -> ROLLBACK TO SAVEPOINT: content NOT replaced, 0 extra revisions!
                    p_s15_5 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s15-5-{tag}",
                        order_ref=ord_s15_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=4,
                        occurred_at="2026-12-07T13:02:00Z",  # older than current status_event_time 13:07!
                        placed_at="2026-12-07T12:59:00Z",
                        status="ORDER_CANCELLED",
                    )
                    p_s15_5["order"]["totals"]["total"] = "125.000"
                    r_s15_5 = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_s15_5, delivery_id=f"dlv-s15-5-{tag}",
                    )
                    raw_s15_5_id = uuid.UUID(r_s15_5.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 15(6): Content=REJECTED_CONFLICT (IMMUTABLE_FIELD_CONFLICT: branch change) + valid DELIVERED
                    # -> ROLLBACK TO SAVEPOINT: status stays OUT_FOR_DELIVERY!
                    p_s15_6 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-s15-6-{tag}",
                        order_ref=ord_s15_ref,
                        store_id="MOCK-A-STORE-102",  # immutable branch conflict
                        revision_seq=5,
                        occurred_at="2026-12-07T13:15:00Z",
                        placed_at="2026-12-07T12:59:00Z",
                        status="DELIVERED_TO_CUSTOMER",
                    )
                    r_s15_6 = await send_partner_a_event(
                        client, sender_id="dev-sender-alpha-a", dev_secret=secrets_map["alpha_a"],
                        payload=p_s15_6, delivery_id=f"dlv-s15-6-{tag}",
                    )
                    raw_s15_6_id = uuid.UUID(r_s15_6.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        s15_ord = await app_conn.fetchrow(
                            "SELECT id, status, total_amount FROM public.orders WHERE external_order_id = $1",
                            ord_s15_ref,
                        )
                        assert s15_ord["status"] == "OUT_FOR_DELIVERY"
                        assert s15_ord["total_amount"] == Decimal("105.000")
                        s15_revs = await app_conn.fetchval(
                            "SELECT COUNT(*)::int FROM public.order_content_revisions WHERE order_id = $1",
                            s15_ord["id"],
                        )
                        assert s15_revs == 1  # Only from 15(3); 15(4), 15(5), 15(6) all rolled back!
                        j3_out = await app_conn.fetchval(
                            "SELECT last_outcome FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_s15_3_id,
                        )
                        assert j3_out == "UPDATED"
                        for rid_chk, exp_st, exp_rc in (
                            (raw_s15_4_id, "NEEDS_REVIEW", "FRESHNESS_TIE_CONFLICT"),
                            (raw_s15_5_id, "NEEDS_REVIEW", "OUT_OF_ORDER_EVENT"),
                            (raw_s15_6_id, "REJECTED", "IMMUTABLE_FIELD_CONFLICT"),
                        ):
                            jr = await app_conn.fetchrow(
                                "SELECT state, reason_code, canonical_event IS NOT NULL AS has_ce "
                                "FROM public.processing_jobs WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                                rid_chk,
                            )
                            assert jr["state"] == exp_st and jr["reason_code"] == exp_rc
                            if exp_st == "NEEDS_REVIEW":
                                assert jr["has_ce"] is True

                    # --- Scenario 16 (`UD-P2-07 Option A`): Full Freshness Token decision tree ---
                    ord_s16_ref = f"EG-S16-B-{tag}"
                    # 16(1): Create new order WITHOUT freshness token -> CREATED
                    assert (
                        await send_partner_b_event(
                            client,
                            sender_id="dev-sender-alpha-b",
                            dev_secret=secrets_map["alpha_b"],
                            payload=build_partner_b_ticket_upsert_payload(
                                ticket_no=ord_s16_ref,
                                vendor_outlet_code="MOCK-B-OUTLET-202",
                                notice_id=f"ntc-s16-1-{tag}",
                                state_code="10_NEW",
                                created_local_time="2026-12-07T16:00:00",
                                last_modified_local_time=None,
                            ),
                            delivery_id=f"dlv-s16-1-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 16(2): Identical content without token + valid status `30_COOKING` -> DUPLICATE_IGNORED + STATUS_APPLIED
                    assert (
                        await send_partner_b_event(
                            client,
                            sender_id="dev-sender-alpha-b",
                            dev_secret=secrets_map["alpha_b"],
                            payload=build_partner_b_ticket_upsert_payload(
                                ticket_no=ord_s16_ref,
                                vendor_outlet_code="MOCK-B-OUTLET-202",
                                notice_id=f"ntc-s16-2-{tag}",
                                state_code="30_COOKING",
                                created_local_time="2026-12-07T16:00:00",
                                last_modified_local_time=None,
                            ),
                            delivery_id=f"dlv-s16-2-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 16(3): Changed content WITHOUT token + valid status `40_PACKED`
                    # -> UD-P2-07 Option A FAIL-CLOSED: ROLLBACK TO SAVEPOINT -> NEEDS_REVIEW / MISSING_FRESHNESS_TOKEN!
                    p_s16_3 = build_partner_b_ticket_upsert_payload(
                        ticket_no=ord_s16_ref,
                        vendor_outlet_code="MOCK-B-OUTLET-202",
                        notice_id=f"ntc-s16-3-{tag}",
                        state_code="40_PACKED",
                        created_local_time="2026-12-07T16:00:00",
                        last_modified_local_time=None,
                    )
                    p_s16_3["grand_total"] = "75.000"
                    r_s16_3 = await send_partner_b_event(
                        client,
                        sender_id="dev-sender-alpha-b",
                        dev_secret=secrets_map["alpha_b"],
                        payload=p_s16_3,
                        delivery_id=f"dlv-s16-3-{tag}",
                    )
                    raw_s16_3_id = uuid.UUID(r_s16_3.json()["raw_event_id"])
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 16(4a): stored=NULL + valid incoming token with latest_snapshot_guaranteed=True -> UPDATED (+1 rev)
                    p_s16_4 = build_partner_b_ticket_upsert_payload(
                        ticket_no=ord_s16_ref,
                        vendor_outlet_code="MOCK-B-OUTLET-202",
                        notice_id=f"ntc-s16-4-{tag}",
                        state_code="40_PACKED",
                        created_local_time="2026-12-07T16:00:00",
                        last_modified_local_time="2026-12-07T16:10:00",
                    )
                    p_s16_4["grand_total"] = "75.000"
                    assert (
                        await send_partner_b_event(
                            client,
                            sender_id="dev-sender-alpha-b",
                            dev_secret=secrets_map["alpha_b"],
                            payload=p_s16_4,
                            delivery_id=f"dlv-s16-4-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    # 16(6): UPDATED_AT comparisons: `<` -> STALE_UPDATE, `==` diff -> FRESHNESS_TIE_CONFLICT, `>` -> UPDATED
                    p_s16_stale = build_partner_b_ticket_upsert_payload(
                        ticket_no=ord_s16_ref,
                        vendor_outlet_code="MOCK-B-OUTLET-202",
                        notice_id=f"ntc-s16-stale-{tag}",
                        state_code="40_PACKED",
                        created_local_time="2026-12-07T16:00:00",
                        last_modified_local_time="2026-12-07T16:05:00",  # < 16:10
                    )
                    p_s16_stale["grand_total"] = "70.000"
                    r_s16_stale = await send_partner_b_event(
                        client, sender_id="dev-sender-alpha-b", dev_secret=secrets_map["alpha_b"],
                        payload=p_s16_stale, delivery_id=f"dlv-s16-stale-{tag}",
                    )
                    raw_s16_stale_id = uuid.UUID(r_s16_stale.json()["raw_event_id"])

                    p_s16_tie = build_partner_b_ticket_upsert_payload(
                        ticket_no=ord_s16_ref,
                        vendor_outlet_code="MOCK-B-OUTLET-202",
                        notice_id=f"ntc-s16-tie-{tag}",
                        state_code="40_PACKED",
                        created_local_time="2026-12-07T16:00:00",
                        last_modified_local_time="2026-12-07T16:10:00",  # == 16:10 diff content
                    )
                    p_s16_tie["grand_total"] = "79.000"
                    r_s16_tie = await send_partner_b_event(
                        client, sender_id="dev-sender-alpha-b", dev_secret=secrets_map["alpha_b"],
                        payload=p_s16_tie, delivery_id=f"dlv-s16-tie-{tag}",
                    )
                    raw_s16_tie_id = uuid.UUID(r_s16_tie.json()["raw_event_id"])

                    p_s16_newer = build_partner_b_ticket_upsert_payload(
                        ticket_no=ord_s16_ref,
                        vendor_outlet_code="MOCK-B-OUTLET-202",
                        notice_id=f"ntc-s16-new-{tag}",
                        state_code="50_ON_WAY",
                        created_local_time="2026-12-07T16:00:00",
                        last_modified_local_time="2026-12-07T16:15:00",  # > 16:10
                    )
                    p_s16_newer["grand_total"] = "82.000"
                    assert (
                        await send_partner_b_event(
                            client, sender_id="dev-sender-alpha-b", dev_secret=secrets_map["alpha_b"],
                            payload=p_s16_newer, delivery_id=f"dlv-s16-new-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        j16_3 = await app_conn.fetchrow(
                            "SELECT state, reason_code, canonical_event IS NOT NULL AS has_ce "
                            "FROM public.processing_jobs WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_s16_3_id,
                        )
                        assert j16_3["state"] == "NEEDS_REVIEW"
                        assert j16_3["reason_code"] == "MISSING_FRESHNESS_TOKEN"
                        assert j16_3["has_ce"] is True

                        j16_stale = await app_conn.fetchrow(
                            "SELECT state, last_outcome FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_s16_stale_id,
                        )
                        assert j16_stale["state"] == "SUCCEEDED"

                        j16_tie = await app_conn.fetchrow(
                            "SELECT state, reason_code FROM public.processing_jobs "
                            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                            raw_s16_tie_id,
                        )
                        assert j16_tie["state"] == "NEEDS_REVIEW" and j16_tie["reason_code"] == "FRESHNESS_TIE_CONFLICT"

                        o16 = await app_conn.fetchrow(
                            "SELECT id, status, total_amount, source_updated_at FROM public.orders "
                            "WHERE external_order_id = $1",
                            ord_s16_ref,
                        )
                        assert o16["status"] == "OUT_FOR_DELIVERY"
                        assert o16["total_amount"] == Decimal("82.000")
                        assert o16["source_updated_at"] == datetime(2026, 12, 7, 13, 15, 0, tzinfo=timezone.utc)
                        r16_cnt = await app_conn.fetchval(
                            "SELECT COUNT(*)::int FROM public.order_content_revisions WHERE order_id = $1",
                            o16["id"],
                        )
                        assert r16_cnt == 2  # rev 1 from 16(4a) + rev 2 from 16(6 >)

                    # 16(4b): stored=NULL + valid incoming token with latest_snapshot_guaranteed=False
                    # -> NEEDS_REVIEW / UNSAFE_SNAPSHOT_REPLACEMENT + 16(5) FRESHNESS_MODE_MISMATCH
                    lsg_false_code = f"eg_lsgf_{tag}"
                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
                        )
                        lsgf_pid = await app_conn.fetchval(
                            "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
                            "VALUES ($1, $2, 'mock_partner_b', true) RETURNING id",
                            f"LSG False Partner {tag}",
                            lsg_false_code,
                        )
                        await app_conn.execute(
                            "INSERT INTO public.source_status_mapping_versions (source_id, mapping_version, notes) "
                            "VALUES ($1, 1, 's16 lsg false')",
                            lsgf_pid,
                        )
                        for raw_s, can_s in (
                            ("10_NEW", "NEW"),
                            ("30_COOKING", "PREPARING"),
                            ("40_PACKED", "READY"),
                        ):
                            await app_conn.execute(
                                "INSERT INTO public.source_status_mapping_entries "
                                "(source_id, mapping_version, source_status_raw, canonical_status) "
                                "VALUES ($1, 1, $2, $3)",
                                lsgf_pid,
                                raw_s,
                                can_s,
                            )
                        await app_conn.execute(
                            "INSERT INTO public.source_configs (source_id, active_mapping_version, freshness_mode, "
                            "require_freshness_token, latest_snapshot_guaranteed, declared_timezone) "
                            "VALUES ($1, 1, 'UPDATED_AT', false, false, 'Asia/Riyadh')",
                            lsgf_pid,
                        )
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
                        )
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        lsgf_iid = await app_conn.fetchval(
                            "INSERT INTO public.integrations (tenant_id, source_id, is_active) "
                            "VALUES ($1, $2, true) RETURNING id",
                            fixtures.tenant_alpha_id,
                            lsgf_pid,
                        )
                        lsgf_store = f"LSGF-STORE-{tag}"
                        await app_conn.execute(
                            "INSERT INTO public.branch_partner_mappings "
                            "(tenant_id, branch_id, integration_id, external_store_id, is_active) "
                            "VALUES ($1, $2, $3, $4, true)",
                            fixtures.tenant_alpha_id,
                            fixtures.branch_alpha_main_id,
                            lsgf_iid,
                            lsgf_store,
                        )

                    lsgf_oid = f"EG-S16-LSGF-{tag}"
                    base_item = {
                        "line_no": 1,
                        "external_item_id": "SKU-LSGF-1",
                        "item_name": "Wrap",
                        "item_description": "Flatbread wrap",
                        "unit_price": "25.000",
                        "quantity": 2,
                        "line_total": "50.000",
                        "options": None,
                    }
                    # Create with stored_token = NULL via real roles (ordura_app -> ordura_worker_queue -> ordura_worker_parse)
                    await _live_enqueue_synthetic_apply_event_via_real_roles(
                        app_conn,
                        queue_sf,
                        parse_sf,
                        tenant_id=fixtures.tenant_alpha_id,
                        source_id=lsgf_pid,
                        integration_id=lsgf_iid,
                        adapter_name="mock_partner_b",
                        canonical_event_dict={
                            "kind": "ORDER_UPSERT",
                            "source_code": lsg_false_code,
                            "external_store_id": lsgf_store,
                            "external_order_id": lsgf_oid,
                            "external_event_id": f"ev-lsgf-1-{tag}",
                            "event_time": {"raw_value": "2026-12-07T16:00:00", "has_explicit_offset": False},
                            "placed_at": {"raw_value": "2026-12-07T16:00:00", "has_explicit_offset": False},
                            "source_status_raw": "10_NEW",
                            "currency": "SAR",
                            "total_amount": "50.000",
                            "subtotal_amount": "50.000",
                            "discount_total": "0.000",
                            "delivery_fee": "0.000",
                            "tax_total": "0.000",
                            "items": [base_item],
                        },
                        signature_seed=f"lsgf-{tag}-create",
                    )
                    await _live_drain_all_queued_jobs(
                        queue_sf, hb_engine, parse_sf, apply_sf, allowed_job_types=("APPLY_EVENT",)
                    )

                    # 16(4b): stored=NULL + valid source_updated_at + latest_snapshot_guaranteed=False -> UNSAFE_SNAPSHOT_REPLACEMENT
                    j_unsafe_id = await _live_enqueue_synthetic_apply_event_via_real_roles(
                        app_conn,
                        queue_sf,
                        parse_sf,
                        tenant_id=fixtures.tenant_alpha_id,
                        source_id=lsgf_pid,
                        integration_id=lsgf_iid,
                        adapter_name="mock_partner_b",
                        canonical_event_dict={
                            "kind": "ORDER_UPSERT",
                            "source_code": lsg_false_code,
                            "external_store_id": lsgf_store,
                            "external_order_id": lsgf_oid,
                            "external_event_id": f"ev-lsgf-2-{tag}",
                            "event_time": {"raw_value": "2026-12-07T16:05:00", "has_explicit_offset": False},
                            "placed_at": {"raw_value": "2026-12-07T16:00:00", "has_explicit_offset": False},
                            "source_updated_at": {"raw_value": "2026-12-07T16:05:00", "has_explicit_offset": False},
                            "source_status_raw": "30_COOKING",
                            "currency": "SAR",
                            "total_amount": "60.000",
                            "subtotal_amount": "60.000",
                            "discount_total": "0.000",
                            "delivery_fee": "0.000",
                            "tax_total": "0.000",
                            "items": [{**base_item, "unit_price": "30.000", "line_total": "60.000"}],
                        },
                        signature_seed=f"lsgf-{tag}-unsafe",
                    )
                    # 16(5): source_version supplied on UPDATED_AT source -> FRESHNESS_MODE_MISMATCH
                    j_mismatch_id = await _live_enqueue_synthetic_apply_event_via_real_roles(
                        app_conn,
                        queue_sf,
                        parse_sf,
                        tenant_id=fixtures.tenant_alpha_id,
                        source_id=lsgf_pid,
                        integration_id=lsgf_iid,
                        adapter_name="mock_partner_b",
                        canonical_event_dict={
                            "kind": "ORDER_UPSERT",
                            "source_code": lsg_false_code,
                            "external_store_id": lsgf_store,
                            "external_order_id": lsgf_oid,
                            "external_event_id": f"ev-lsgf-3-{tag}",
                            "event_time": {"raw_value": "2026-12-07T16:06:00", "has_explicit_offset": False},
                            "placed_at": {"raw_value": "2026-12-07T16:00:00", "has_explicit_offset": False},
                            "source_version": 2,
                            "source_status_raw": "40_PACKED",
                            "currency": "SAR",
                            "total_amount": "65.000",
                            "subtotal_amount": "65.000",
                            "discount_total": "0.000",
                            "delivery_fee": "0.000",
                            "tax_total": "0.000",
                            "items": [{**base_item, "unit_price": "32.500", "line_total": "65.000"}],
                        },
                        signature_seed=f"lsgf-{tag}-mismatch",
                    )
                    await _live_drain_all_queued_jobs(
                        queue_sf, hb_engine, parse_sf, apply_sf, allowed_job_types=("APPLY_EVENT",)
                    )

                    async with app_conn.transaction():
                        await app_conn.execute(
                            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                            str(fixtures.tenant_alpha_id),
                        )
                        j_unsafe = await app_conn.fetchrow(
                            "SELECT state, reason_code FROM public.processing_jobs WHERE id = $1", j_unsafe_id
                        )
                        assert j_unsafe["state"] == "NEEDS_REVIEW" and j_unsafe["reason_code"] == "UNSAFE_SNAPSHOT_REPLACEMENT"
                        j_mm = await app_conn.fetchrow(
                            "SELECT state, reason_code FROM public.processing_jobs WHERE id = $1", j_mismatch_id
                        )
                        assert j_mm["state"] == "NEEDS_REVIEW" and j_mm["reason_code"] == "FRESHNESS_MODE_MISMATCH"
                        # Both rolled back SAVEPOINT -> order stayed NEW & 50.000!
                        lsgf_ord = await app_conn.fetchrow(
                            "SELECT status, total_amount FROM public.orders WHERE external_order_id = $1",
                            lsgf_oid,
                        )
                        assert lsgf_ord["status"] == "NEW" and lsgf_ord["total_amount"] == Decimal("50.000")
            finally:
                app.dependency_overrides.clear()

            await _live_assert_invariants_zero(
                app_conn, queue_sf, (fixtures.tenant_alpha_id, fixtures.tenant_beta_id)
            )
    finally:
        app.dependency_overrides.clear()
        await app_conn.close()


async def _live_capture_revision_tables_snapshot(
    conn: asyncpg.Connection,
    tenant_ids: tuple[uuid.UUID, ...],
) -> tuple[int, int, str]:
    """
    Captures a deterministic per-tenant row-level snapshot and SHA-256 fingerprint across all
    columns of `order_content_revisions` (17 cols) and `order_content_revision_items` (12 cols)
    under strict single-tenant `ordura_app` RLS (`is_platform_admin='false'`).
    """
    all_rev_rows: list[dict[str, Any]] = []
    all_item_rows: list[dict[str, Any]] = []
    for tid in sorted(tenant_ids):
        async with conn.transaction():
            await conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(tid),
            )
            rev_rows = await conn.fetch(
                """
                SELECT
                    id::text, tenant_id::text, order_id::text, revision_no,
                    currency::text, total_amount::text, subtotal_amount::text,
                    discount_total::text, delivery_fee::text, tax_total::text,
                    content_hash::text, content_hash_version, source_version,
                    source_updated_at::text, raw_event_id::text, job_id::text,
                    replaced_at::text
                FROM public.order_content_revisions
                ORDER BY id ASC
                """
            )
            item_rows = await conn.fetch(
                """
                SELECT
                    id::text, tenant_id::text, revision_id::text, line_no,
                    external_item_id, item_name, item_description,
                    unit_price::text, quantity, line_total::text,
                    options::text, menu_item_id::text
                FROM public.order_content_revision_items
                ORDER BY id ASC
                """
            )
            all_rev_rows.extend(dict(r) for r in rev_rows)
            all_item_rows.extend(dict(r) for r in item_rows)
    payload = {
        "order_content_revisions": all_rev_rows,
        "order_content_revision_items": all_item_rows,
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return len(all_rev_rows), len(all_item_rows), digest


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice6_exit_gate_scenario_14d_fail_closed_downgrade_004_under_migrator():
    """
    Isolated Phase 2 Exit Gate Scenario 14(d) (`S6-D6`):
    - Verifies live `ordura_migrator` session/current role identity, schema ownership, `FORCE RLS`,
      and `REV_004` (`9c0d1e2f3a04`) BEFORE attempting downgrade.
    - Populates real `order_content_revisions` & `order_content_revision_items` via the real
      Intake -> PARSE_RAW -> APPLY_EVENT pipeline under least-privilege runtime roles.
    - Captures a deterministic full-row SHA-256 snapshot of both revision tables BEFORE downgrade.
    - Runs real `alembic downgrade 8b9c0d1e2f03` under `ALEMBIC_DATABASE_URL` (`ordura_migrator`)
      with `FORCE RLS` active.
    - Proves fail-closed populated-data rejection (NOT merely `returncode != 0`):
      1. Alembic exits non-zero AND emits the exact `FAIL-CLOSED 004 DOWNGRADE GUARD:` populated
         revision table refusal message (never an unrelated error or `F-09` role mismatch).
      2. `alembic_version` remains `9c0d1e2f3a04` (`REV_004`).
      3. Full-row SHA-256 snapshot and row counts of both revision tables are 100% unchanged.
      4. ZERO temporary downgrade inspection policies remain in `pg_policies`, and `FORCE RLS`
         remains enabled on both revision tables.
      5. `I1..I7 == 0` and `I10 == 0` remain intact.
    """
    alembic_url = require_test_alembic_database_url()
    app_url = require_test_app_database_url()
    fixtures, intake_svc, _pw, secrets_map = await _live_seed_and_build_intake(app_url)
    tag = uuid.uuid4().hex[:8]
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))
    mig_conn = await asyncpg.connect(_to_asyncpg_dsn(alembic_url))

    try:
        # 0. Pre-Downgrade Gate: verify live `ordura_migrator` identity, schema owner, FORCE RLS, and REV_004
        mig_ident = await mig_conn.fetchrow(
            """
            SELECT
                session_user::text AS session_role,
                current_user::text AS current_role,
                sr.rolsuper AS session_super,
                sr.rolbypassrls AS session_bypassrls,
                cr.rolsuper AS current_super,
                cr.rolbypassrls AS current_bypassrls,
                pg_catalog.pg_get_userbyid(n.nspowner)::text AS public_owner
            FROM pg_catalog.pg_roles sr
            JOIN pg_catalog.pg_roles cr ON cr.rolname = current_user
            JOIN pg_catalog.pg_namespace n ON n.nspname = 'public'
            WHERE sr.rolname = session_user
            """
        )
        assert mig_ident is not None
        assert mig_ident["session_role"] == "ordura_migrator"
        assert mig_ident["current_role"] == "ordura_migrator"
        assert mig_ident["session_super"] is False
        assert mig_ident["session_bypassrls"] is False
        assert mig_ident["current_super"] is False
        assert mig_ident["current_bypassrls"] is False
        assert mig_ident["public_owner"] == "ordura_migrator"

        rev_before = await mig_conn.fetchval(
            "SELECT version_num FROM public.alembic_version LIMIT 1"
        )
        assert rev_before == "9c0d1e2f3a04", f"Expected REV_004 before downgrade, got {rev_before!r}"

        rls_before = await mig_conn.fetch(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname IN ('order_content_revisions', 'order_content_revision_items')
            ORDER BY c.relname ASC
            """
        )
        assert len(rls_before) == 2
        assert all(r["relrowsecurity"] is True and r["relforcerowsecurity"] is True for r in rls_before)

        async with _live_worker_runtime_factories() as (queue_sf, hb_engine, parse_sf, apply_sf):
            # 1. Create a real revision through the real pipeline
            ord_ref = f"EG-14D-{tag}"
            app.dependency_overrides[get_intake_service] = lambda: intake_svc
            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                    assert (
                        await send_partner_a_event(
                            client,
                            sender_id="dev-sender-alpha-a",
                            dev_secret=secrets_map["alpha_a"],
                            payload=build_partner_a_order_upsert_payload(
                                event_id=f"ev-14d-v1-{tag}",
                                order_ref=ord_ref,
                                store_id="MOCK-A-STORE-101",
                                revision_seq=1,
                                status="ORDER_CREATED",
                            ),
                            delivery_id=f"dlv-14d-v1-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)

                    p_v2 = build_partner_a_order_upsert_payload(
                        event_id=f"ev-14d-v2-{tag}",
                        order_ref=ord_ref,
                        store_id="MOCK-A-STORE-101",
                        revision_seq=2,
                        status="KITCHEN_PREPARING",
                    )
                    p_v2["order"]["totals"]["total"] = "130.000"
                    assert (
                        await send_partner_a_event(
                            client,
                            sender_id="dev-sender-alpha-a",
                            dev_secret=secrets_map["alpha_a"],
                            payload=p_v2,
                            delivery_id=f"dlv-14d-v2-{tag}",
                        )
                    ).status_code == 202
                    await _live_drain_all_queued_jobs(queue_sf, hb_engine, parse_sf, apply_sf)
            finally:
                app.dependency_overrides.clear()

            # 2. Capture deterministic pre-downgrade snapshot & SHA-256 of both revision tables
            pre_revs, pre_rev_items, pre_snapshot_sha256 = await _live_capture_revision_tables_snapshot(
                app_conn, (fixtures.tenant_alpha_id, fixtures.tenant_beta_id)
            )
            assert pre_revs >= 1 and pre_rev_items >= 1

            # 3. Attempt real `alembic downgrade 8b9c0d1e2f03` under `ordura_migrator`
            alembic_env = dict(os.environ)
            alembic_env["ALEMBIC_DATABASE_URL"] = alembic_url
            proc = subprocess.run(
                [sys.executable, "-m", "alembic", "downgrade", "8b9c0d1e2f03"],
                cwd=str(REPO_ROOT),
                env=alembic_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            combined_output = f"{proc.stdout}\n{proc.stderr}"
            assert proc.returncode != 0, (
                f"FAIL-CLOSED 004 DOWNGRADE VIOLATION: expected non-zero exit when revisions exist!\n"
                f"OUTPUT:\n{combined_output}"
            )
            assert "FAIL-CLOSED 004 DOWNGRADE GUARD:" in combined_output, (
                "Alembic downgrade failed without emitting the expected "
                f"'FAIL-CLOSED 004 DOWNGRADE GUARD:' refusal!\nOUTPUT:\n{combined_output}"
            )
            assert (
                "Cannot downgrade while public.order_content_revisions contains archived data"
                in combined_output
                or "Cannot downgrade while public.order_content_revision_items contains archived data"
                in combined_output
            ), (
                "Alembic downgrade output did not report populated revision-table refusal!\n"
                f"OUTPUT:\n{combined_output}"
            )
            assert "FAIL-CLOSED 004 DOWNGRADE GUARD (F-09)" not in combined_output, (
                "Downgrade failed on F-09 role/schema check instead of populated revision guard!\n"
                f"OUTPUT:\n{combined_output}"
            )

            # 4. Verify `alembic_version` unchanged (`9c0d1e2f3a04`), FORCE RLS intact, and zero temp policies
            rev_after = await mig_conn.fetchval(
                "SELECT version_num FROM public.alembic_version LIMIT 1"
            )
            assert rev_after == "9c0d1e2f3a04"

            rls_after = await mig_conn.fetch(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND c.relname IN ('order_content_revisions', 'order_content_revision_items')
                ORDER BY c.relname ASC
                """
            )
            assert len(rls_after) == 2
            assert all(r["relrowsecurity"] is True and r["relforcerowsecurity"] is True for r in rls_after)

            temp_policies = await mig_conn.fetch(
                """
                SELECT tablename, policyname
                FROM pg_catalog.pg_policies
                WHERE schemaname = 'public'
                  AND (
                      policyname LIKE '%downgrade_inspect%'
                      OR COALESCE(qual, '') LIKE '%migration_downgrade_inspect%'
                      OR COALESCE(with_check, '') LIKE '%migration_downgrade_inspect%'
                  )
                """
            )
            assert len(temp_policies) == 0, f"Temporary downgrade policies leaked: {temp_policies}"

            # 5. Verify populated revision tables match exact pre-downgrade snapshot & SHA-256
            post_revs, post_rev_items, post_snapshot_sha256 = await _live_capture_revision_tables_snapshot(
                app_conn, (fixtures.tenant_alpha_id, fixtures.tenant_beta_id)
            )
            assert post_revs == pre_revs
            assert post_rev_items == pre_rev_items
            assert post_snapshot_sha256 == pre_snapshot_sha256

            # 6. All invariants remain 0
            await _live_assert_invariants_zero(
                app_conn, queue_sf, (fixtures.tenant_alpha_id, fixtures.tenant_beta_id)
            )
    finally:
        app.dependency_overrides.clear()
        await mig_conn.close()
        await app_conn.close()
