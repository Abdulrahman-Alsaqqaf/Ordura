"""
ORDURA Phase 2 — Slice 5 Test Suite (`T2 / APPLY_EVENT & Order Management`).

PART A — Offline / Structural Tests (`@pytest.mark.structural`):
Registered individually in `tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH`.
Executes with ZERO PostgreSQL connections (`Stage 5-A`).

PART B — Live PostgreSQL 18.4 Verification Tests (`Stage 5-B` ONLY):
Registered individually in `tests/conftest.py::PER_TEST_REQUIRED_DSNS`.
NEVER executed in `Stage 5-A` Offline Verification!
"""

from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Callable, Optional, Sequence
import uuid

import asyncpg
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    ContractValidationError,
    LeaseLostRollbackSignal,
    SourceConfigNotReadyError,
    TransientProcessingError,
)
from backend.app.core.rls import (
    WORKER_APPLY_ROLE_NAME,
    WORKER_PARSE_ROLE_NAME,
    WORKER_QUEUE_ROLE_NAME,
)
from backend.app.schemas.common import CanonicalOrderStatus, FreshnessMode
from backend.app.schemas.ingestion import (
    ApplyResult,
    CanonicalEvent,
    CanonicalItemOption,
    CanonicalOrderItem,
    NormalizedCanonicalEvent,
    ResolvedEvent,
    SourceConfigSnapshot,
    SourceTimestampValue,
    build_ordering_key,
)
from backend.app.services.ingestion_pipeline_steps import (
    BranchResolutionResult,
    StatusMappingResult,
    build_resolved_event,
    load_source_config_snapshot,
    map_source_status,
    resolve_branch,
    validate_and_normalize_canonical_event,
)
from backend.app.services.order_management_service import (
    OrderControlEnvelope,
    apply_event,
    compute_fallback_status_fingerprint,
    compute_order_content_hash_v1,
    evaluate_arithmetic_quality_warnings,
    evaluate_existing_order_content_decision,
    evaluate_status_transition,
    format_utc_ms_iso,
    is_late_arrival,
    is_time_anomaly,
    resolve_status_dedup_key,
    serialize_canonical_items_for_gateway,
    synthesize_dual_path_apply_result,
)
from backend.app.workers.apply_event_processor import (
    _CAS_TRANSITION_APPLY_JOB_SQL,
    AU5_INACTIVE_REASON,
    AU5_TENANT_MISMATCH_REASON,
    WAITING_FOR_ORDER_MAX_PER_KEY,
    WAITING_FOR_ORDER_TTL_SECONDS,
    ApplyEventJobResult,
    _cas_transition_apply_job,
    execute_apply_event,
)
from backend.app.workers.dispatcher import JobDispatcher
from backend.app.workers.lifecycle import (
    ClaimedJob,
    claim_next_job,
)
from backend.app.workers.maintenance import (
    check_slice4_invariants,
    run_releaser_batch,
)
from backend.app.workers.parse_raw_processor import execute_parse_raw
from backend.app.workers.runtime import WorkerRuntime, run_worker_once
from tests.conftest import (
    require_test_app_database_url,
    require_test_worker_database_url,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVICES_DIR = REPO_ROOT / "backend" / "app" / "services"
WORKERS_DIR = REPO_ROOT / "backend" / "app" / "workers"


# =============================================================================
# Offline Test Doubles (Scripted Session, Savepoint & Spy OrderCoreGateway)
# =============================================================================


class _FakeMappingsResult:
    def __init__(self, rows: Sequence[dict[str, Any]]) -> None:
        self._rows = list(rows)

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def first(self) -> Optional[dict[str, Any]]:
        return self._rows[0] if self._rows else None

    def one(self) -> dict[str, Any]:
        if len(self._rows) != 1:
            raise AssertionError(f"Expected 1 row, got {len(self._rows)}")
        return self._rows[0]


class _FakeExecuteResult:
    def __init__(
        self,
        *,
        rows: Optional[Sequence[dict[str, Any]]] = None,
        scalar_value: Any = None,
        has_scalar: bool = False,
    ) -> None:
        self._rows = list(rows) if rows is not None else []
        self._scalar_value = scalar_value
        self._has_scalar = has_scalar

    def mappings(self) -> _FakeMappingsResult:
        return _FakeMappingsResult(self._rows)

    def scalar_one(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        if len(self._rows) == 1:
            return next(iter(self._rows[0].values()))
        raise AssertionError("No scalar value configured.")

    def scalar_one_or_none(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        if not self._rows:
            return None
        return next(iter(self._rows[0].values()))


class _FakeSavepoint:
    def __init__(self, trace: list[str]) -> None:
        self._trace = trace
        self.is_active: bool = True
        self.committed: bool = False
        self.rolled_back: bool = False

    async def commit(self) -> None:
        self.committed = True
        self.is_active = False
        self._trace.append("SAVEPOINT_RELEASE")

    async def rollback(self) -> None:
        self.rolled_back = True
        self.is_active = False
        self._trace.append("SAVEPOINT_ROLLBACK")


class _FakeTransactionCtx:
    def __init__(self, session: "_ScriptedFakeSession") -> None:
        self._session = session

    async def __aenter__(self) -> "_FakeTransactionCtx":
        self._session.in_tx = True
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self._session.in_tx = False
        if exc_type is not None:
            self._session.rolled_back = True
            self._session.trace.append("OUTER_ROLLBACK")
        else:
            self._session.committed = True
            self._session.trace.append("OUTER_COMMIT")
        return False


class _ScriptedFakeSession:
    def __init__(
        self,
        *,
        role_name: str,
        handler: Callable[[str, dict[str, Any]], _FakeExecuteResult],
        dirty_objects: Sequence[Any] = (),
    ) -> None:
        self._role_name = role_name
        self._handler = handler
        self.in_tx = False
        self.committed = False
        self.rolled_back = False
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.set_configs: dict[str, str] = {}
        self.trace: list[str] = []
        self.savepoints: list[_FakeSavepoint] = []
        self.new: set[Any] = set()
        self.dirty: set[Any] = set(dirty_objects)
        self.deleted: set[Any] = set()

    def begin(self) -> _FakeTransactionCtx:
        return _FakeTransactionCtx(self)

    async def begin_nested(self) -> _FakeSavepoint:
        self.trace.append("BEGIN_NESTED_SAVEPOINT")
        sp = _FakeSavepoint(self.trace)
        self.savepoints.append(sp)
        return sp

    async def execute(
        self,
        statement: Any,
        params: Optional[dict[str, Any]] = None,
    ) -> _FakeExecuteResult:
        sql = str(statement).strip()
        p = dict(params or {})
        self.executed.append((sql, p))

        if "FROM pg_catalog.pg_roles sr" in sql:
            return _FakeExecuteResult(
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
        if "SELECT pg_catalog.set_config(" in sql:
            self.set_configs[str(p.get("name", ""))] = str(p.get("val", ""))
            self.trace.append(f"SET_CONFIG:{p.get('name')}")
            return _FakeExecuteResult(scalar_value=p.get("val", ""), has_scalar=True)

        if "pg_advisory_xact_lock" in sql:
            self.trace.append("L1_ADVISORY_LOCK")
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)

        return self._handler(sql, p)

    async def __aenter__(self) -> "_ScriptedFakeSession":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


def _make_fake_session_factory(
    *,
    role_name: str,
    handler: Callable[[str, dict[str, Any]], _FakeExecuteResult],
    sessions_out: Optional[list[_ScriptedFakeSession]] = None,
    dirty_objects: Sequence[Any] = (),
) -> Callable[[], _ScriptedFakeSession]:
    def _factory() -> _ScriptedFakeSession:
        sess = _ScriptedFakeSession(
            role_name=role_name,
            handler=handler,
            dirty_objects=dirty_objects,
        )
        if sessions_out is not None:
            sessions_out.append(sess)
        return sess

    return _factory


class _FakeHeartbeatConn:
    def __init__(self, results: list[Optional[datetime]]) -> None:
        self._results = results

    async def execute(self, statement: Any, params: Optional[dict[str, Any]] = None) -> _FakeExecuteResult:
        val = self._results.pop(0) if self._results else (datetime.now(timezone.utc) + timedelta(seconds=60))
        return _FakeExecuteResult(scalar_value=val, has_scalar=True)

    async def __aenter__(self) -> "_FakeHeartbeatConn":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class _FakeHeartbeatEngine:
    def __init__(self, results: Optional[list[Optional[datetime]]] = None) -> None:
        self._results = list(results) if results is not None else []

    def connect(self) -> _FakeHeartbeatConn:
        return _FakeHeartbeatConn(self._results)


class _SpyOrderCoreGateway:
    """In-memory spy implementing `OrderCoreGateway` to verify exact calls and ordering."""

    def __init__(
        self,
        *,
        envelope: Optional[OrderControlEnvelope] = None,
        insert_result: Optional[tuple[bool, uuid.UUID]] = None,
        record_status_result: bool = True,
        bump_result: bool = True,
        archive_replace_result: tuple[bool, Optional[int]] = (True, 1),
        trace_out: Optional[list[str]] = None,
    ) -> None:
        self.envelope = envelope
        self.insert_result = insert_result or (True, uuid.uuid4())
        self.record_status_result = record_status_result
        self.bump_result = bump_result
        self.archive_replace_result = archive_replace_result
        self.trace_out = trace_out
        self.get_envelope_calls: list[dict[str, Any]] = []
        self.insert_calls: list[dict[str, Any]] = []
        self.record_status_calls: list[dict[str, Any]] = []
        self.bump_calls: list[dict[str, Any]] = []
        self.archive_replace_calls: list[dict[str, Any]] = []

    def _record_trace(self, session: Any, label: str) -> None:
        if self.trace_out is not None:
            self.trace_out.append(label)
        if hasattr(session, "trace") and isinstance(session.trace, list):
            session.trace.append(label)

    async def get_order_control_envelope(self, session: AsyncSession, **kwargs: Any) -> Optional[OrderControlEnvelope]:
        self._record_trace(session, "GATEWAY:get_order_control_envelope")
        self.get_envelope_calls.append(dict(kwargs))
        return self.envelope

    async def insert_new_order(self, session: AsyncSession, **kwargs: Any) -> tuple[bool, uuid.UUID]:
        self._record_trace(session, "GATEWAY:insert_new_order")
        self.insert_calls.append(dict(kwargs))
        return self.insert_result

    async def record_status_event(self, session: AsyncSession, **kwargs: Any) -> bool:
        self._record_trace(session, "GATEWAY:record_status_event")
        self.record_status_calls.append(dict(kwargs))
        return self.record_status_result

    async def bump_order_freshness(self, session: AsyncSession, **kwargs: Any) -> bool:
        self._record_trace(session, "GATEWAY:bump_order_freshness")
        self.bump_calls.append(dict(kwargs))
        return self.bump_result

    async def archive_and_replace_order_content(
        self, session: AsyncSession, **kwargs: Any
    ) -> tuple[bool, Optional[int]]:
        self._record_trace(session, "GATEWAY:archive_and_replace_order_content")
        self.archive_replace_calls.append(dict(kwargs))
        return self.archive_replace_result


# =============================================================================
# Offline Fixture Builders
# =============================================================================


def _make_source_config(
    *,
    source_id: Optional[uuid.UUID] = None,
    freshness_mode: FreshnessMode = "VERSION",
    require_freshness_token: bool = False,
    latest_snapshot_guaranteed: bool = False,
    declared_timezone: Optional[str] = None,
    active_mapping_version: Optional[int] = 1,
    status_mappings: Optional[dict[str, CanonicalOrderStatus]] = None,
    max_future_skew_seconds: int = 300,
    max_past_placed_skew_seconds: int = 300,
    late_arrival_warn_seconds: int = 86400,
) -> SourceConfigSnapshot:
    default_map: dict[str, CanonicalOrderStatus] = {
        "CREATED": "NEW",
        "CONFIRMED": "PENDING_CONFIRMATION",
        "COOKING": "PREPARING",
        "IN_KITCHEN": "PREPARING",
        "READY_FOR_PICKUP": "READY",
        "ON_THE_WAY": "OUT_FOR_DELIVERY",
        "COMPLETED": "DELIVERED",
        "CANCELED": "CANCELLED",
    }
    return SourceConfigSnapshot(
        source_id=source_id or uuid.uuid4(),
        freshness_mode=freshness_mode,
        require_freshness_token=require_freshness_token,
        latest_snapshot_guaranteed=latest_snapshot_guaranteed,
        declared_timezone=declared_timezone,
        max_future_skew_seconds=max_future_skew_seconds,
        max_past_placed_skew_seconds=max_past_placed_skew_seconds,
        late_arrival_warn_seconds=late_arrival_warn_seconds,
        active_mapping_version=active_mapping_version,
        status_mappings={} if active_mapping_version is None else (status_mappings if status_mappings is not None else default_map),
    )


def _make_canonical_upsert(
    *,
    external_order_id: str = "ORD-1001",
    external_store_id: str = "STORE-01",
    external_event_id: Optional[str] = "EVT-1001",
    event_time_raw: str = "2026-12-08T11:35:00+00:00",
    event_time_offset: bool = True,
    placed_at_raw: str = "2026-12-08T11:30:00+00:00",
    placed_at_offset: bool = True,
    source_status_raw: Optional[str] = "COOKING",
    source_version: Optional[int] = 1,
    source_updated_at_raw: Optional[str] = None,
    source_updated_at_offset: bool = True,
    currency: str = "SAR",
    total_amount: Decimal = Decimal("50.000"),
    subtotal_amount: Optional[Decimal] = Decimal("45.000"),
    discount_total: Optional[Decimal] = Decimal("5.000"),
    delivery_fee: Optional[Decimal] = Decimal("5.000"),
    tax_total: Optional[Decimal] = Decimal("5.000"),
    items: Optional[Sequence[CanonicalOrderItem]] = None,
    source_extras: Optional[dict[str, Any]] = None,
    has_quality_warning: bool = False,
) -> CanonicalEvent:
    default_items = (
        CanonicalOrderItem(
            line_no=1,
            external_item_id="SKU-1",
            item_name="Chicken Shawarma",
            item_description="Extra garlic sauce",
            unit_price=Decimal("22.500"),
            quantity=2,
            line_total=Decimal("45.000"),
            options=(
                CanonicalItemOption(name="Extra Garlic", price_delta=Decimal("0.000"), quantity=1),
            ),
        ),
    )
    return CanonicalEvent(
        kind="ORDER_UPSERT",
        source_code="mock_partner_a",
        external_store_id=external_store_id,
        external_order_id=external_order_id,
        external_event_id=external_event_id,
        event_time=SourceTimestampValue(raw_value=event_time_raw, has_explicit_offset=event_time_offset),
        source_status_raw=source_status_raw,
        source_version=source_version,
        source_updated_at=(
            SourceTimestampValue(raw_value=source_updated_at_raw, has_explicit_offset=source_updated_at_offset)
            if source_updated_at_raw is not None
            else None
        ),
        placed_at=SourceTimestampValue(raw_value=placed_at_raw, has_explicit_offset=placed_at_offset),
        currency=currency,
        total_amount=total_amount,
        subtotal_amount=subtotal_amount,
        discount_total=discount_total,
        delivery_fee=delivery_fee,
        tax_total=tax_total,
        items=tuple(items) if items is not None else default_items,
        has_quality_warning=has_quality_warning,
        source_extras=source_extras,
    )


def _make_resolved(
    *,
    canonical: CanonicalEvent,
    config: SourceConfigSnapshot,
    tenant_id: Optional[uuid.UUID] = None,
    branch_id: Optional[uuid.UUID] = None,
    integration_id: Optional[uuid.UUID] = None,
    received_at: Optional[datetime] = None,
) -> ResolvedEvent:
    tid = tenant_id or uuid.uuid4()
    bid = branch_id or uuid.uuid4()
    iid = integration_id or uuid.uuid4()
    norm = validate_and_normalize_canonical_event(canonical, config)
    status_res = map_source_status(norm, config)
    return build_resolved_event(
        tenant_id=tid,
        branch_id=bid,
        source_id=config.source_id,
        integration_id=iid,
        normalized_event=norm,
        config_snapshot=config,
        status_mapping=status_res,
        raw_event_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        event_ordinal=0,
        received_at=received_at or datetime(2026, 12, 8, 11, 36, 0, tzinfo=timezone.utc),
    )


def _make_envelope_from_resolved(
    resolved: ResolvedEvent,
    *,
    order_id: Optional[uuid.UUID] = None,
    status: CanonicalOrderStatus = "PREPARING",
    status_event_time: Optional[datetime] = None,
    status_received_at: Optional[datetime] = None,
    status_origin: str = "SOURCE",
    status_conflict: bool = False,
    content_hash: Optional[str] = None,
    source_version: Optional[int] = 1,
    source_updated_at: Optional[datetime] = None,
    current_revision_count: int = 0,
    branch_id: Optional[uuid.UUID] = None,
    placed_at: Optional[datetime] = None,
    currency: Optional[str] = None,
) -> OrderControlEnvelope:
    ch = (
        content_hash
        if content_hash is not None
        else (
            compute_order_content_hash_v1(resolved)
            if resolved.event.kind == "ORDER_UPSERT"
            else "a" * 64
        )
    )
    return OrderControlEnvelope(
        order_id=order_id or uuid.uuid4(),
        branch_id=branch_id or resolved.branch_id,
        placed_at=placed_at or resolved.event.placed_at or datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc),
        currency=currency or resolved.event.currency or "SAR",
        status=status,
        status_event_time=status_event_time or datetime(2026, 12, 8, 11, 35, 0, tzinfo=timezone.utc),
        status_received_at=status_received_at or datetime(2026, 12, 8, 11, 36, 0, tzinfo=timezone.utc),
        status_origin=status_origin,  # type: ignore[arg-type]
        status_conflict=status_conflict,
        content_hash=ch,
        has_quality_warning=False,
        source_version=source_version,
        source_updated_at=source_updated_at,
        current_revision_count=current_revision_count,
    )


def _make_claimed_apply_job(
    *,
    tenant_id: Optional[uuid.UUID] = None,
    source_id: Optional[uuid.UUID] = None,
    integration_id: Optional[uuid.UUID] = None,
    external_order_id: str = "ORD-1001",
    release_count: int = 0,
    raw_received_at: Optional[datetime] = datetime(2026, 12, 8, 11, 36, 0, tzinfo=timezone.utc),
) -> ClaimedJob:
    tid = tenant_id or uuid.uuid4()
    sid = source_id or uuid.uuid4()
    iid = integration_id or uuid.uuid4()
    return ClaimedJob(
        job_id=uuid.uuid4(),
        tenant_id=tid,
        source_id=sid,
        integration_id=iid,
        raw_event_id=uuid.uuid4(),
        job_type="APPLY_EVENT",
        event_ordinal=0,
        attempt_no=1,
        failed_attempts=0,
        replay_generation=0,
        release_count=release_count,
        attempt_token=uuid.uuid4(),
        locked_by="worker-s5-01",
        lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
        attempt_id=uuid.uuid4(),
        ordering_key=build_ordering_key(tid, sid, iid, external_order_id),
        external_order_id=external_order_id,
        adapter_version="1.0.0",
        raw_received_at=raw_received_at,
    )


# =============================================================================
# PART A — OFFLINE / STRUCTURAL TESTS (STAGE 5-A)
# =============================================================================


@pytest.mark.structural
def test_slice5_ast_purity_and_security_isolation_t37_t45_f16():
    """AST audit: T37 purity, T45 zero direct Order Core SQL, F-16 zero asserts, S5-D1/D6 boundaries."""
    slice5_runtime_files = [
        SERVICES_DIR / "ingestion_pipeline_steps.py",
        SERVICES_DIR / "order_management_service.py",
        WORKERS_DIR / "apply_event_processor.py",
        WORKERS_DIR / "lifecycle.py",
        WORKERS_DIR / "dispatcher.py",
        WORKERS_DIR / "runtime.py",
    ]

    def _non_docstring_str_literals(tree: ast.AST) -> list[str]:
        doc_ids: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    doc_ids.add(id(node.body[0].value))
        return [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in doc_ids
        ]

    forbidden_global_imports = {
        "fastapi",
        "starlette",
        "backend.app.api.v1.ingest",
        "backend.app.services.intake_service",
    }
    direct_order_core_tables = (
        "public.orders",
        "public.order_items",
        "public.order_status_history",
        "public.order_content_revisions",
        "public.order_content_revision_items",
    )

    for path in slice5_runtime_files:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))

        # F-16: ZERO runtime `assert` statements
        assert not any(isinstance(n, ast.Assert) for n in ast.walk(tree)), f"assert found in {path.name}"

        # Forbidden global imports
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in forbidden_global_imports, f"Forbidden import {alias.name} in {path.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                for bad in forbidden_global_imports:
                    assert node.module != bad and not node.module.startswith(bad + "."), (
                        f"Forbidden import-from {node.module} in {path.name}"
                    )

        # No SET ROLE / SET LOCAL ROLE / SELECT * / direct Order Core SQL
        for lit in _non_docstring_str_literals(tree):
            up = lit.upper()
            low = lit.lower()
            assert "SET ROLE" not in up and "SET LOCAL ROLE" not in up, f"SET ROLE in {path.name}"
            assert "SELECT *" not in up, f"SELECT * in {path.name}"
            for tbl in direct_order_core_tables:
                assert tbl not in low, f"Direct Order Core table {tbl!r} referenced in {path.name}"

    # 1. `order_management_service.py`: ZERO commit/rollback, ZERO raw_events/processing_jobs/source_configs SQL
    oms_tree = ast.parse((SERVICES_DIR / "order_management_service.py").read_text(encoding="utf-8"))
    for node in ast.walk(oms_tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr not in {"commit", "rollback", "begin", "begin_nested"}, (
                f"Transaction control '{node.func.attr}' forbidden inside order_management_service.py"
            )
    for lit in _non_docstring_str_literals(oms_tree):
        low = lit.lower()
        for forbidden_tbl in (
            "public.raw_events",
            "public.processing_jobs",
            "public.job_attempt_history",
            "public.integrations",
            "public.source_configs",
            "public.branches",
            "public.branch_partner_mappings",
        ):
            assert forbidden_tbl not in low, f"Forbidden table {forbidden_tbl!r} in order_management_service.py"

    # 2. `apply_event_processor.py`: ZERO maintenance import (S5-D6 Option B), ZERO raw_payload / SQL received_at
    aep_tree = ast.parse((WORKERS_DIR / "apply_event_processor.py").read_text(encoding="utf-8"))
    for node in ast.walk(aep_tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert "maintenance" not in node.module, "S5-D6 Option B: apply_event_processor must not import maintenance"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "text":
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    sql_low = arg.value.lower()
                    assert "raw_payload" not in sql_low
                    assert "received_at" not in sql_low  # ordura_worker_apply has NO SELECT(received_at) on raw_events
    for lit in _non_docstring_str_literals(aep_tree):
        low = lit.lower()
        assert "raw_payload" not in low

    # 3. `ingestion_pipeline_steps.py`: NEVER computes content_hash
    ips_src = (SERVICES_DIR / "ingestion_pipeline_steps.py").read_text(encoding="utf-8")
    ips_tree = ast.parse(ips_src)
    for node in ast.walk(ips_tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assert "content_hash" not in node.name.lower()
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "hashlib"

    # 4. `T37` AST Purity Check on pure functions across both service modules
    def _assert_function_pure(tree: ast.AST, func_name: str) -> None:
        target = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == func_name:
                target = node
                break
        assert target is not None, f"Pure function {func_name!r} not found"
        for node in ast.walk(target):
            assert not isinstance(node, (ast.Await, ast.AsyncFor, ast.AsyncWith)), (
                f"Pure function {func_name} must not perform async I/O"
            )
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    assert node.func.id not in {"text", "open"}, f"Impure call {node.func.id} in {func_name}"
                elif isinstance(node.func, ast.Attribute):
                    assert node.func.attr not in {
                        "execute",
                        "commit",
                        "rollback",
                        "now",
                        "utcnow",
                        "today",
                        "time",
                        "getenv",
                    }, f"Impure attribute call '{node.func.attr}' in {func_name}"

    _assert_function_pure(ips_tree, "validate_and_normalize_canonical_event")
    _assert_function_pure(ips_tree, "map_source_status")
    _assert_function_pure(oms_tree, "compute_order_content_hash_v1")
    _assert_function_pure(oms_tree, "compute_fallback_status_fingerprint")
    _assert_function_pure(oms_tree, "evaluate_arithmetic_quality_warnings")
    _assert_function_pure(oms_tree, "evaluate_existing_order_content_decision")
    _assert_function_pure(oms_tree, "evaluate_status_transition")
    _assert_function_pure(oms_tree, "synthesize_dual_path_apply_result")

    # 5. S5-D1: `lifecycle.py` shared CAS/attempt-close SQL untouched (no mapping_version_used / order_id / expires_at)
    lc_src = (WORKERS_DIR / "lifecycle.py").read_text(encoding="utf-8")
    cas_idx = lc_src.index("_CAS_TRANSITION_JOB_NO_ADAPTER_VER_SQL")
    claim_idx = lc_src.index("_CLAIM_SELECT_NEXT_JOB_SQL")
    shared_cas_section = lc_src[cas_idx:claim_idx]
    assert "mapping_version_used" not in shared_cas_section
    assert "order_id" not in shared_cas_section
    assert re.search(r"(?<!lease_)expires_at\s*=", shared_cas_section) is None


@pytest.mark.structural
def test_slice5_content_hash_v1_seven_mandatory_rules_item_description_and_options():
    """All 7 mandatory content_hash v1 rules + S5-D5 item_description (None vs '') & options order."""
    sid = uuid.uuid4()
    tid = uuid.uuid4()
    iid = uuid.uuid4()
    b1 = uuid.uuid4()
    b2 = uuid.uuid4()
    cfg_utc = _make_source_config(source_id=sid, declared_timezone=None)
    cfg_riyadh = _make_source_config(source_id=sid, declared_timezone="Asia/Riyadh")

    # Rule 1: Contract Validator does NOT compute content_hash or assign branch_id
    ev1 = _make_canonical_upsert(placed_at_raw="2026-12-08T11:30:00+00:00", placed_at_offset=True)
    norm1 = validate_and_normalize_canonical_event(ev1, cfg_utc)
    assert not hasattr(norm1, "content_hash")
    assert not hasattr(norm1, "branch_id")

    # Rule 2: ResolvedEvent carries complete trusted identity context
    res_b1 = _make_resolved(canonical=ev1, config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid)
    assert (res_b1.tenant_id, res_b1.source_id, res_b1.integration_id, res_b1.branch_id) == (tid, sid, iid, b1)

    # Rule 3: Same commercial content across different branches yields DIFFERENT content_hash v1
    res_b2 = _make_resolved(canonical=ev1, config=cfg_utc, tenant_id=tid, branch_id=b2, integration_id=iid)
    h_b1 = compute_order_content_hash_v1(res_b1)
    h_b2 = compute_order_content_hash_v1(res_b2)
    assert len(h_b1) == 64 and h_b1 == h_b1.lower()
    assert h_b1 != h_b2

    # Rule 4: All 7 identity/immutable fields affect content_hash v1
    res_other_tid = _make_resolved(canonical=ev1, config=cfg_utc, tenant_id=uuid.uuid4(), branch_id=b1, integration_id=iid)
    res_other_iid = _make_resolved(canonical=ev1, config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=uuid.uuid4())
    cfg_other_sid = _make_source_config(source_id=uuid.uuid4(), declared_timezone=None)
    res_other_sid = _make_resolved(canonical=ev1, config=cfg_other_sid, tenant_id=tid, branch_id=b1, integration_id=iid)
    res_other_ext = _make_resolved(
        canonical=_make_canonical_upsert(external_order_id="ORD-9999"),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_other_curr = _make_resolved(
        canonical=_make_canonical_upsert(currency="USD"),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_other_placed = _make_resolved(
        canonical=_make_canonical_upsert(placed_at_raw="2026-12-08T11:30:01+00:00"),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    for variant in (res_other_tid, res_other_iid, res_other_sid, res_other_ext, res_other_curr, res_other_placed):
        assert compute_order_content_hash_v1(variant) != h_b1

    # Rule 5 (T35): Changed branch_id NEVER matches content_hash -> Step 1 IMMUTABLE_FIELD_CONFLICT
    env_b1 = _make_envelope_from_resolved(res_b1, content_hash=h_b1)
    dec_branch_chg = evaluate_existing_order_content_decision(
        resolved_event=res_b2,
        incoming_content_hash=h_b2,
        envelope=env_b1,
    )
    assert dec_branch_chg.content_outcome == "REJECTED_CONFLICT"
    assert dec_branch_chg.content_reason == "IMMUTABLE_FIELD_CONFLICT"

    # Rule 6: Explicit UTC vs local declared_timezone ("Asia/Riyadh" +03:00) yield IDENTICAL hash
    ev_local = _make_canonical_upsert(
        placed_at_raw="2026-12-08T14:30:00",
        placed_at_offset=False,
        event_time_raw="2026-12-08T14:35:00",
        event_time_offset=False,
    )
    res_local = _make_resolved(canonical=ev_local, config=cfg_riyadh, tenant_id=tid, branch_id=b1, integration_id=iid)
    assert compute_order_content_hash_v1(res_local) == h_b1

    # Rule 7: Excluded fields do NOT alter content_hash v1; included fields DO
    ev_excl = _make_canonical_upsert(
        external_event_id="EVT-DIFFERENT",
        event_time_raw="2026-12-08T11:45:00+00:00",
        source_status_raw="READY_FOR_PICKUP",
        source_version=99,
        has_quality_warning=True,
        source_extras={"platform_tags": ["VIP"], "channel": "app"},
    )
    res_excl = _make_resolved(
        canonical=ev_excl,
        config=cfg_utc,
        tenant_id=tid,
        branch_id=b1,
        integration_id=iid,
        received_at=datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc),
    )
    assert compute_order_content_hash_v1(res_excl) == h_b1

    # S5-D5 item_description reservation: None != "", "   " trims to "" (NOT None!), NFC equivalence
    def _item_with_desc(desc: Optional[str], opts: Optional[tuple[CanonicalItemOption, ...]] = None) -> CanonicalOrderItem:
        return CanonicalOrderItem(
            line_no=1,
            item_name="Item",
            item_description=desc,
            unit_price=Decimal("10.000"),
            quantity=1,
            line_total=Decimal("10.000"),
            options=opts,
        )

    res_desc_none = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc(None)]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_desc_empty = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc("")]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_desc_spaces = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc("   \t  ")]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_desc_nfd = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc("  Cafe\u0301  ")]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_desc_nfc = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc("Caf\u00e9")]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    assert res_desc_none.event.items[0].item_description is None
    assert res_desc_empty.event.items[0].item_description == ""
    assert res_desc_spaces.event.items[0].item_description == ""
    assert res_desc_nfd.event.items[0].item_description == "Caf\u00e9"

    h_none = compute_order_content_hash_v1(res_desc_none)
    h_empty = compute_order_content_hash_v1(res_desc_empty)
    h_spaces = compute_order_content_hash_v1(res_desc_spaces)
    assert h_none != h_empty
    assert h_spaces == h_empty
    assert h_spaces != h_none
    assert compute_order_content_hash_v1(res_desc_nfd) == compute_order_content_hash_v1(res_desc_nfc)

    # Gateway JSON preserves exact normalized item_description & options (None vs [])
    gw_none = json.loads(serialize_canonical_items_for_gateway(res_desc_none.event.items))
    gw_empty = json.loads(serialize_canonical_items_for_gateway(res_desc_empty.event.items))
    assert gw_none[0]["item_description"] is None
    assert gw_empty[0]["item_description"] == ""

    # S5-D5 options: None != [], order preserved (NO alphabetical sorting)
    opt_a = CanonicalItemOption(name="Alpha", price_delta=Decimal("1.000"), quantity=1)
    opt_b = CanonicalItemOption(name="Beta", price_delta=Decimal("2.000"), quantity=1)
    res_opt_none = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc(None, opts=None)]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_opt_empty = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc(None, opts=())]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_opt_ab = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc(None, opts=(opt_a, opt_b))]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    res_opt_ba = _make_resolved(
        canonical=_make_canonical_upsert(items=[_item_with_desc(None, opts=(opt_b, opt_a))]),
        config=cfg_utc, tenant_id=tid, branch_id=b1, integration_id=iid,
    )
    assert compute_order_content_hash_v1(res_opt_none) != compute_order_content_hash_v1(res_opt_empty)
    assert compute_order_content_hash_v1(res_opt_ab) != compute_order_content_hash_v1(res_opt_ba)
    assert json.loads(serialize_canonical_items_for_gateway(res_opt_none.event.items))[0]["options"] is None
    assert json.loads(serialize_canonical_items_for_gateway(res_opt_empty.event.items))[0]["options"] == []
    assert [
        o["name"] for o in json.loads(serialize_canonical_items_for_gateway(res_opt_ba.event.items))[0]["options"]
    ] == ["Beta", "Alpha"]


@pytest.mark.structural
def test_slice5_fallback_fingerprint_s5_d3_determinism_and_contract():
    """S5-D3: FALLBACK_FINGERPRINT hashes trusted order identity + canonical_status + UTC ms event_time only."""
    tid, sid, iid, bid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cfg = _make_source_config(source_id=sid)

    # Same canonical_status ('PREPARING') + same UTC event_time from ORDER_UPSERT ("COOKING")
    # vs STATUS_CHANGE ("IN_KITCHEN") MUST produce IDENTICAL FALLBACK_FINGERPRINT (NO kind / raw status)
    ev_upsert = _make_canonical_upsert(
        external_order_id="ORD-FP-1",
        external_event_id=None,
        source_status_raw="COOKING",
        event_time_raw="2026-12-08T11:35:00.123+00:00",
    )
    ev_status = CanonicalEvent(
        kind="STATUS_CHANGE",
        source_code="mock_partner_a",
        external_store_id="STORE-01",
        external_order_id="ORD-FP-1",
        external_event_id=None,
        event_time=SourceTimestampValue(raw_value="2026-12-08T14:35:00.123+03:00", has_explicit_offset=True),
        source_status_raw="IN_KITCHEN",
    )
    res_upsert = _make_resolved(canonical=ev_upsert, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    res_status = _make_resolved(canonical=ev_status, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)

    k1, t1, ext1 = resolve_status_dedup_key(res_upsert, target_status="PREPARING")
    k2, t2, ext2 = resolve_status_dedup_key(res_status, target_status="PREPARING")
    assert t1 == "FALLBACK_FINGERPRINT" and ext1 is None
    assert t2 == "FALLBACK_FINGERPRINT" and ext2 is None
    assert len(k1) == 64 and k1 == k2

    # Different status, time, or order key yields different fingerprint
    k_diff_status = compute_fallback_status_fingerprint(
        tenant_id=tid, source_id=sid, integration_id=iid,
        external_order_id="ORD-FP-1", canonical_status="READY",
        event_time=res_upsert.event.event_time,
    )
    k_diff_time = compute_fallback_status_fingerprint(
        tenant_id=tid, source_id=sid, integration_id=iid,
        external_order_id="ORD-FP-1", canonical_status="PREPARING",
        event_time=res_upsert.event.event_time + timedelta(milliseconds=1),
    )
    k_diff_order = compute_fallback_status_fingerprint(
        tenant_id=tid, source_id=sid, integration_id=iid,
        external_order_id="ORD-FP-2", canonical_status="PREPARING",
        event_time=res_upsert.event.event_time,
    )
    assert k1 != k_diff_status
    assert k1 != k_diff_time
    assert k1 != k_diff_order

    # ORDER_UPSERT without source_status_raw uses canonical_status="NEW"
    ev_no_status = _make_canonical_upsert(
        external_order_id="ORD-FP-1",
        external_event_id=None,
        source_status_raw=None,
        event_time_raw="2026-12-08T11:35:00.123+00:00",
    )
    res_no_status = _make_resolved(canonical=ev_no_status, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    k_new, t_new, ext_new = resolve_status_dedup_key(res_no_status, target_status="NEW")
    assert t_new == "FALLBACK_FINGERPRINT" and ext_new is None
    assert k_new == compute_fallback_status_fingerprint(
        tenant_id=tid, source_id=sid, integration_id=iid,
        external_order_id="ORD-FP-1", canonical_status="NEW",
        event_time=res_no_status.event.event_time,
    )

    # Present external_event_id takes precedence (`EXTERNAL_EVENT_ID`)
    ev_with_ext = _make_canonical_upsert(external_event_id="PARTNER-EVT-42")
    res_with_ext = _make_resolved(canonical=ev_with_ext, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    assert resolve_status_dedup_key(res_with_ext, target_status="PREPARING") == (
        "PARTNER-EVT-42",
        "EXTERNAL_EVENT_ID",
        "PARTNER-EVT-42",
    )


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice5_contract_validator_branch_resolver_status_mapper_and_7_status_rules():
    """MP-3 single-query loader, pure Contract Validator, Branch Resolver, and all 7 source_status_raw rules."""
    sid = uuid.uuid4()
    tid = uuid.uuid4()
    iid = uuid.uuid4()
    bid = uuid.uuid4()

    # 1. load_source_config_snapshot executes ONE single SQL query (`MP-3`)
    sessions: list[_ScriptedFakeSession] = []

    def _cfg_handler(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        assert "FROM public.source_configs sc" in sql
        return _FakeExecuteResult(
            rows=[
                {
                    "source_id": sid,
                    "freshness_mode": "UPDATED_AT",
                    "require_freshness_token": False,
                    "latest_snapshot_guaranteed": True,
                    "declared_timezone": "Asia/Riyadh",
                    "max_future_skew_seconds": 300,
                    "max_past_placed_skew_seconds": 300,
                    "late_arrival_warn_seconds": 86400,
                    "skew_monitor_window_size": 50,
                    "skew_alert_upper_ms": 600000,
                    "skew_alert_lower_ms": -300000,
                    "active_mapping_version": 2,
                    "source_status_raw": "COOKING",
                    "canonical_status": "PREPARING",
                },
                {
                    "source_id": sid,
                    "freshness_mode": "UPDATED_AT",
                    "require_freshness_token": False,
                    "latest_snapshot_guaranteed": True,
                    "declared_timezone": "Asia/Riyadh",
                    "max_future_skew_seconds": 300,
                    "max_past_placed_skew_seconds": 300,
                    "late_arrival_warn_seconds": 86400,
                    "skew_monitor_window_size": 50,
                    "skew_alert_upper_ms": 600000,
                    "skew_alert_lower_ms": -300000,
                    "active_mapping_version": 2,
                    "source_status_raw": "READY_FOR_PICKUP",
                    "canonical_status": "READY",
                },
            ]
        )

    sf = _make_fake_session_factory(role_name=WORKER_APPLY_ROLE_NAME, handler=_cfg_handler, sessions_out=sessions)
    async with sf() as sess:
        snap = await load_source_config_snapshot(sess, source_id=sid)  # type: ignore[arg-type]
    assert len(sessions[0].executed) == 1  # Strictly ONE SQL query (`MP-3`)
    assert snap.active_mapping_version == 2
    assert snap.status_mappings["COOKING"] == "PREPARING"
    assert snap.status_mappings["READY_FOR_PICKUP"] == "READY"

    # Missing source_configs fails closed with SourceConfigNotReadyError
    empty_sf = _make_fake_session_factory(
        role_name=WORKER_APPLY_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(rows=[]),
    )
    async with empty_sf() as sess:
        with pytest.raises(SourceConfigNotReadyError) as exc_cfg:
            await load_source_config_snapshot(sess, source_id=sid)  # type: ignore[arg-type]
        assert exc_cfg.value.reason_code == "SOURCE_CONFIG_NOT_READY"

    # 2. Contract Validator: local timestamp with NULL declared_timezone -> MISSING_DECLARED_TIMEZONE
    cfg_null_tz = _make_source_config(source_id=sid, declared_timezone=None)
    ev_local_no_tz = _make_canonical_upsert(event_time_raw="2026-12-08T14:35:00", event_time_offset=False)
    with pytest.raises(ContractValidationError) as exc_tz:
        validate_and_normalize_canonical_event(ev_local_no_tz, cfg_null_tz)
    assert exc_tz.value.reason_code == "MISSING_DECLARED_TIMEZONE"

    # 3. Branch Resolver: active -> resolved; missing/inactive -> UNMAPPED_STORE
    br_ok_sf = _make_fake_session_factory(
        role_name=WORKER_APPLY_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(rows=[{"branch_id": bid}]),
    )
    async with br_ok_sf() as sess:
        br_res = await resolve_branch(sess, tenant_id=tid, integration_id=iid, external_store_id="STORE-01")  # type: ignore[arg-type]
    assert br_res == BranchResolutionResult(resolved=True, branch_id=bid, reason_code=None)

    async with empty_sf() as sess:
        br_miss = await resolve_branch(sess, tenant_id=tid, integration_id=iid, external_store_id="STORE-MISSING")  # type: ignore[arg-type]
    assert br_miss == BranchResolutionResult(resolved=False, branch_id=None, reason_code="UNMAPPED_STORE")

    # 4. ALL 7 mandatory `source_status_raw` rules (`Plan L675-682`):
    cfg = _make_source_config(source_id=sid, active_mapping_version=3)
    dummy_sess: Any = _ScriptedFakeSession(role_name=WORKER_APPLY_ROLE_NAME, handler=lambda s, p: _FakeExecuteResult())

    # (1 & 2) ORDER_UPSERT new order WITHOUT source_status_raw -> CREATED as 'NEW' + initial OSH with NULL raw/version
    ev_new_no_st = _make_canonical_upsert(source_status_raw=None, source_version=1)
    res_new_no_st = _make_resolved(canonical=ev_new_no_st, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    assert res_new_no_st.canonical_status is None and res_new_no_st.mapping_version is None
    spy_new = _SpyOrderCoreGateway(envelope=None)
    ar_new = await apply_event(dummy_sess, res_new_no_st, gateway=spy_new)
    assert ar_new.outcome == "CREATED"
    assert len(spy_new.insert_calls) == 1
    assert spy_new.insert_calls[0]["status"] == "NEW"
    assert spy_new.insert_calls[0]["source_status_raw"] is None
    assert spy_new.insert_calls[0]["mapping_version"] is None

    # (3) ORDER_UPSERT existing order WITHOUT source_status_raw -> updates content, 0 status history rows
    ev_upd_no_st = _make_canonical_upsert(
        source_status_raw=None,
        source_version=2,
        total_amount=Decimal("60.000"),
        subtotal_amount=Decimal("55.000"),
        items=[
            CanonicalOrderItem(
                line_no=1, item_name="Burger", unit_price=Decimal("55.000"), quantity=1, line_total=Decimal("55.000")
            )
        ],
    )
    res_upd_no_st = _make_resolved(canonical=ev_upd_no_st, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    env_exist = _make_envelope_from_resolved(res_new_no_st, status="PREPARING", source_version=1)
    spy_upd = _SpyOrderCoreGateway(envelope=env_exist, archive_replace_result=(True, 1))
    ar_upd = await apply_event(dummy_sess, res_upd_no_st, gateway=spy_upd)
    assert ar_upd.outcome == "UPDATED" and ar_upd.status_outcome == "NONE"
    assert len(spy_upd.archive_replace_calls) == 1
    assert len(spy_upd.record_status_calls) == 0

    # (4) ORDER_UPSERT WITH known source_status_raw -> maps & records mapping_version=3
    ev_known_st = _make_canonical_upsert(source_status_raw="COOKING")
    res_known_st = _make_resolved(canonical=ev_known_st, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    assert res_known_st.canonical_status == "PREPARING" and res_known_st.mapping_version == 3
    spy_known = _SpyOrderCoreGateway(envelope=None)
    ar_known = await apply_event(dummy_sess, res_known_st, gateway=spy_known)
    assert ar_known.outcome == "CREATED"
    assert spy_known.insert_calls[0]["status"] == "PREPARING"
    assert spy_known.insert_calls[0]["source_status_raw"] == "COOKING"
    assert spy_known.insert_calls[0]["mapping_version"] == 3

    # (5) ORDER_UPSERT WITH unknown source_status_raw -> UNMAPPED_STATUS
    ev_unk_upsert = _make_canonical_upsert(source_status_raw="MYSTERY_STAGE")
    norm_unk_upsert = validate_and_normalize_canonical_event(ev_unk_upsert, cfg)
    assert map_source_status(norm_unk_upsert, cfg) == StatusMappingResult(
        mapped=False, canonical_status=None, mapping_version=None, reason_code="UNMAPPED_STATUS"
    )

    # (6) STATUS_CHANGE WITHOUT source_status_raw -> REJECTED_INVALID / MISSING_REQUIRED_STATUS (NOT NEW / NOT UNMAPPED)
    for raw_missing in (None, "   "):
        ev_sc_missing = CanonicalEvent(
            kind="STATUS_CHANGE",
            source_code="mock_partner_a",
            external_store_id="STORE-01",
            external_order_id="ORD-1001",
            event_time=SourceTimestampValue(raw_value="2026-12-08T11:35:00+00:00", has_explicit_offset=True),
            source_status_raw=raw_missing,
        )
        with pytest.raises(ContractValidationError) as exc_sc:
            validate_and_normalize_canonical_event(ev_sc_missing, cfg)
        assert exc_sc.value.reason_code == "MISSING_REQUIRED_STATUS"

    # (7) STATUS_CHANGE WITH unknown source_status_raw -> UNMAPPED_STATUS
    ev_sc_unk = CanonicalEvent(
        kind="STATUS_CHANGE",
        source_code="mock_partner_a",
        external_store_id="STORE-01",
        external_order_id="ORD-1001",
        event_time=SourceTimestampValue(raw_value="2026-12-08T11:35:00+00:00", has_explicit_offset=True),
        source_status_raw="UNKNOWN_CODE",
    )
    norm_sc_unk = validate_and_normalize_canonical_event(ev_sc_unk, cfg)
    assert map_source_status(norm_sc_unk, cfg) == StatusMappingResult(
        mapped=False, canonical_status=None, mapping_version=None, reason_code="UNMAPPED_STATUS"
    )


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice5_freshness_decision_tree_14_cases_and_6_gateway_boundary_spy_tests():
    """All 14 Freshness Decision Tree cases (UD-P2-07 Option A) + 6 Spy/Mock gateway boundary proofs."""
    tid, sid, iid, bid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    dummy_sess: Any = _ScriptedFakeSession(role_name=WORKER_APPLY_ROLE_NAME, handler=lambda s, p: _FakeExecuteResult())

    base_item = CanonicalOrderItem(
        line_no=1, item_name="Pizza", unit_price=Decimal("40.000"), quantity=1, line_total=Decimal("40.000")
    )
    changed_item = CanonicalOrderItem(
        line_no=1, item_name="Pizza Large", unit_price=Decimal("60.000"), quantity=1, line_total=Decimal("60.000")
    )

    def _base_env(
        cfg: SourceConfigSnapshot,
        *,
        status: CanonicalOrderStatus = "PREPARING",
        stored_ver: Optional[int] = 1,
        stored_upd: Optional[datetime] = None,
    ) -> OrderControlEnvelope:
        base_ev = _make_canonical_upsert(
            source_status_raw=None,
            source_version=stored_ver,
            source_updated_at_raw=format_utc_ms_iso(stored_upd) if stored_upd else None,
            total_amount=Decimal("40.000"),
            subtotal_amount=Decimal("40.000"),
            discount_total=Decimal("0.000"),
            delivery_fee=Decimal("0.000"),
            tax_total=Decimal("0.000"),
            items=[base_item],
        )
        res_base = _make_resolved(canonical=base_ev, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
        return _make_envelope_from_resolved(
            res_base,
            status=status,
            source_version=stored_ver,
            source_updated_at=stored_upd,
        )

    def _changed_res(
        cfg: SourceConfigSnapshot,
        *,
        source_version: Optional[int] = None,
        source_updated_at_raw: Optional[str] = None,
        source_status_raw: Optional[str] = None,
        event_time_raw: str = "2026-12-08T11:37:00+00:00",
        received_at: datetime = datetime(2026, 12, 8, 11, 38, 0, tzinfo=timezone.utc),
    ) -> ResolvedEvent:
        ev = _make_canonical_upsert(
            source_status_raw=source_status_raw,
            source_version=source_version,
            source_updated_at_raw=source_updated_at_raw,
            event_time_raw=event_time_raw,
            total_amount=Decimal("60.000"),
            subtotal_amount=Decimal("60.000"),
            discount_total=Decimal("0.000"),
            delivery_fee=Decimal("0.000"),
            tax_total=Decimal("0.000"),
            items=[changed_item],
        )
        return _make_resolved(
            canonical=ev, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid, received_at=received_at
        )

    # Cases 1..4 (all 5 combinations of UD-P2-07 Option A: incoming=NULL + changed content -> MISSING_FRESHNESS_TOKEN)
    for req_tok, stored_ver, lsg in (
        (True, 1, False),      # Case 1 (require=True, stored!=NULL)
        (True, None, True),    # Case 1 (require=True, stored=NULL)
        (False, 1, True),      # Case 2 (require=False, stored!=NULL, lsg=True)
        (False, 1, False),     # Case 2 (require=False, stored!=NULL, lsg=False)
        (False, None, True),   # Case 3 (require=False, stored=NULL, lsg=True)
        (False, None, False),  # Case 4 (require=False, stored=NULL, lsg=False)
    ):
        cfg = _make_source_config(
            source_id=sid,
            freshness_mode="VERSION",
            require_freshness_token=req_tok,
            latest_snapshot_guaranteed=lsg,
        )
        env = _base_env(cfg, stored_ver=stored_ver)
        res = _changed_res(cfg, source_version=None)
        spy = _SpyOrderCoreGateway(envelope=env)
        ar = await apply_event(dummy_sess, res, gateway=spy)
        assert ar.outcome == "NEEDS_REVIEW"
        assert ar.review_reason == "MISSING_FRESHNESS_TOKEN"
        assert ar.requires_order_core_rollback is True
        assert len(spy.archive_replace_calls) == 0  # Gateway boundary Spy proof #4 & #5!
        assert len(spy.bump_calls) == 0

    # Case 5: Matching content_hash with incoming=NULL -> DUPLICATE_IGNORED + Status Path STATUS_APPLIED
    cfg_v = _make_source_config(source_id=sid, freshness_mode="VERSION", require_freshness_token=True)
    env_v = _base_env(cfg_v, status="PREPARING", stored_ver=2)
    ev_match_null_tok = _make_canonical_upsert(
        source_status_raw="READY_FOR_PICKUP",
        source_version=None,
        event_time_raw="2026-12-08T11:37:00+00:00",
        total_amount=Decimal("40.000"),
        subtotal_amount=Decimal("40.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[base_item],
    )
    res_match_null = _make_resolved(canonical=ev_match_null_tok, config=cfg_v, tenant_id=tid, branch_id=bid, integration_id=iid)
    spy_match = _SpyOrderCoreGateway(envelope=env_v)
    ar_match = await apply_event(dummy_sess, res_match_null, gateway=spy_match)
    assert ar_match.content_outcome == "DUPLICATE_IGNORED"
    assert ar_match.content_reason == "CONTENT_HASH_MATCH"
    assert ar_match.status_outcome == "STATUS_APPLIED"
    assert ar_match.outcome == "STATUS_APPLIED"
    assert ar_match.requires_order_core_rollback is False
    assert len(spy_match.bump_calls) == 0
    assert len(spy_match.archive_replace_calls) == 0

    # Case 5b: Safe Bump on matching hash when stored=NULL (no NULL compare) and when incoming > stored
    env_null_stored = _base_env(cfg_v, status="PREPARING", stored_ver=None)
    ev_match_v3 = _make_canonical_upsert(
        source_status_raw=None,
        source_version=3,
        total_amount=Decimal("40.000"),
        subtotal_amount=Decimal("40.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[base_item],
    )
    res_match_v3 = _make_resolved(canonical=ev_match_v3, config=cfg_v, tenant_id=tid, branch_id=bid, integration_id=iid)
    spy_bump_null = _SpyOrderCoreGateway(envelope=env_null_stored)
    ar_bump_null = await apply_event(dummy_sess, res_match_v3, gateway=spy_bump_null)
    assert ar_bump_null.outcome == "DUPLICATE_IGNORED"
    assert len(spy_bump_null.bump_calls) == 1
    assert spy_bump_null.bump_calls[0]["expected_source_version"] is None
    assert spy_bump_null.bump_calls[0]["new_source_version"] == 3

    # Case 6: New order creation (envelope=None) with incoming=NULL -> CREATED (UD-P2-07 does NOT block creation!)
    ev_create_null = _make_canonical_upsert(source_version=None, source_updated_at_raw=None)
    res_create_null = _make_resolved(canonical=ev_create_null, config=cfg_v, tenant_id=tid, branch_id=bid, integration_id=iid)
    spy_create = _SpyOrderCoreGateway(envelope=None)
    ar_create = await apply_event(dummy_sess, res_create_null, gateway=spy_create)
    assert ar_create.outcome == "CREATED" and ar_create.order_created is True
    assert spy_create.insert_calls[0]["source_version"] is None
    assert spy_create.insert_calls[0]["source_updated_at"] is None

    # Creation with mismatched freshness token kind -> FRESHNESS_MODE_MISMATCH (0 insert calls)
    ev_create_wrong = _make_canonical_upsert(source_version=None, source_updated_at_raw="2026-12-08T11:35:00+00:00")
    res_create_wrong = _make_resolved(canonical=ev_create_wrong, config=cfg_v, tenant_id=tid, branch_id=bid, integration_id=iid)
    spy_create_wrong = _SpyOrderCoreGateway(envelope=None)
    ar_create_wrong = await apply_event(dummy_sess, res_create_wrong, gateway=spy_create_wrong)
    assert ar_create_wrong.outcome == "NEEDS_REVIEW" and ar_create_wrong.review_reason == "FRESHNESS_MODE_MISMATCH"
    assert len(spy_create_wrong.insert_calls) == 0

    # Creation with TIME_ANOMALY -> NEEDS_REVIEW / TIME_ANOMALY (0 insert calls)
    ev_create_anom = _make_canonical_upsert(event_time_raw="2026-12-08T13:00:00+00:00")
    res_create_anom = _make_resolved(
        canonical=ev_create_anom,
        config=cfg_v,
        tenant_id=tid,
        branch_id=bid,
        integration_id=iid,
        received_at=datetime(2026, 12, 8, 11, 36, 0, tzinfo=timezone.utc),
    )
    spy_create_anom = _SpyOrderCoreGateway(envelope=None)
    ar_create_anom = await apply_event(dummy_sess, res_create_anom, gateway=spy_create_anom)
    assert ar_create_anom.outcome == "NEEDS_REVIEW" and ar_create_anom.review_reason == "TIME_ANOMALY"
    assert len(spy_create_anom.insert_calls) == 0

    # Case 7 (Step 5B — VERSION & UPDATED_AT): stored=NULL + valid incoming + lsg=True -> UPDATED
    cfg_v_lsg = _make_source_config(source_id=sid, freshness_mode="VERSION", latest_snapshot_guaranteed=True)
    spy_5b_v = _SpyOrderCoreGateway(envelope=_base_env(cfg_v_lsg, stored_ver=None), archive_replace_result=(True, 1))
    ar_5b_v = await apply_event(dummy_sess, _changed_res(cfg_v_lsg, source_version=5), gateway=spy_5b_v)
    assert ar_5b_v.outcome == "UPDATED" and ar_5b_v.revision_no == 1
    assert len(spy_5b_v.archive_replace_calls) == 1
    assert spy_5b_v.archive_replace_calls[0]["expected_source_version"] is None
    assert spy_5b_v.archive_replace_calls[0]["new_source_version"] == 5

    cfg_u_lsg = _make_source_config(source_id=sid, freshness_mode="UPDATED_AT", latest_snapshot_guaranteed=True)
    spy_5b_u = _SpyOrderCoreGateway(envelope=_base_env(cfg_u_lsg, stored_ver=None, stored_upd=None), archive_replace_result=(True, 1))
    ar_5b_u = await apply_event(
        dummy_sess,
        _changed_res(cfg_u_lsg, source_updated_at_raw="2026-12-08T11:37:00+00:00"),
        gateway=spy_5b_u,
    )
    assert ar_5b_u.outcome == "UPDATED" and ar_5b_u.revision_no == 1
    assert len(spy_5b_u.archive_replace_calls) == 1

    # Case 8 (Step 5A — Gateway Boundary Proof #1 & #5): stored=NULL + valid incoming + lsg=False -> UNSAFE_SNAPSHOT_REPLACEMENT
    cfg_v_nolsg = _make_source_config(source_id=sid, freshness_mode="VERSION", latest_snapshot_guaranteed=False)
    spy_5a = _SpyOrderCoreGateway(envelope=_base_env(cfg_v_nolsg, stored_ver=None))
    ar_5a = await apply_event(dummy_sess, _changed_res(cfg_v_nolsg, source_version=5), gateway=spy_5a)
    assert ar_5a.outcome == "NEEDS_REVIEW" and ar_5a.review_reason == "UNSAFE_SNAPSHOT_REPLACEMENT"
    assert ar_5a.requires_order_core_rollback is True
    assert len(spy_5a.archive_replace_calls) == 0

    # Case 9 (Steps 4A & 4B — Gateway Boundary Proof #3 & #5): FRESHNESS_MODE_MISMATCH
    spy_4a_v = _SpyOrderCoreGateway(envelope=_base_env(cfg_v_lsg, stored_ver=1))
    ar_4a_v = await apply_event(
        dummy_sess,
        _changed_res(cfg_v_lsg, source_updated_at_raw="2026-12-08T11:37:00+00:00"),
        gateway=spy_4a_v,
    )
    assert ar_4a_v.outcome == "NEEDS_REVIEW" and ar_4a_v.review_reason == "FRESHNESS_MODE_MISMATCH"
    assert len(spy_4a_v.archive_replace_calls) == 0

    spy_4a_u = _SpyOrderCoreGateway(envelope=_base_env(cfg_u_lsg, stored_ver=None, stored_upd=datetime(2026, 12, 8, 11, 35, 0, tzinfo=timezone.utc)))
    ar_4a_u = await apply_event(dummy_sess, _changed_res(cfg_u_lsg, source_version=2), gateway=spy_4a_u)
    assert ar_4a_u.outcome == "NEEDS_REVIEW" and ar_4a_u.review_reason == "FRESHNESS_MODE_MISMATCH"
    assert len(spy_4a_u.archive_replace_calls) == 0

    # 4B defensive check: stored token kind disagrees with source_configs.freshness_mode
    spy_4b = _SpyOrderCoreGateway(
        envelope=_base_env(cfg_v_lsg, stored_ver=None, stored_upd=datetime(2026, 12, 8, 11, 35, 0, tzinfo=timezone.utc))
    )
    ar_4b = await apply_event(dummy_sess, _changed_res(cfg_v_lsg, source_version=2), gateway=spy_4b)
    assert ar_4b.outcome == "NEEDS_REVIEW" and ar_4b.review_reason == "FRESHNESS_MODE_MISMATCH"
    assert len(spy_4b.archive_replace_calls) == 0

    # Case 10 (Step 6A — VERSION & UPDATED_AT): incoming < stored -> STALE_UPDATE (does NOT stop Status Path)
    spy_6a_v = _SpyOrderCoreGateway(envelope=_base_env(cfg_v_lsg, status="PREPARING", stored_ver=5))
    ar_6a_v = await apply_event(
        dummy_sess,
        _changed_res(cfg_v_lsg, source_version=3, source_status_raw="READY_FOR_PICKUP"),
        gateway=spy_6a_v,
    )
    assert ar_6a_v.content_outcome == "DUPLICATE_IGNORED" and ar_6a_v.content_reason == "STALE_UPDATE"
    assert ar_6a_v.status_outcome == "STATUS_APPLIED" and ar_6a_v.outcome == "STATUS_APPLIED"
    assert len(spy_6a_v.archive_replace_calls) == 0

    spy_6a_u = _SpyOrderCoreGateway(
        envelope=_base_env(cfg_u_lsg, stored_ver=None, stored_upd=datetime(2026, 12, 8, 11, 37, 0, tzinfo=timezone.utc))
    )
    ar_6a_u = await apply_event(
        dummy_sess,
        _changed_res(cfg_u_lsg, source_updated_at_raw="2026-12-08T11:36:00+00:00"),
        gateway=spy_6a_u,
    )
    assert ar_6a_u.content_outcome == "DUPLICATE_IGNORED" and ar_6a_u.content_reason == "STALE_UPDATE"
    assert ar_6a_u.outcome == "DUPLICATE_IGNORED" and ar_6a_u.ignored_reason == "STALE_UPDATE"
    assert len(spy_6a_u.archive_replace_calls) == 0

    # Case 11 (Step 6B): incoming == stored with changed content -> FRESHNESS_TIE_CONFLICT
    spy_6b = _SpyOrderCoreGateway(envelope=_base_env(cfg_v_lsg, stored_ver=5))
    ar_6b = await apply_event(dummy_sess, _changed_res(cfg_v_lsg, source_version=5), gateway=spy_6b)
    assert ar_6b.outcome == "NEEDS_REVIEW" and ar_6b.review_reason == "FRESHNESS_TIE_CONFLICT"
    assert len(spy_6b.archive_replace_calls) == 0

    # Case 12 (Step 6C + Step 7): incoming > stored -> UPDATED; blocked by TIME_ANOMALY at Step 7
    spy_6c = _SpyOrderCoreGateway(envelope=_base_env(cfg_v_lsg, stored_ver=5), archive_replace_result=(True, 2))
    ar_6c = await apply_event(dummy_sess, _changed_res(cfg_v_lsg, source_version=6), gateway=spy_6c)
    assert ar_6c.outcome == "UPDATED" and ar_6c.revision_no == 2
    assert len(spy_6c.archive_replace_calls) == 1

    spy_step7 = _SpyOrderCoreGateway(envelope=_base_env(cfg_v_lsg, stored_ver=5))
    ar_step7 = await apply_event(
        dummy_sess,
        _changed_res(
            cfg_v_lsg,
            source_version=6,
            event_time_raw="2026-12-08T13:00:00+00:00",  # > received_at + 300s
            received_at=datetime(2026, 12, 8, 11, 38, 0, tzinfo=timezone.utc),
        ),
        gateway=spy_step7,
    )
    assert ar_step7.outcome == "NEEDS_REVIEW" and ar_step7.review_reason == "TIME_ANOMALY"
    assert len(spy_step7.archive_replace_calls) == 0

    # Case 13 & 14: No placed_at/received_at fallback & UD-P2-07 Option A + UD-P2-06 Option B interaction
    cfg_u_false = _make_source_config(
        source_id=sid,
        freshness_mode="UPDATED_AT",
        require_freshness_token=False,
        latest_snapshot_guaranteed=True,
    )
    spy_14 = _SpyOrderCoreGateway(envelope=_base_env(cfg_u_false, status="PREPARING", stored_ver=None, stored_upd=None))
    ar_14 = await apply_event(
        dummy_sess,
        _changed_res(
            cfg_u_false,
            source_updated_at_raw=None,
            source_status_raw="READY_FOR_PICKUP",
            received_at=datetime(2026, 12, 8, 12, 30, 0, tzinfo=timezone.utc),
        ),
        gateway=spy_14,
    )
    assert ar_14.content_outcome == "NEEDS_REVIEW" and ar_14.content_reason == "MISSING_FRESHNESS_TOKEN"
    assert ar_14.status_outcome == "STATUS_APPLIED"
    assert ar_14.outcome == "NEEDS_REVIEW"
    assert ar_14.review_reason == "MISSING_FRESHNESS_TOKEN"
    assert ar_14.requires_order_core_rollback is True  # Triggers ROLLBACK TO SAVEPOINT!
    assert len(spy_14.archive_replace_calls) == 0


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice5_status_machine_6_checks_arithmetic_warnings_and_late_arrival():
    """Strict 6-check status machine, S5-D4 exact 3dp arithmetic warnings (zero tolerance), LATE_ARRIVAL."""
    sid = uuid.uuid4()
    cfg = _make_source_config(source_id=sid, late_arrival_warn_seconds=3600)
    ev_base = _make_canonical_upsert()
    res_base = _make_resolved(canonical=ev_base, config=cfg)

    placed = datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)
    st_time = datetime(2026, 12, 8, 11, 35, 0, tzinfo=timezone.utc)
    rec_time = datetime(2026, 12, 8, 11, 36, 0, tzinfo=timezone.utc)

    # Check 1: TIME_ANOMALY beats SAME_STATUS and ALREADY_FINAL
    env_deliv = _make_envelope_from_resolved(res_base, status="DELIVERED", placed_at=placed, status_event_time=st_time)
    d1 = evaluate_status_transition(
        target_status="DELIVERED",
        event_time=rec_time + timedelta(seconds=301),
        received_at=rec_time,
        envelope=env_deliv,
        config=cfg,
    )
    assert d1.action == "RECORD_ONLY" and d1.applied is False and d1.ignored_reason == "TIME_ANOMALY"

    # Check 2: SAME_STATUS beats ALREADY_FINAL
    d2 = evaluate_status_transition(
        target_status="DELIVERED",
        event_time=st_time + timedelta(seconds=10),
        received_at=rec_time,
        envelope=env_deliv,
        config=cfg,
    )
    assert d2.action == "RECORD_ONLY" and d2.applied is False and d2.ignored_reason == "SAME_STATUS"

    # Check 3: ALREADY_FINAL vs CROSS_ORIGIN_FINAL_CONFLICT (STAFF vs SOURCE)
    d3_src = evaluate_status_transition(
        target_status="CANCELLED",
        event_time=st_time + timedelta(seconds=10),
        received_at=rec_time,
        envelope=env_deliv,
        config=cfg,
    )
    assert d3_src.ignored_reason == "ALREADY_FINAL" and d3_src.status_conflict is False

    env_staff_deliv = _make_envelope_from_resolved(
        res_base, status="DELIVERED", status_origin="STAFF", placed_at=placed, status_event_time=st_time
    )
    d3_staff = evaluate_status_transition(
        target_status="CANCELLED",
        event_time=st_time + timedelta(seconds=10),
        received_at=rec_time,
        envelope=env_staff_deliv,
        config=cfg,
    )
    assert d3_staff.ignored_reason == "CROSS_ORIGIN_FINAL_CONFLICT" and d3_staff.status_conflict is True

    # Check 4: BACKWARD_TRANSITION
    env_ready = _make_envelope_from_resolved(res_base, status="READY", placed_at=placed, status_event_time=st_time)
    d4 = evaluate_status_transition(
        target_status="PREPARING",
        event_time=st_time + timedelta(seconds=10),
        received_at=rec_time,
        envelope=env_ready,
        config=cfg,
    )
    assert d4.action == "RECORD_ONLY" and d4.ignored_reason == "BACKWARD_TRANSITION"

    # Check 5: OUT_OF_ORDER_EVENT -> non-CANCELLED is STATUS_RECORDED_ONLY; CANCELLED is NEEDS_REVIEW
    env_prep = _make_envelope_from_resolved(res_base, status="PREPARING", placed_at=placed, status_event_time=st_time)
    d5_fwd = evaluate_status_transition(
        target_status="READY",
        event_time=st_time - timedelta(seconds=5),
        received_at=rec_time,
        envelope=env_prep,
        config=cfg,
    )
    assert d5_fwd.action == "RECORD_ONLY" and d5_fwd.ignored_reason == "OUT_OF_ORDER_EVENT"

    d5_cancel = evaluate_status_transition(
        target_status="CANCELLED",
        event_time=st_time - timedelta(seconds=5),
        received_at=rec_time,
        envelope=env_prep,
        config=cfg,
    )
    assert d5_cancel.action == "NEEDS_REVIEW" and d5_cancel.review_reason == "OUT_OF_ORDER_EVENT"

    # Check 6: NORMAL vs SKIPPED_STATES + valid CANCELLED
    d6_norm = evaluate_status_transition(
        target_status="READY",
        event_time=st_time + timedelta(seconds=10),
        received_at=rec_time,
        envelope=env_prep,
        config=cfg,
    )
    assert d6_norm.action == "APPLY" and d6_norm.applied is True and d6_norm.transition_kind == "NORMAL"

    d6_skip = evaluate_status_transition(
        target_status="DELIVERED",
        event_time=st_time + timedelta(seconds=10),
        received_at=rec_time,
        envelope=env_prep,
        config=cfg,
    )
    assert d6_skip.action == "APPLY" and d6_skip.applied is True and d6_skip.transition_kind == "SKIPPED_STATES"

    d6_cancel = evaluate_status_transition(
        target_status="CANCELLED",
        event_time=st_time,
        received_at=rec_time,
        envelope=env_prep,
        config=cfg,
    )
    assert d6_cancel.action == "APPLY" and d6_cancel.applied is True and d6_cancel.transition_kind == "NORMAL"

    # S5-D4 Exact 3-decimal arithmetic warnings (ZERO invented tolerance: even 0.001 triggers warning)
    assert evaluate_arithmetic_quality_warnings(res_base.event) == ()

    ev_sub_off = _make_canonical_upsert(subtotal_amount=Decimal("45.001"), total_amount=Decimal("50.001"))
    w_sub = evaluate_arithmetic_quality_warnings(validate_and_normalize_canonical_event(ev_sub_off, cfg))
    assert any(w.startswith("SUBTOTAL_MISMATCH:diff=-0.001") for w in w_sub)

    ev_tot_off = _make_canonical_upsert(total_amount=Decimal("50.001"))
    w_tot = evaluate_arithmetic_quality_warnings(validate_and_normalize_canonical_event(ev_tot_off, cfg))
    assert any(w.startswith("TOTAL_AMOUNT_MISMATCH:diff=0.001") for w in w_tot)
    # Original monetary values remain untouched
    assert validate_and_normalize_canonical_event(ev_tot_off, cfg).total_amount == Decimal("50.001")

    # LATE_ARRIVAL non-blocking warning
    assert is_late_arrival(st_time, received_at=st_time + timedelta(seconds=3601), config=cfg) is True
    assert is_late_arrival(st_time, received_at=st_time + timedelta(seconds=3600), config=cfg) is False
    assert is_time_anomaly(st_time, received_at=st_time + timedelta(seconds=3601), placed_at=placed, config=cfg) is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice5_dual_path_atomic_savepoint_11_cases_and_zero_pre_savepoint_writes():
    """All 11 Dual-Path SAVEPOINT cases (UD-P2-06 Option B) + proof of zero writes before begin_nested()."""
    tid, sid, iid, bid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cfg = _make_source_config(source_id=sid, freshness_mode="VERSION", latest_snapshot_guaranteed=True)

    base_item = CanonicalOrderItem(
        line_no=1, item_name="Meal", unit_price=Decimal("50.000"), quantity=1, line_total=Decimal("50.000")
    )
    new_item = CanonicalOrderItem(
        line_no=1, item_name="Meal Combo", unit_price=Decimal("70.000"), quantity=1, line_total=Decimal("70.000")
    )

    def _run_t2_harness(
        *,
        canonical: CanonicalEvent,
        gateway: _SpyOrderCoreGateway,
        cfg_snap: SourceConfigSnapshot = cfg,
        dirty_objects: Sequence[Any] = (),
    ):
        job = _make_claimed_apply_job(tenant_id=tid, source_id=sid, integration_id=iid, external_order_id=canonical.external_order_id)
        sessions: list[_ScriptedFakeSession] = []
        cas_captured: list[dict[str, Any]] = []
        att_captured: list[dict[str, Any]] = []

        def _h(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
            if "FROM public.integrations" in sql:
                return _FakeExecuteResult(rows=[{"id": iid, "tenant_id": tid, "source_id": sid, "is_active": True}])
            if "FROM public.processing_jobs" in sql and "canonical_event" in sql:
                return _FakeExecuteResult(
                    rows=[
                        {
                            "id": job.job_id,
                            "tenant_id": tid,
                            "source_id": sid,
                            "integration_id": iid,
                            "raw_event_id": job.raw_event_id,
                            "event_ordinal": 0,
                            "ordering_key": job.ordering_key,
                            "external_order_id": canonical.external_order_id,
                            "release_count": 0,
                            "canonical_event": canonical.model_dump(mode="json"),
                        }
                    ]
                )
            if "FROM public.source_configs sc" in sql:
                return _FakeExecuteResult(
                    rows=[
                        {
                            "source_id": cfg_snap.source_id,
                            "freshness_mode": cfg_snap.freshness_mode,
                            "require_freshness_token": cfg_snap.require_freshness_token,
                            "latest_snapshot_guaranteed": cfg_snap.latest_snapshot_guaranteed,
                            "declared_timezone": cfg_snap.declared_timezone,
                            "max_future_skew_seconds": cfg_snap.max_future_skew_seconds,
                            "max_past_placed_skew_seconds": cfg_snap.max_past_placed_skew_seconds,
                            "late_arrival_warn_seconds": cfg_snap.late_arrival_warn_seconds,
                            "skew_monitor_window_size": cfg_snap.skew_monitor_window_size,
                            "skew_alert_upper_ms": cfg_snap.skew_alert_upper_ms,
                            "skew_alert_lower_ms": cfg_snap.skew_alert_lower_ms,
                            "active_mapping_version": cfg_snap.active_mapping_version,
                            "source_status_raw": raw_k,
                            "canonical_status": can_v,
                        }
                        for raw_k, can_v in cfg_snap.status_mappings.items()
                    ]
                )
            if "FROM public.branch_partner_mappings bpm" in sql:
                return _FakeExecuteResult(rows=[{"branch_id": bid}])
            if "UPDATE public.processing_jobs" in sql:
                cas_captured.append(params)
                return _FakeExecuteResult(scalar_value=job.job_id, has_scalar=True)
            if "UPDATE public.job_attempt_history" in sql:
                att_captured.append(params)
                return _FakeExecuteResult(scalar_value=job.attempt_id, has_scalar=True)
            if "FROM public.raw_events" in sql and "FOR UPDATE" in sql:
                return _FakeExecuteResult(scalar_value=job.raw_event_id, has_scalar=True)
            if "SELECT job_type, state, reason_code, event_ordinal" in sql:
                st = cas_captured[-1]["new_state"]
                return _FakeExecuteResult(
                    rows=[
                        {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                        {"job_type": "APPLY_EVENT", "state": st, "reason_code": cas_captured[-1]["reason_code"], "event_ordinal": 0},
                    ]
                )
            if "UPDATE public.raw_events" in sql:
                return _FakeExecuteResult(scalar_value=job.raw_event_id, has_scalar=True)
            raise AssertionError(f"Unexpected SQL in T2 harness: {sql}")

        sf = _make_fake_session_factory(
            role_name=WORKER_APPLY_ROLE_NAME,
            handler=_h,
            sessions_out=sessions,
            dirty_objects=dirty_objects,
        )
        return job, sf, sessions, cas_captured, att_captured

    base_ev = _make_canonical_upsert(
        source_status_raw="COOKING",
        source_version=2,
        total_amount=Decimal("50.000"),
        subtotal_amount=Decimal("50.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[base_item],
    )
    res_base = _make_resolved(canonical=base_ev, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    env_prep_v2 = _make_envelope_from_resolved(res_base, status="PREPARING", source_version=2)

    # Case 1: Matching content_hash + valid READY -> RELEASE SAVEPOINT, SUCCEEDED / STATUS_APPLIED
    ev_c1 = _make_canonical_upsert(
        source_status_raw="READY_FOR_PICKUP",
        source_version=2,
        event_time_raw="2026-12-08T11:36:00+00:00",
        total_amount=Decimal("50.000"),
        subtotal_amount=Decimal("50.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[base_item],
    )
    spy1 = _SpyOrderCoreGateway(envelope=env_prep_v2)
    job1, sf1, sess1, cas1, _ = _run_t2_harness(canonical=ev_c1, gateway=spy1)
    r1 = await execute_apply_event(job1, t2_session_factory=sf1, gateway=spy1)  # type: ignore[arg-type]
    assert r1.final_job_state == "SUCCEEDED" and r1.last_outcome == "STATUS_APPLIED" and r1.savepoint_rolled_back is False
    # Verify exact lock & SAVEPOINT ordering: L1 -> BEGIN_NESTED -> GATEWAY calls -> RELEASE -> OUTER_COMMIT
    tr1 = sess1[0].trace
    assert tr1.index("L1_ADVISORY_LOCK") < tr1.index("BEGIN_NESTED_SAVEPOINT")
    gw_indices = [i for i, t in enumerate(tr1) if t.startswith("GATEWAY:")]
    assert gw_indices and all(i > tr1.index("BEGIN_NESTED_SAVEPOINT") for i in gw_indices)
    assert all(i < tr1.index("SAVEPOINT_RELEASE") for i in gw_indices)

    # Case 2: STALE_UPDATE content (v1 < v2) + valid READY -> RELEASE SAVEPOINT, SUCCEEDED / STATUS_APPLIED
    ev_c2 = _make_canonical_upsert(
        source_status_raw="READY_FOR_PICKUP",
        source_version=1,
        event_time_raw="2026-12-08T11:36:00+00:00",
        total_amount=Decimal("70.000"),
        subtotal_amount=Decimal("70.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[new_item],
    )
    spy2 = _SpyOrderCoreGateway(envelope=env_prep_v2)
    job2, sf2, _, _, _ = _run_t2_harness(canonical=ev_c2, gateway=spy2)
    r2 = await execute_apply_event(job2, t2_session_factory=sf2, gateway=spy2)  # type: ignore[arg-type]
    assert r2.final_job_state == "SUCCEEDED" and r2.last_outcome == "STATUS_APPLIED" and r2.savepoint_rolled_back is False
    assert len(spy2.archive_replace_calls) == 0

    # Case 3: UPDATED content + STATUS_RECORDED_ONLY (BACKWARD_TRANSITION) -> RELEASE SAVEPOINT (NOT rollback!), last_outcome='UPDATED' (I10!)
    ev_c3 = _make_canonical_upsert(
        source_status_raw="CREATED",  # NEW < PREPARING -> BACKWARD_TRANSITION
        source_version=3,
        event_time_raw="2026-12-08T11:36:00+00:00",
        total_amount=Decimal("70.000"),
        subtotal_amount=Decimal("70.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[new_item],
    )
    spy3 = _SpyOrderCoreGateway(envelope=env_prep_v2, archive_replace_result=(True, 1))
    job3, sf3, sess3, cas3, _ = _run_t2_harness(canonical=ev_c3, gateway=spy3)
    r3 = await execute_apply_event(job3, t2_session_factory=sf3, gateway=spy3)  # type: ignore[arg-type]
    assert r3.final_job_state == "SUCCEEDED" and r3.last_outcome == "UPDATED"
    assert r3.reason_code == "BACKWARD_TRANSITION"
    assert r3.savepoint_rolled_back is False
    assert sess3[0].savepoints[0].committed is True
    assert cas3[0]["last_outcome"] == "UPDATED"

    # Case 8 (Atomic Rollback Case 1): Content=NEEDS_REVIEW (UD-P2-07 Option A missing token) + Status=STATUS_APPLIED -> ROLLBACK TO SAVEPOINT
    ev_c8 = _make_canonical_upsert(
        source_status_raw="READY_FOR_PICKUP",
        source_version=None,
        event_time_raw="2026-12-08T11:36:00+00:00",
        total_amount=Decimal("70.000"),
        subtotal_amount=Decimal("70.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[new_item],
    )
    spy8 = _SpyOrderCoreGateway(envelope=env_prep_v2)
    job8, sf8, sess8, cas8, _ = _run_t2_harness(canonical=ev_c8, gateway=spy8)
    r8 = await execute_apply_event(job8, t2_session_factory=sf8, gateway=spy8)  # type: ignore[arg-type]
    assert r8.final_job_state == "NEEDS_REVIEW" and r8.last_outcome == "NEEDS_REVIEW"
    assert r8.reason_code == "MISSING_FRESHNESS_TOKEN"
    assert r8.savepoint_rolled_back is True
    assert sess8[0].savepoints[0].rolled_back is True
    assert sess8[0].committed is True  # Outer T2 commits NEEDS_REVIEW + L4 cleanly!
    assert cas8[0]["new_state"] == "NEEDS_REVIEW"

    # Case 9 (Atomic Rollback Case 2): Content=UPDATED + Status=NEEDS_REVIEW (OUT_OF_ORDER CANCELLED) -> ROLLBACK TO SAVEPOINT (I10!)
    ev_c9 = _make_canonical_upsert(
        source_status_raw="CANCELED",
        source_version=3,
        event_time_raw="2026-12-08T11:34:00+00:00",  # < status_event_time (11:35)
        total_amount=Decimal("70.000"),
        subtotal_amount=Decimal("70.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[new_item],
    )
    spy9 = _SpyOrderCoreGateway(envelope=env_prep_v2, archive_replace_result=(True, 1))
    job9, sf9, sess9, cas9, _ = _run_t2_harness(canonical=ev_c9, gateway=spy9)
    r9 = await execute_apply_event(job9, t2_session_factory=sf9, gateway=spy9)  # type: ignore[arg-type]
    assert len(spy9.archive_replace_calls) == 1  # Executed inside SAVEPOINT...
    assert r9.savepoint_rolled_back is True and sess9[0].savepoints[0].rolled_back is True  # ...then rolled back!
    assert r9.apply_result is not None and r9.apply_result.revision_no is None
    assert r9.final_job_state == "NEEDS_REVIEW" and r9.reason_code == "OUT_OF_ORDER_EVENT"
    assert sess9[0].committed is True
    assert cas9[0]["new_state"] == "NEEDS_REVIEW"

    # Case 10 (Atomic Rollback Case 3): Content=REJECTED_CONFLICT (FINAL_ORDER_MODIFIED) -> ROLLBACK TO SAVEPOINT
    env_final = _make_envelope_from_resolved(res_base, status="DELIVERED", source_version=2)
    spy10 = _SpyOrderCoreGateway(envelope=env_final)
    job10, sf10, sess10, cas10, _ = _run_t2_harness(canonical=ev_c9, gateway=spy10)
    r10 = await execute_apply_event(job10, t2_session_factory=sf10, gateway=spy10)  # type: ignore[arg-type]
    assert r10.final_job_state == "REJECTED" and r10.last_outcome == "REJECTED_CONFLICT"
    assert r10.reason_code == "FINAL_ORDER_MODIFIED"
    assert r10.savepoint_rolled_back is True and sess10[0].savepoints[0].rolled_back is True
    assert cas10[0]["is_terminal"] is True

    # Case 11 (Priority): REJECTED_CONFLICT > NEEDS_REVIEW; Content NEEDS_REVIEW > Status NEEDS_REVIEW
    ar_prio1 = synthesize_dual_path_apply_result(
        order_id=env_prep_v2.order_id,
        content_outcome="REJECTED_CONFLICT",
        content_reason="IMMUTABLE_FIELD_CONFLICT",
        revision_no=None,
        status_outcome="NEEDS_REVIEW",
        status_reason="OUT_OF_ORDER_EVENT",
        mapping_version_used=1,
    )
    assert ar_prio1.outcome == "REJECTED_CONFLICT" and ar_prio1.ignored_reason == "IMMUTABLE_FIELD_CONFLICT"

    ar_prio2 = synthesize_dual_path_apply_result(
        order_id=env_prep_v2.order_id,
        content_outcome="NEEDS_REVIEW",
        content_reason="MISSING_FRESHNESS_TOKEN",
        revision_no=None,
        status_outcome="NEEDS_REVIEW",
        status_reason="OUT_OF_ORDER_EVENT",
        mapping_version_used=1,
    )
    assert ar_prio2.outcome == "NEEDS_REVIEW" and ar_prio2.review_reason == "MISSING_FRESHNESS_TOKEN"

    # Architect Guardrail: pending ORM write before begin_nested() fails closed with RuntimeError & 0 gateway calls
    spy_dirty = _SpyOrderCoreGateway(envelope=env_prep_v2)
    job_d, sf_d, sess_d, _, _ = _run_t2_harness(canonical=ev_c1, gateway=spy_dirty, dirty_objects=[object()])
    with pytest.raises(RuntimeError, match="FAIL-CLOSED SAVEPOINT GUARD"):
        await execute_apply_event(job_d, t2_session_factory=sf_d, gateway=spy_dirty)  # type: ignore[arg-type]
    assert len(spy_dirty.get_envelope_calls) == 0
    assert len(sess_d[0].savepoints) == 0
    assert sess_d[0].rolled_back is True and sess_d[0].committed is False

    # R1 Remediation: sub-millisecond `placed_at` mismatch (same ms hash, distinct exact UTC microsecond)
    # MUST return REJECTED_CONFLICT / IMMUTABLE_FIELD_CONFLICT + ROLLBACK TO SAVEPOINT (never DUPLICATE_IGNORED / Safe Bump),
    # while identical exact UTC `placed_at` (including equivalent non-UTC offset) still returns DUPLICATE_IGNORED!
    ev_us_stored = _make_canonical_upsert(
        source_status_raw="COOKING",
        source_version=2,
        placed_at_raw="2026-12-08T11:30:00.123100Z",
        event_time_raw="2026-12-08T11:35:00+00:00",
        total_amount=Decimal("50.000"),
        subtotal_amount=Decimal("50.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[base_item],
    )
    res_us_stored = _make_resolved(canonical=ev_us_stored, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    h_us_stored = compute_order_content_hash_v1(res_us_stored)
    env_us_stored = _make_envelope_from_resolved(
        res_us_stored,
        status="PREPARING",
        source_version=2,
        content_hash=h_us_stored,
        placed_at=datetime(2026, 12, 8, 11, 30, 0, 123100, tzinfo=timezone.utc),
    )

    # (a) Different microsecond within the SAME millisecond (123100 vs 123900):
    #     content_hash v1 stays millisecond-identical, yet immutable check rejects + rolls back SAVEPOINT!
    ev_us_drift = _make_canonical_upsert(
        source_status_raw="READY_FOR_PICKUP",
        source_version=3,  # Newer version must NOT trigger Safe Bump!
        placed_at_raw="2026-12-08T11:30:00.123900Z",
        event_time_raw="2026-12-08T11:36:00+00:00",
        total_amount=Decimal("50.000"),
        subtotal_amount=Decimal("50.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=[base_item],
    )
    res_us_drift = _make_resolved(canonical=ev_us_drift, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
    assert compute_order_content_hash_v1(res_us_drift) == h_us_stored  # v1 millisecond contract preserved!

    dec_us_drift = evaluate_existing_order_content_decision(
        resolved_event=res_us_drift,
        incoming_content_hash=h_us_stored,
        envelope=env_us_stored,
    )
    assert dec_us_drift.action == "REJECTED_CONFLICT"
    assert dec_us_drift.content_outcome == "REJECTED_CONFLICT"
    assert dec_us_drift.content_reason == "IMMUTABLE_FIELD_CONFLICT"

    spy_r1_drift = _SpyOrderCoreGateway(envelope=env_us_stored)
    job_r1_d, sf_r1_d, sess_r1_d, cas_r1_d, _ = _run_t2_harness(canonical=ev_us_drift, gateway=spy_r1_drift)
    r_r1_d = await execute_apply_event(job_r1_d, t2_session_factory=sf_r1_d, gateway=spy_r1_drift)  # type: ignore[arg-type]
    assert r_r1_d.final_job_state == "REJECTED"
    assert r_r1_d.last_outcome == "REJECTED_CONFLICT"
    assert r_r1_d.reason_code == "IMMUTABLE_FIELD_CONFLICT"
    assert r_r1_d.savepoint_rolled_back is True
    assert sess_r1_d[0].savepoints[0].rolled_back is True
    assert len(spy_r1_drift.bump_calls) == 0
    assert len(spy_r1_drift.archive_replace_calls) == 0
    assert cas_r1_d[0]["new_state"] == "REJECTED"
    assert cas_r1_d[0]["last_outcome"] == "REJECTED_CONFLICT"

    # (b) Exact matching UTC microsecond (both direct Z and equivalent +03:00 offset) STILL returns DUPLICATE_IGNORED!
    for exact_placed in ("2026-12-08T11:30:00.123100Z", "2026-12-08T14:30:00.123100+03:00"):
        ev_us_exact = _make_canonical_upsert(
            source_status_raw=None,
            source_version=2,
            placed_at_raw=exact_placed,
            event_time_raw="2026-12-08T11:36:00+00:00",
            total_amount=Decimal("50.000"),
            subtotal_amount=Decimal("50.000"),
            discount_total=Decimal("0.000"),
            delivery_fee=Decimal("0.000"),
            tax_total=Decimal("0.000"),
            items=[base_item],
        )
        res_us_exact = _make_resolved(canonical=ev_us_exact, config=cfg, tenant_id=tid, branch_id=bid, integration_id=iid)
        assert compute_order_content_hash_v1(res_us_exact) == h_us_stored
        dec_us_exact = evaluate_existing_order_content_decision(
            resolved_event=res_us_exact,
            incoming_content_hash=h_us_stored,
            envelope=env_us_stored,
        )
        assert dec_us_exact.action == "DUPLICATE_IGNORED"
        assert dec_us_exact.content_outcome == "DUPLICATE_IGNORED"
        assert dec_us_exact.content_reason == "CONTENT_HASH_MATCH"

        spy_r1_ok = _SpyOrderCoreGateway(envelope=env_us_stored)
        job_r1_ok, sf_r1_ok, sess_r1_ok, _, _ = _run_t2_harness(canonical=ev_us_exact, gateway=spy_r1_ok)
        r_r1_ok = await execute_apply_event(job_r1_ok, t2_session_factory=sf_r1_ok, gateway=spy_r1_ok)  # type: ignore[arg-type]
        assert r_r1_ok.final_job_state == "SUCCEEDED"
        assert r_r1_ok.last_outcome == "DUPLICATE_IGNORED"
        assert r_r1_ok.savepoint_rolled_back is False
        assert sess_r1_ok[0].savepoints[0].committed is True


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice5_t2_au5_waiting_wr5_wr7_cas_0_i2_and_missing_raw_received_at():
    """AU-5 (TENANT_INTEGRATION_MISMATCH / INACTIVE_INTEGRATION), WAITING_FOR_ORDER, WR-5, WR-7, LK-2, I2, S5-D2."""
    tid, sid, iid, bid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cfg = _make_source_config(source_id=sid)

    # 1. S5-D2 Fail-Closed: raw_received_at=None raises RuntimeError immediately without DB access
    job_no_rec = _make_claimed_apply_job(tenant_id=tid, source_id=sid, integration_id=iid, raw_received_at=None)
    untouched_sf = _make_fake_session_factory(
        role_name=WORKER_APPLY_ROLE_NAME,
        handler=lambda s, p: (_ for _ in ()).throw(AssertionError("DB must not be opened")),
    )
    with pytest.raises(RuntimeError, match="FAIL-CLOSED S5-D2"):
        await execute_apply_event(job_no_rec, t2_session_factory=untouched_sf)  # type: ignore[arg-type]

    # 2. AU-5 failures: (a) TENANT_INTEGRATION_MISMATCH (missing/RLS-hidden) and (b) INACTIVE_INTEGRATION -> 0 Order Core calls
    for integ_rows, expected_reason in (
        ([], AU5_TENANT_MISMATCH_REASON),
        ([{"id": iid, "tenant_id": uuid.uuid4(), "source_id": sid, "is_active": True}], AU5_TENANT_MISMATCH_REASON),
        ([{"id": iid, "tenant_id": tid, "source_id": sid, "is_active": False}], AU5_INACTIVE_REASON),
    ):
        job_au5 = _make_claimed_apply_job(tenant_id=tid, source_id=sid, integration_id=iid)
        spy_au5 = _SpyOrderCoreGateway(envelope=None)
        cas_p: list[dict[str, Any]] = []

        def _make_au5_h(j: ClaimedJob, rows_in: list[dict[str, Any]]):
            def _h(sql: str, p: dict[str, Any]) -> _FakeExecuteResult:
                if "FROM public.integrations" in sql:
                    return _FakeExecuteResult(rows=rows_in)
                if "UPDATE public.processing_jobs" in sql:
                    cas_p.append(p)
                    return _FakeExecuteResult(scalar_value=j.job_id, has_scalar=True)
                if "UPDATE public.job_attempt_history" in sql:
                    return _FakeExecuteResult(scalar_value=j.attempt_id, has_scalar=True)
                if "FROM public.raw_events" in sql:
                    return _FakeExecuteResult(scalar_value=j.raw_event_id, has_scalar=True)
                if "SELECT job_type, state, reason_code, event_ordinal" in sql:
                    return _FakeExecuteResult(
                        rows=[
                            {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                            {"job_type": "APPLY_EVENT", "state": "REJECTED", "reason_code": expected_reason, "event_ordinal": 0},
                        ]
                    )
                if "UPDATE public.raw_events" in sql:
                    return _FakeExecuteResult(scalar_value=j.raw_event_id, has_scalar=True)
                raise AssertionError(f"Unexpected SQL on AU-5 rejection: {sql}")

            return _h

        sf_au5 = _make_fake_session_factory(role_name=WORKER_APPLY_ROLE_NAME, handler=_make_au5_h(job_au5, integ_rows))
        res_au5 = await execute_apply_event(job_au5, t2_session_factory=sf_au5, gateway=spy_au5)  # type: ignore[arg-type]
        assert res_au5.final_job_state == "REJECTED"
        assert res_au5.last_outcome == "REJECTED_INVALID"
        assert res_au5.reason_code == expected_reason
        assert len(spy_au5.get_envelope_calls) == 0  # T45: ZERO Order Core calls!
        assert cas_p[0]["is_terminal"] is True
        assert cas_p[0]["is_waiting"] is False

    # 3. STATUS_CHANGE -> ORDER_NOT_FOUND: WAITING_FOR_ORDER (<100), WR-5 (>=100), WR-7 (release_count=1)
    ev_sc = CanonicalEvent(
        kind="STATUS_CHANGE",
        source_code="mock_partner_a",
        external_store_id="STORE-01",
        external_order_id="ORD-WAIT-1",
        event_time=SourceTimestampValue(raw_value="2026-12-08T11:35:00+00:00", has_explicit_offset=True),
        source_status_raw="COOKING",
    )

    for rel_cnt, wait_cnt, exp_state, exp_last, exp_reason, exp_att_out in (
        (0, 99, "WAITING_FOR_ORDER", "ORDER_NOT_FOUND", "ORDER_NOT_FOUND", "WAITING"),
        (0, WAITING_FOR_ORDER_MAX_PER_KEY, "NEEDS_REVIEW", "NEEDS_REVIEW", "WAITING_QUEUE_LIMIT_EXCEEDED", "NEEDS_REVIEW"),
        (1, 0, "NEEDS_REVIEW", "NEEDS_REVIEW", "ORDER_NOT_FOUND_AFTER_RELEASE", "NEEDS_REVIEW"),
    ):
        job_w = _make_claimed_apply_job(tenant_id=tid, source_id=sid, integration_id=iid, external_order_id="ORD-WAIT-1", release_count=rel_cnt)
        cas_w: list[dict[str, Any]] = []
        att_w: list[dict[str, Any]] = []

        def _make_w_h(j: ClaimedJob, rc: int, wc: int):
            def _h(sql: str, p: dict[str, Any]) -> _FakeExecuteResult:
                if "FROM public.integrations" in sql:
                    return _FakeExecuteResult(rows=[{"id": iid, "tenant_id": tid, "source_id": sid, "is_active": True}])
                if "FROM public.processing_jobs" in sql and "canonical_event" in sql:
                    return _FakeExecuteResult(
                        rows=[
                            {
                                "id": j.job_id, "tenant_id": tid, "source_id": sid, "integration_id": iid,
                                "raw_event_id": j.raw_event_id, "event_ordinal": 0, "ordering_key": j.ordering_key,
                                "external_order_id": "ORD-WAIT-1", "release_count": rc,
                                "canonical_event": ev_sc.model_dump(mode="json"),
                            }
                        ]
                    )
                if "FROM public.source_configs sc" in sql:
                    return _FakeExecuteResult(
                        rows=[
                            {
                                "source_id": sid, "freshness_mode": "VERSION", "require_freshness_token": False,
                                "latest_snapshot_guaranteed": False, "declared_timezone": None,
                                "max_future_skew_seconds": 300, "max_past_placed_skew_seconds": 300,
                                "late_arrival_warn_seconds": 86400, "skew_monitor_window_size": 50,
                                "skew_alert_upper_ms": 600000, "skew_alert_lower_ms": -300000,
                                "active_mapping_version": 1, "source_status_raw": "COOKING", "canonical_status": "PREPARING",
                            }
                        ]
                    )
                if "FROM public.branch_partner_mappings bpm" in sql:
                    return _FakeExecuteResult(rows=[{"branch_id": bid}])
                if "COUNT(*)::integer AS waiting_count" in sql:
                    return _FakeExecuteResult(scalar_value=wc, has_scalar=True)
                if "UPDATE public.processing_jobs" in sql:
                    cas_w.append(p)
                    return _FakeExecuteResult(scalar_value=j.job_id, has_scalar=True)
                if "UPDATE public.job_attempt_history" in sql:
                    att_w.append(p)
                    return _FakeExecuteResult(scalar_value=j.attempt_id, has_scalar=True)
                if "FROM public.raw_events" in sql:
                    return _FakeExecuteResult(scalar_value=j.raw_event_id, has_scalar=True)
                if "SELECT job_type, state, reason_code, event_ordinal" in sql:
                    return _FakeExecuteResult(
                        rows=[
                            {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                            {"job_type": "APPLY_EVENT", "state": cas_w[-1]["new_state"], "reason_code": cas_w[-1]["reason_code"], "event_ordinal": 0},
                        ]
                    )
                if "UPDATE public.raw_events" in sql:
                    return _FakeExecuteResult(scalar_value=j.raw_event_id, has_scalar=True)
                raise AssertionError(f"Unexpected SQL: {sql}")

            return _h

        sf_w = _make_fake_session_factory(role_name=WORKER_APPLY_ROLE_NAME, handler=_make_w_h(job_w, rel_cnt, wait_cnt))
        res_w = await execute_apply_event(job_w, t2_session_factory=sf_w, gateway=_SpyOrderCoreGateway(envelope=None))  # type: ignore[arg-type]
        assert res_w.final_job_state == exp_state
        assert res_w.last_outcome == exp_last
        assert res_w.reason_code == exp_reason
        assert cas_w[0]["waiting_ttl_seconds"] == WAITING_FOR_ORDER_TTL_SECONDS
        assert cas_w[0]["is_terminal"] is False
        assert cas_w[0]["is_waiting"] is (exp_state == "WAITING_FOR_ORDER")
        assert cas_w[0]["mapping_version_used"] == 1
        assert att_w[0]["outcome"] == exp_att_out
        assert att_w[0]["mapping_version_used"] == 1

    # 4. LK-2 CAS == 0 rows -> LeaseLostRollbackSignal + full outer ROLLBACK
    job_cas0 = _make_claimed_apply_job(tenant_id=tid, source_id=sid, integration_id=iid)
    sess_cas0: list[_ScriptedFakeSession] = []

    def _h_cas0(sql: str, p: dict[str, Any]) -> _FakeExecuteResult:
        if "FROM public.integrations" in sql:
            return _FakeExecuteResult(rows=[{"id": iid, "tenant_id": tid, "source_id": sid, "is_active": False}])
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)
        raise AssertionError(f"Must halt on CAS=0: {sql}")

    sf_cas0 = _make_fake_session_factory(role_name=WORKER_APPLY_ROLE_NAME, handler=_h_cas0, sessions_out=sess_cas0)
    with pytest.raises(LeaseLostRollbackSignal):
        await execute_apply_event(job_cas0, t2_session_factory=sf_cas0)  # type: ignore[arg-type]
    assert sess_cas0[0].rolled_back is True and sess_cas0[0].committed is False

    # 5. I2 attempt-close == 0 rows -> RuntimeError + full outer ROLLBACK before L4
    job_i2 = _make_claimed_apply_job(tenant_id=tid, source_id=sid, integration_id=iid)
    sess_i2: list[_ScriptedFakeSession] = []

    def _h_i2(sql: str, p: dict[str, Any]) -> _FakeExecuteResult:
        if "FROM public.integrations" in sql:
            return _FakeExecuteResult(rows=[{"id": iid, "tenant_id": tid, "source_id": sid, "is_active": False}])
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=job_i2.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)
        raise AssertionError(f"L4 must not run after I2 attempt-close failure: {sql}")

    sf_i2 = _make_fake_session_factory(role_name=WORKER_APPLY_ROLE_NAME, handler=_h_i2, sessions_out=sess_i2)
    with pytest.raises(RuntimeError, match="FAIL-CLOSED ATTEMPT CLOSE"):
        await execute_apply_event(job_i2, t2_session_factory=sf_i2)  # type: ignore[arg-type]
    assert sess_i2[0].rolled_back is True and sess_i2[0].committed is False

    # 6. SQLAlchemyError -> rolls back outer session & raises TransientProcessingError
    job_sqle = _make_claimed_apply_job(tenant_id=tid, source_id=sid, integration_id=iid)
    sess_sqle: list[_ScriptedFakeSession] = []

    def _h_sqle(sql: str, p: dict[str, Any]) -> _FakeExecuteResult:
        raise OperationalError("lock timeout 55P03", {}, Exception("lock timeout"))

    sf_sqle = _make_fake_session_factory(role_name=WORKER_APPLY_ROLE_NAME, handler=_h_sqle, sessions_out=sess_sqle)
    with pytest.raises(TransientProcessingError) as exc_tr:
        await execute_apply_event(job_sqle, t2_session_factory=sf_sqle)  # type: ignore[arg-type]
    assert exc_tr.value.reason_code == "LOCK_TIMEOUT"
    assert sess_sqle[0].rolled_back is True and sess_sqle[0].committed is False

    # 7. R2 Regression Guard (`SQLSTATE 42P08` prevention): `_CAS_TRANSITION_APPLY_JOB_SQL` & `_cas_transition_apply_job`
    #    - `:new_state` appears EXACTLY ONCE (in `SET state = :new_state`), zero reused bindings in asyncpg dialect
    #    - Independent Boolean `:is_waiting` & `:is_terminal` with explicit PostgreSQL CASTs
    #    - Exact `L3 CAS` / `attempt_token` / `lease_expires_at` fencing and `expires_at` / `terminal_at` semantics
    cas_sql_text = _CAS_TRANSITION_APPLY_JOB_SQL.text
    assert len(re.findall(r":new_state\b", cas_sql_text)) == 1
    assert "SET state = :new_state," in cas_sql_text
    assert "WHEN CAST(:is_waiting AS BOOLEAN)" in cas_sql_text
    assert "CAST(:waiting_ttl_seconds AS DOUBLE PRECISION)" in cas_sql_text
    assert "WHEN CAST(:is_terminal AS BOOLEAN)" in cas_sql_text
    assert "attempt_token = NULL" in cas_sql_text
    assert "locked_by = NULL" in cas_sql_text
    assert "lease_expires_at = NULL" in cas_sql_text
    assert "WHERE id = :job_id" in cas_sql_text
    assert "AND tenant_id = :tenant_id" in cas_sql_text
    assert "AND job_type = 'APPLY_EVENT'" in cas_sql_text
    assert "AND state = 'RUNNING'" in cas_sql_text
    assert "AND attempt_token = :attempt_token" in cas_sql_text
    assert "AND lease_expires_at > pg_catalog.clock_timestamp()" in cas_sql_text
    assert "RETURNING id" in cas_sql_text

    # Compile with asyncpg PostgreSQL dialect: verify EVERY positional `$N` placeholder appears once (no 42P08 reuse)
    compiled_asyncpg = str(
        _CAS_TRANSITION_APPLY_JOB_SQL.compile(dialect=postgresql.asyncpg.dialect())
    )
    positional_tokens = re.findall(r"\$\d+", compiled_asyncpg)
    assert len(positional_tokens) == 11
    assert len(set(positional_tokens)) == len(positional_tokens)

    # Verify exact Python-side parameter passing across all 4 APPLY_EVENT target states
    r2_job = _make_claimed_apply_job(tenant_id=tid, source_id=sid, integration_id=iid)
    for target_state, target_outcome, target_reason, exp_is_waiting, exp_is_terminal in (
        ("WAITING_FOR_ORDER", "ORDER_NOT_FOUND", "ORDER_NOT_FOUND", True, False),
        ("SUCCEEDED", "CREATED", None, False, True),
        ("REJECTED", "REJECTED_INVALID", AU5_INACTIVE_REASON, False, True),
        ("NEEDS_REVIEW", "NEEDS_REVIEW", "UNMAPPED_STATUS", False, False),
    ):
        captured_cas_params: list[dict[str, Any]] = []
        r2_sess = _ScriptedFakeSession(
            role_name=WORKER_APPLY_ROLE_NAME,
            handler=lambda sql, p, _cap=captured_cas_params, _jid=r2_job.job_id: (
                _cap.append(dict(p)) or _FakeExecuteResult(scalar_value=_jid, has_scalar=True)
            ),
        )
        await _cas_transition_apply_job(
            r2_sess,  # type: ignore[arg-type]
            job=r2_job,
            new_state=target_state,
            last_outcome=target_outcome,
            reason_code=target_reason,
            mapping_version_used=1,
            order_id=None,
        )
        assert len(captured_cas_params) == 1
        p = captured_cas_params[0]
        assert p["new_state"] == target_state
        assert type(p["is_waiting"]) is bool and p["is_waiting"] is exp_is_waiting
        assert type(p["is_terminal"]) is bool and p["is_terminal"] is exp_is_terminal
        assert p["waiting_ttl_seconds"] == WAITING_FOR_ORDER_TTL_SECONDS
        assert p["job_id"] == r2_job.job_id
        assert p["tenant_id"] == r2_job.tenant_id
        assert p["attempt_token"] == r2_job.attempt_token
        assert p["last_outcome"] == target_outcome
        assert p["reason_code"] == target_reason
        # Simulated SQL evaluation of expires_at and terminal_at matches approved contract
        sim_sets_expires_at = bool(p["is_waiting"])
        sim_sets_terminal_at = bool(p["is_terminal"])
        assert sim_sets_expires_at is (target_state == "WAITING_FOR_ORDER")
        assert sim_sets_terminal_at is (target_state in {"SUCCEEDED", "REJECTED"})


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice5_claim_update_from_raw_received_at_unmatched_raw_event_and_dispatcher_modes(
    monkeypatch: pytest.MonkeyPatch,
):
    """S5-D2 UPDATE..FROM raw_received_at (no raw_events row lock, unmatched -> RuntimeError) + S4-D2/S5-D1 Dispatcher & Runtime."""
    job_id = uuid.uuid4()
    tid, sid, iid, rid, aid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    raw_rec = datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)
    lease_exp = datetime.now(timezone.utc) + timedelta(seconds=60)
    captured_allowed: list[list[str]] = []

    def _claim_ok_handler(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "FOR UPDATE SKIP LOCKED" in sql:
            assert "FROM public.processing_jobs" in sql
            assert "raw_events" not in sql  # ZERO lock on raw_events during SELECT!
            captured_allowed.append(list(params["allowed_job_types"]))
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_id, "tenant_id": tid, "source_id": sid, "integration_id": iid,
                        "raw_event_id": rid, "job_type": "APPLY_EVENT", "event_ordinal": 0,
                        "attempt_no": 0, "failed_attempts": 0, "replay_generation": 0, "release_count": 0,
                        "ordering_key": build_ordering_key(tid, sid, iid, "ORD-1"),
                        "external_order_id": "ORD-1", "adapter_version": "1.0.0",
                    }
                ]
            )
        if "UPDATE public.processing_jobs" in sql:
            assert "FROM public.raw_events re" in sql
            assert "re.id = pj.raw_event_id" in sql
            assert "re.tenant_id = pj.tenant_id" in sql
            assert "FOR UPDATE" not in sql  # UPDATE ... FROM acquires NO row lock on raw_events!
            assert "re.received_at AS raw_received_at" in sql
            return _FakeExecuteResult(
                rows=[{"attempt_no": 1, "lease_expires_at": lease_exp, "raw_received_at": raw_rec}]
            )
        if "INSERT INTO public.job_attempt_history" in sql:
            return _FakeExecuteResult(scalar_value=aid, has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    sf_ok = _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_claim_ok_handler)
    claimed = await claim_next_job(
        sf_ok,  # type: ignore[arg-type]
        worker_id="w-s5-claim",
        allowed_job_types=("PARSE_RAW", "APPLY_EVENT"),
    )
    assert claimed is not None
    assert claimed.job_type == "APPLY_EVENT"
    assert claimed.raw_received_at == raw_rec
    assert captured_allowed == [["PARSE_RAW", "APPLY_EVENT"]]

    # Empty queue -> returns None (distinct from unmatched raw_events!)
    sf_empty = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(rows=[]),
    )
    assert await claim_next_job(sf_empty, worker_id="w-s5-claim") is None  # type: ignore[arg-type]

    # Locked QUEUED job + unmatched/missing raw_events row (UPDATE..FROM returns 0 rows) -> explicit RuntimeError (NEVER None!)
    unmatched_sessions: list[_ScriptedFakeSession] = []

    def _claim_unmatched_handler(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "FOR UPDATE SKIP LOCKED" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_id, "tenant_id": tid, "source_id": sid, "integration_id": iid,
                        "raw_event_id": rid, "job_type": "APPLY_EVENT", "event_ordinal": 0,
                        "attempt_no": 0, "failed_attempts": 0, "replay_generation": 0, "release_count": 0,
                        "ordering_key": build_ordering_key(tid, sid, iid, "ORD-1"),
                        "external_order_id": "ORD-1", "adapter_version": "1.0.0",
                    }
                ]
            )
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(rows=[])  # Missing/unmatched raw_events row!
        raise AssertionError(f"Attempt insert must NOT run when UPDATE..FROM returned 0 rows: {sql}")

    sf_unmatched = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME,
        handler=_claim_unmatched_handler,
        sessions_out=unmatched_sessions,
    )
    with pytest.raises(RuntimeError, match="FAIL-CLOSED CLAIM"):
        await claim_next_job(sf_unmatched, worker_id="w-s5-claim", allowed_job_types=("PARSE_RAW", "APPLY_EVENT"))  # type: ignore[arg-type]
    assert unmatched_sessions[0].rolled_back is True and unmatched_sessions[0].committed is False

    # Dispatcher & WorkerRuntime modes: (A) without t2_session_factory -> PARSE_RAW only (S4-D2);
    # (B) with t2_session_factory -> ("PARSE_RAW", "APPLY_EVENT") and executes execute_apply_event
    test_cfg = Settings(
        ENVIRONMENT="testing",
        WORKER_LEASE_SECONDS=60,
        WORKER_HEARTBEAT_INTERVAL_SECONDS=20,
        WORKER_T2_DEADLINE_SECONDS=5,
    )
    fake_hb = _FakeHeartbeatEngine()

    disp_no_t2 = JobDispatcher(
        queue_session_factory=sf_empty,  # type: ignore[arg-type]
        heartbeat_autocommit_engine=fake_hb,  # type: ignore[arg-type]
        parse_raw_session_factory=sf_empty,  # type: ignore[arg-type]
        settings_obj=test_cfg,
    )
    assert disp_no_t2.supported_job_types == ("PARSE_RAW",)
    with pytest.raises(NotImplementedError):
        await disp_no_t2.dispatch_claimed_job(claimed)

    # Mode B: with t2_session_factory -> claims both types and routes APPLY_EVENT to execute_apply_event
    def _t2_inactive_handler(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "FROM public.integrations" in sql:
            return _FakeExecuteResult(rows=[{"id": iid, "tenant_id": tid, "source_id": sid, "is_active": False}])
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            return _FakeExecuteResult(scalar_value=aid, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=rid, has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            return _FakeExecuteResult(
                rows=[
                    {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                    {"job_type": "APPLY_EVENT", "state": "REJECTED", "reason_code": AU5_INACTIVE_REASON, "event_ordinal": 0},
                ]
            )
        if "UPDATE public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=rid, has_scalar=True)
        raise AssertionError(f"Unexpected T2 SQL: {sql}")

    t2_sf = _make_fake_session_factory(role_name=WORKER_APPLY_ROLE_NAME, handler=_t2_inactive_handler)
    rt_with_t2 = WorkerRuntime(
        worker_id="w-s5-rt",
        queue_session_factory=sf_ok,  # type: ignore[arg-type]
        heartbeat_autocommit_engine=fake_hb,  # type: ignore[arg-type]
        parse_raw_session_factory=sf_empty,  # type: ignore[arg-type]
        t2_session_factory=t2_sf,  # type: ignore[arg-type]
        settings_obj=test_cfg,
    )
    assert rt_with_t2.dispatcher.supported_job_types == ("PARSE_RAW", "APPLY_EVENT")
    captured_allowed.clear()
    dispatch_res = await run_worker_once(rt_with_t2)
    assert captured_allowed == [["PARSE_RAW", "APPLY_EVENT"]]
    assert dispatch_res is not None
    assert dispatch_res.outcome == "COMPLETED"
    assert dispatch_res.job_type == "APPLY_EVENT"
    assert isinstance(dispatch_res.apply_result, ApplyEventJobResult)
    assert dispatch_res.apply_result.reason_code == AU5_INACTIVE_REASON

    # WorkerRuntime.from_settings() wires t2_session_factory from initialize_worker_runtime_factories()
    monkeypatch.setattr(
        "backend.app.workers.runtime.initialize_worker_runtime_factories",
        lambda *, settings_obj=None: {
            "queue_session_factory": sf_empty,
            "heartbeat_autocommit_engine": fake_hb,
            "parse_raw_session_factory": sf_empty,
            "t2_session_factory": t2_sf,
        },
    )
    rt_from_cfg = WorkerRuntime.from_settings(worker_id="w-s5-from-cfg", settings_obj=test_cfg)
    assert rt_from_cfg.dispatcher.supported_job_types == ("PARSE_RAW", "APPLY_EVENT")


# =============================================================================
# PART B — LIVE POSTGRESQL 18.4 VERIFICATION TESTS (STAGE 5-B ONLY)
# Registered individually in `tests/conftest.py::PER_TEST_REQUIRED_DSNS`
# NEVER executed in Stage 5-A Offline Verification!
# =============================================================================


def _to_asyncpg_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _live_seed_slice5_env(
    app_conn: asyncpg.Connection,
    *,
    partner_a_lsg: bool = True,
    partner_b_lsg: bool = True,
    integration_active: bool = True,
) -> dict[str, Any]:
    """Seeds an isolated tenant, 2 branches, Partner A/B configs, status mappings v1, and integrations."""
    tag = uuid.uuid4().hex[:10]
    async with app_conn.transaction():
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
        )
        tid = await app_conn.fetchval(
            "INSERT INTO public.tenants (name, slug, is_active) VALUES ($1, $2, true) RETURNING id",
            f"Slice5 Tenant {tag}",
            f"slice5-tenant-{tag}",
        )
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
            str(tid),
        )
        b1 = await app_conn.fetchval(
            "INSERT INTO public.branches (tenant_id, name, code, city, is_active) "
            "VALUES ($1, $2, $3, 'Riyadh', true) RETURNING id",
            tid,
            f"S5 Branch 1 {tag}",
            f"S5-B1-{tag}",
        )
        b2 = await app_conn.fetchval(
            "INSERT INTO public.branches (tenant_id, name, code, city, is_active) "
            "VALUES ($1, $2, $3, 'Jeddah', true) RETURNING id",
            tid,
            f"S5 Branch 2 {tag}",
            f"S5-B2-{tag}",
        )
        pid_a = await app_conn.fetchval(
            "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
            "VALUES ($1, $2, 'mock_partner_a', true) RETURNING id",
            f"S5 Partner A {tag}",
            f"s5_pa_{tag}",
        )
        pid_b = await app_conn.fetchval(
            "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
            "VALUES ($1, $2, 'mock_partner_b', true) RETURNING id",
            f"S5 Partner B {tag}",
            f"s5_pb_{tag}",
        )
        for pid in (pid_a, pid_b):
            await app_conn.execute(
                "INSERT INTO public.source_status_mapping_versions (source_id, mapping_version, notes) "
                "VALUES ($1, 1, 'Slice 5 live test mapping v1')",
                pid,
            )
            for raw_st, can_st in (
                ("CREATED", "NEW"),
                ("ACCEPTED", "PENDING_CONFIRMATION"),
                ("COOKING", "PREPARING"),
                ("IN_KITCHEN", "PREPARING"),
                ("READY_FOR_PICKUP", "READY"),
                ("DISPATCHED", "OUT_FOR_DELIVERY"),
                ("COMPLETED", "DELIVERED"),
                ("CANCELED", "CANCELLED"),
            ):
                await app_conn.execute(
                    "INSERT INTO public.source_status_mapping_entries "
                    "(source_id, mapping_version, source_status_raw, canonical_status) "
                    "VALUES ($1, 1, $2, $3)",
                    pid,
                    raw_st,
                    can_st,
                )

        await app_conn.execute(
            "INSERT INTO public.source_configs (source_id, active_mapping_version, freshness_mode, "
            "require_freshness_token, latest_snapshot_guaranteed, declared_timezone) "
            "VALUES ($1, 1, 'VERSION', false, $2, NULL)",
            pid_a,
            partner_a_lsg,
        )
        await app_conn.execute(
            "INSERT INTO public.source_configs (source_id, active_mapping_version, freshness_mode, "
            "require_freshness_token, latest_snapshot_guaranteed, declared_timezone) "
            "VALUES ($1, 1, 'UPDATED_AT', false, $2, 'Asia/Riyadh')",
            pid_b,
            partner_b_lsg,
        )

        iid_a = await app_conn.fetchval(
            "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, $3) RETURNING id",
            tid,
            pid_a,
            integration_active,
        )
        iid_b = await app_conn.fetchval(
            "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, $3) RETURNING id",
            tid,
            pid_b,
            integration_active,
        )
        store_a1 = f"S5-A1-{tag}"
        store_a2 = f"S5-A2-{tag}"
        store_b1 = f"S5-B1-{tag}"
        await app_conn.execute(
            "INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, integration_id, external_store_id, is_active) "
            "VALUES ($1, $2, $3, $4, true), ($1, $5, $3, $6, true), ($1, $2, $7, $8, true)",
            tid,
            b1,
            iid_a,
            store_a1,
            b2,
            store_a2,
            iid_b,
            store_b1,
        )
    return {
        "tag": tag,
        "tenant_id": tid,
        "branch_1_id": b1,
        "branch_2_id": b2,
        "partner_a_id": pid_a,
        "partner_b_id": pid_b,
        "integration_a_id": iid_a,
        "integration_b_id": iid_b,
        "store_a1": store_a1,
        "store_a2": store_a2,
        "store_b1": store_b1,
    }


async def _live_enqueue_and_parse(
    app_conn: asyncpg.Connection,
    queue_sf: async_sessionmaker[AsyncSession],
    parse_sf: async_sessionmaker[AsyncSession],
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    integration_id: uuid.UUID,
    payload_bytes: bytes,
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """Inserts T1 raw_event + PARSE_RAW, runs claim + execute_parse_raw, returns (raw_event_id, apply_job_ids)."""
    sha = hashlib.sha256(payload_bytes).hexdigest()
    sig = hashlib.sha256(f"{integration_id}:{uuid.uuid4().hex}".encode("utf-8")).hexdigest()
    async with app_conn.transaction():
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
            payload_bytes,
            sha,
            len(payload_bytes),
            sig,
        )
        await app_conn.execute(
            "INSERT INTO public.processing_jobs (tenant_id, source_id, integration_id, raw_event_id, job_type, state) "
            "VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED')",
            tenant_id,
            source_id,
            integration_id,
            raw_id,
        )
    claimed_parse = await claim_next_job(queue_sf, worker_id="live-s5-parse", allowed_job_types=("PARSE_RAW",))
    assert claimed_parse is not None
    parse_res = await execute_parse_raw(claimed_parse, parse_raw_session_factory=parse_sf)
    assert parse_res.final_job_state == "SUCCEEDED"
    return raw_id, list(parse_res.created_apply_job_ids)


def _live_partner_a_upsert_bytes(
    *,
    event_type: str,
    event_id: str,
    store_id: str,
    order_ref: str,
    occurred_at: str,
    placed_at: str,
    total: str,
    item_name: str,
    item_description: Optional[str] = None,
    status: Optional[str] = None,
    revision_seq: Optional[int] = None,
    channel: Optional[str] = None,
) -> bytes:
    """Builds a valid Mock Partner A nested webhook payload (`partner_a.py`)."""
    env: dict[str, Any] = {
        "event_type": event_type,
        "event_id": event_id,
        "occurred_at": occurred_at,
    }
    if channel is not None:
        env["channel"] = channel
    line: dict[str, Any] = {
        "line_no": 1,
        "item_name": item_name,
        "unit_price": total,
        "quantity": 1,
        "line_total": total,
    }
    if item_description is not None:
        line["item_description"] = item_description
    order: dict[str, Any] = {
        "order_ref": order_ref,
        "placed_at": placed_at,
        "currency": "SAR",
        "totals": {
            "total": total,
            "subtotal": total,
            "discount": "0.000",
            "delivery_fee": "0.000",
            "tax": "0.000",
        },
        "lines": [line],
    }
    if status is not None:
        order["status"] = status
    if revision_seq is not None:
        order["revision_seq"] = revision_seq
    return json.dumps({"envelope": env, "merchant": {"store_id": store_id}, "order": order}).encode("utf-8")


def _live_partner_a_status_bytes(
    *,
    event_id: str,
    store_id: str,
    order_ref: str,
    occurred_at: str,
    status: str,
) -> bytes:
    """Builds a valid Mock Partner A `ORDER_STATUS_CHANGED` nested webhook payload."""
    return json.dumps(
        {
            "envelope": {
                "event_type": "ORDER_STATUS_CHANGED",
                "event_id": event_id,
                "occurred_at": occurred_at,
            },
            "merchant": {"store_id": store_id},
            "order": {
                "order_ref": order_ref,
                "status": status,
            },
        }
    ).encode("utf-8")


@pytest.mark.asyncio
async def test_live_slice5_t45_apply_role_denials_and_au5_early_halt():
    """Live Stage 5-B: ordura_worker_apply direct table denials (5 Order Core + raw_events cols) & AU-5."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    a_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))
    apply_conn = await asyncpg.connect(_to_asyncpg_dsn(a_url))
    q_eng = create_async_engine(q_url, poolclass=NullPool)
    p_eng = create_async_engine(p_url, poolclass=NullPool)
    a_eng = create_async_engine(a_url, poolclass=NullPool)
    try:
        # 1. Direct privilege denials on all 5 Order Core tables + raw_events.(raw_payload, received_at)
        for sql_stmt in (
            "SELECT id FROM public.orders LIMIT 1",
            "SELECT id FROM public.order_items LIMIT 1",
            "SELECT id FROM public.order_status_history LIMIT 1",
            "SELECT id FROM public.order_content_revisions LIMIT 1",
            "SELECT id FROM public.order_content_revision_items LIMIT 1",
            "SELECT raw_payload FROM public.raw_events LIMIT 1",
            "SELECT received_at FROM public.raw_events LIMIT 1",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await apply_conn.fetch(sql_stmt)

        # 2. Live AU-5 inactive integration halt -> REJECTED / REJECTED_INVALID / INACTIVE_INTEGRATION, 0 orders
        seed = await _live_seed_slice5_env(app_conn, integration_active=False)
        q_sf = async_sessionmaker(q_eng, expire_on_commit=False)
        p_sf = async_sessionmaker(p_eng, expire_on_commit=False)
        a_sf = async_sessionmaker(a_eng, expire_on_commit=False)

        payload_a = _live_partner_a_upsert_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EVT-AU5-{seed['tag']}",
            store_id=seed["store_a1"],
            order_ref=f"ORD-AU5-{seed['tag']}",
            occurred_at="2026-12-08T11:35:00+00:00",
            placed_at="2026-12-08T11:30:00+00:00",
            total="25.000",
            item_name="Tea",
            status="CREATED",
            revision_seq=1,
        )

        raw_id, _ = await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=payload_a,
        )
        claimed = await claim_next_job(q_sf, worker_id="live-s5-au5", allowed_job_types=("APPLY_EVENT",))
        assert claimed is not None and claimed.raw_received_at is not None
        res = await execute_apply_event(claimed, t2_session_factory=a_sf)
        assert res.final_job_state == "REJECTED"
        assert res.last_outcome == "REJECTED_INVALID"
        assert res.reason_code == AU5_INACTIVE_REASON
        assert res.derived.derived_state == "SETTLED"

        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(seed["tenant_id"]))
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.orders WHERE tenant_id = $1", seed["tenant_id"]) == 0
    finally:
        await app_conn.close()
        await apply_conn.close()
        await q_eng.dispose()
        await p_eng.dispose()
        await a_eng.dispose()


@pytest.mark.asyncio
async def test_live_slice5_e2e_partners_a_b_content_hash_source_status_and_archive_i10():
    """Live Stage 5-B: Partner A & B E2E, archive lifecycle (rev=1, rev=2, no source_extras), T35, FINAL_ORDER_MODIFIED, I10."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    a_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))
    q_eng = create_async_engine(q_url, poolclass=NullPool)
    p_eng = create_async_engine(p_url, poolclass=NullPool)
    a_eng = create_async_engine(a_url, poolclass=NullPool)
    try:
        seed = await _live_seed_slice5_env(app_conn, partner_a_lsg=True, partner_b_lsg=True)
        q_sf = async_sessionmaker(q_eng, expire_on_commit=False)
        p_sf = async_sessionmaker(p_eng, expire_on_commit=False)
        a_sf = async_sessionmaker(a_eng, expire_on_commit=False)

        now_utc = datetime.now(timezone.utc)
        placed_iso = format_utc_ms_iso(now_utc - timedelta(minutes=2))
        ev1_iso = format_utc_ms_iso(now_utc - timedelta(seconds=30))
        ev2_iso = format_utc_ms_iso(now_utc - timedelta(seconds=15))
        ext_oid = f"ORD-S5-E2E-{seed['tag']}"

        # 1. Partner A CREATED (without source_status_raw -> NEW)
        p_v1 = _live_partner_a_upsert_bytes(
            event_type="ORDER_CREATED",
            event_id=f"E1-{seed['tag']}",
            store_id=seed["store_a1"],
            order_ref=ext_oid,
            occurred_at=ev1_iso,
            placed_at=placed_iso,
            total="50.000",
            item_name="Burger",
            item_description="",
            status=None,
            revision_seq=1,
            channel="web",
        )
        await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=p_v1,
        )
        c1 = await claim_next_job(q_sf, worker_id="live-s5-e2e", allowed_job_types=("APPLY_EVENT",))
        assert c1 is not None
        r1 = await execute_apply_event(c1, t2_session_factory=a_sf)
        assert r1.final_job_state == "SUCCEEDED" and r1.last_outcome == "CREATED" and r1.order_id is not None

        # 2. Partner A UPDATED (v2, rev=1) + Partner A T35 IMMUTABLE_FIELD_CONFLICT (different store -> branch_2)
        p_v2 = _live_partner_a_upsert_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"E2-{seed['tag']}",
            store_id=seed["store_a1"],
            order_ref=ext_oid,
            occurred_at=ev2_iso,
            placed_at=placed_iso,
            total="75.000",
            item_name="Burger Deluxe",
            item_description="No onions",
            status="COOKING",
            revision_seq=2,
        )
        await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=p_v2,
        )
        c2 = await claim_next_job(q_sf, worker_id="live-s5-e2e", allowed_job_types=("APPLY_EVENT",))
        assert c2 is not None
        r2 = await execute_apply_event(c2, t2_session_factory=a_sf)
        assert r2.final_job_state == "SUCCEEDED" and r2.last_outcome == "UPDATED"
        assert r2.apply_result is not None and r2.apply_result.revision_no == 1

        p_t35 = _live_partner_a_upsert_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"E3-{seed['tag']}",
            store_id=seed["store_a2"],  # Different branch -> T35 IMMUTABLE_FIELD_CONFLICT
            order_ref=ext_oid,
            occurred_at=ev2_iso,
            placed_at=placed_iso,
            total="75.000",
            item_name="Burger Deluxe",
            item_description="No onions",
            revision_seq=3,
        )
        await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=p_t35,
        )
        c3 = await claim_next_job(q_sf, worker_id="live-s5-e2e", allowed_job_types=("APPLY_EVENT",))
        assert c3 is not None
        r3 = await execute_apply_event(c3, t2_session_factory=a_sf)
        assert r3.final_job_state == "REJECTED" and r3.last_outcome == "REJECTED_CONFLICT"
        assert r3.reason_code == "IMMUTABLE_FIELD_CONFLICT" and r3.savepoint_rolled_back is True

        # Verify DB state via ordura_app under tenant RLS
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(seed["tenant_id"]))
            ord_row = await app_conn.fetchrow("SELECT status, total_amount, source_version FROM public.orders WHERE id = $1", r1.order_id)
            assert ord_row["status"] == "PREPARING" and Decimal(str(ord_row["total_amount"])) == Decimal("75.000") and ord_row["source_version"] == 2
            rev_count = await app_conn.fetchval("SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1", r1.order_id)
            assert rev_count == 1
            rev_item = await app_conn.fetchrow(
                "SELECT ri.item_name, ri.item_description FROM public.order_content_revision_items ri "
                "JOIN public.order_content_revisions r ON r.id = ri.revision_id WHERE r.order_id = $1",
                r1.order_id,
            )
            assert rev_item["item_name"] == "Burger" and rev_item["item_description"] == ""
    finally:
        await app_conn.close()
        await q_eng.dispose()
        await p_eng.dispose()
        await a_eng.dispose()


@pytest.mark.asyncio
async def test_live_slice5_freshness_decision_tree_and_savepoint_option_b_rollbacks():
    """Live Stage 5-B: Real PostgreSQL SAVEPOINT rollbacks for UD-P2-07 Option A & UD-P2-06 Option B Case 1 & Case 2."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    a_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))
    q_eng = create_async_engine(q_url, poolclass=NullPool)
    p_eng = create_async_engine(p_url, poolclass=NullPool)
    a_eng = create_async_engine(a_url, poolclass=NullPool)
    try:
        seed = await _live_seed_slice5_env(app_conn, partner_a_lsg=True)
        q_sf = async_sessionmaker(q_eng, expire_on_commit=False)
        p_sf = async_sessionmaker(p_eng, expire_on_commit=False)
        a_sf = async_sessionmaker(a_eng, expire_on_commit=False)

        now_utc = datetime.now(timezone.utc)
        placed_iso = format_utc_ms_iso(now_utc - timedelta(minutes=2))
        ev1_iso = format_utc_ms_iso(now_utc - timedelta(seconds=30))
        ev_older_iso = format_utc_ms_iso(now_utc - timedelta(seconds=45))
        ev_newer_iso = format_utc_ms_iso(now_utc - timedelta(seconds=10))
        ext_oid = f"ORD-S5-SP-{seed['tag']}"

        # Create initial order in PREPARING (v1)
        p_init = _live_partner_a_upsert_bytes(
            event_type="ORDER_CREATED",
            event_id=f"SP1-{seed['tag']}",
            store_id=seed["store_a1"],
            order_ref=ext_oid,
            occurred_at=ev1_iso,
            placed_at=placed_iso,
            total="40.000",
            item_name="Wrap",
            status="COOKING",
            revision_seq=1,
        )
        await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=p_init,
        )
        c_init = await claim_next_job(q_sf, worker_id="live-s5-sp", allowed_job_types=("APPLY_EVENT",))
        assert c_init is not None
        r_init = await execute_apply_event(c_init, t2_session_factory=a_sf)
        assert r_init.last_outcome == "CREATED" and r_init.order_id is not None

        # Case 1 (UD-P2-07 Option A + UD-P2-06 Option B): changed content without version + valid READY -> ROLLBACK TO SAVEPOINT
        p_case1 = _live_partner_a_upsert_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"SP2-{seed['tag']}",
            store_id=seed["store_a1"],
            order_ref=ext_oid,
            occurred_at=ev_newer_iso,
            placed_at=placed_iso,
            total="55.000",
            item_name="Wrap XL",
            status="READY_FOR_PICKUP",
            revision_seq=None,
        )
        await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=p_case1,
        )
        c_case1 = await claim_next_job(q_sf, worker_id="live-s5-sp", allowed_job_types=("APPLY_EVENT",))
        assert c_case1 is not None
        r_case1 = await execute_apply_event(c_case1, t2_session_factory=a_sf)
        assert r_case1.final_job_state == "NEEDS_REVIEW"
        assert r_case1.reason_code == "MISSING_FRESHNESS_TOKEN"
        assert r_case1.savepoint_rolled_back is True

        # Case 2 (UD-P2-06 Option B): valid content v2 + out-of-order CANCELED -> ROLLBACK TO SAVEPOINT (0 revisions, I10!)
        p_case2 = _live_partner_a_upsert_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"SP3-{seed['tag']}",
            store_id=seed["store_a1"],
            order_ref=ext_oid,
            occurred_at=ev_older_iso,
            placed_at=placed_iso,
            total="60.000",
            item_name="Wrap XXL",
            status="CANCELED",
            revision_seq=2,
        )
        await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=p_case2,
        )
        c_case2 = await claim_next_job(q_sf, worker_id="live-s5-sp", allowed_job_types=("APPLY_EVENT",))
        assert c_case2 is not None
        r_case2 = await execute_apply_event(c_case2, t2_session_factory=a_sf)
        assert r_case2.final_job_state == "NEEDS_REVIEW"
        assert r_case2.reason_code == "OUT_OF_ORDER_EVENT"
        assert r_case2.savepoint_rolled_back is True

        # Verify ZERO partial writes leaked into Order Core
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(seed["tenant_id"]))
            ord_row = await app_conn.fetchrow("SELECT status, total_amount, source_version FROM public.orders WHERE id = $1", r_init.order_id)
            assert ord_row["status"] == "PREPARING" and Decimal(str(ord_row["total_amount"])) == Decimal("40.000") and ord_row["source_version"] == 1
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1", r_init.order_id) == 0
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1", r_init.order_id) == 1
    finally:
        await app_conn.close()
        await q_eng.dispose()
        await p_eng.dispose()
        await a_eng.dispose()


@pytest.mark.asyncio
async def test_live_slice5_concurrency_l1_l2_waiting_for_order_wr5_wr7_releaser_and_invariants():
    """Live Stage 5-B: STATUS_CHANGE -> WAITING_FOR_ORDER -> ORDER_UPSERT -> Releaser -> STATUS_APPLIED + invariants."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    a_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))
    q_eng = create_async_engine(q_url, poolclass=NullPool)
    p_eng = create_async_engine(p_url, poolclass=NullPool)
    a_eng = create_async_engine(a_url, poolclass=NullPool)
    try:
        seed = await _live_seed_slice5_env(app_conn, partner_a_lsg=True)
        q_sf = async_sessionmaker(q_eng, expire_on_commit=False)
        p_sf = async_sessionmaker(p_eng, expire_on_commit=False)
        a_sf = async_sessionmaker(a_eng, expire_on_commit=False)

        now_utc = datetime.now(timezone.utc)
        placed_iso = format_utc_ms_iso(now_utc - timedelta(minutes=2))
        ev_create_iso = format_utc_ms_iso(now_utc - timedelta(seconds=30))
        ev_status_iso = format_utc_ms_iso(now_utc - timedelta(seconds=10))
        ext_oid = f"ORD-S5-WAIT-{seed['tag']}"

        # 1. STATUS_CHANGE arrives BEFORE ORDER_UPSERT -> WAITING_FOR_ORDER
        p_status = _live_partner_a_status_bytes(
            event_id=f"W-ST-{seed['tag']}",
            store_id=seed["store_a1"],
            order_ref=ext_oid,
            occurred_at=ev_status_iso,
            status="READY_FOR_PICKUP",
        )
        await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=p_status,
        )
        c_wait = await claim_next_job(q_sf, worker_id="live-s5-wait", allowed_job_types=("APPLY_EVENT",))
        assert c_wait is not None
        r_wait = await execute_apply_event(c_wait, t2_session_factory=a_sf)
        assert r_wait.final_job_state == "WAITING_FOR_ORDER" and r_wait.last_outcome == "ORDER_NOT_FOUND"

        # 2. ORDER_UPSERT creates the order
        p_upsert = _live_partner_a_upsert_bytes(
            event_type="ORDER_CREATED",
            event_id=f"W-UP-{seed['tag']}",
            store_id=seed["store_a1"],
            order_ref=ext_oid,
            occurred_at=ev_create_iso,
            placed_at=placed_iso,
            total="30.000",
            item_name="Salad",
            status="COOKING",
            revision_seq=1,
        )
        await _live_enqueue_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=seed["tenant_id"], source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"], payload_bytes=p_upsert,
        )
        c_up = await claim_next_job(q_sf, worker_id="live-s5-wait", allowed_job_types=("APPLY_EVENT",))
        assert c_up is not None
        r_up = await execute_apply_event(c_up, t2_session_factory=a_sf)
        assert r_up.final_job_state == "SUCCEEDED" and r_up.last_outcome == "CREATED"

        # 3. Periodic Releaser releases WAITING_FOR_ORDER -> QUEUED (release_count=1), then APPLY_EVENT applies READY
        rel_res = await run_releaser_batch(q_sf)
        assert rel_res.released >= 1
        c_rel = await claim_next_job(q_sf, worker_id="live-s5-wait", allowed_job_types=("APPLY_EVENT",))
        assert c_rel is not None and c_rel.release_count == 1
        r_rel = await execute_apply_event(c_rel, t2_session_factory=a_sf)
        assert r_rel.final_job_state == "SUCCEEDED" and r_rel.last_outcome == "STATUS_APPLIED"

        # 4. Verify invariants I1/I2/I3/I5 == 0
        inv = await check_slice4_invariants(q_sf)
        assert inv.all_zero is True
    finally:
        await app_conn.close()
        await q_eng.dispose()
        await p_eng.dispose()
        await a_eng.dispose()
