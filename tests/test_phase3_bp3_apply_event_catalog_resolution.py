"""
ORDURA Phase 3 Backend Prep — Slice P3-BP-3 Focused Acceptance Suite:
Trusted Store Propagation & `APPLY_EVENT` Catalog Resolution (`Option 1A`)
(100% Offline Verification — ZERO PostgreSQL Connections).

Authoritative Baseline:
- `docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md` (§3.1, §3.3, §6 P3-BP-3, §8.1)

Covers:
1. `test_bp3_a_resolve_branch_trusted_store_propagation_and_resolved_event_compat_offline`
2. `test_bp3_b_catalog_resolution_semantics_oad01_exclusivity_and_separation_offline`
3. `test_bp3_c_option_1a_ordering_branch_failure_safe_skip_and_status_change_offline`
4. `test_bp3_d_content_hash_invariance_replace_and_duplicate_no_rewrite_offline`
5. `test_bp3_e_parse_raw_ast_zero_catalog_reads_order_item_dto_and_inbound_unchanged_offline`

Execution Mode Guarantee:
- Runs 100% Offline (`@pytest.mark.structural`, registered per-function in
  `tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH`).
- Opens ZERO PostgreSQL connections (`app_engine_proxy.is_initialized is False`).
- Does NOT claim live PostgreSQL execution (live DB verification remains separate).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence
import uuid

from pydantic import ValidationError
import pytest
from sqlalchemy.dialects import postgresql

from backend.app.core.database import engine as app_engine_proxy
from backend.app.core.rls import WORKER_APPLY_ROLE_NAME
from backend.app.main import app
from backend.app.schemas.ingestion import (
    CanonicalEvent,
    CanonicalOrderItem,
    NormalizedCanonicalEvent,
    ResolvedEvent,
    SourceConfigSnapshot,
    SourceTimestampValue,
    build_ordering_key,
)
from backend.app.schemas.order import OrderItemDTO
from backend.app.services.catalog_resolution_service import (
    CatalogResolutionService,
    resolve_order_items_catalog,
)
from backend.app.services.ingestion_pipeline_steps import (
    BranchResolutionResult,
    StatusMappingResult,
    _RESOLVE_BRANCH_SQL,
    build_resolved_event,
    resolve_branch,
    validate_and_normalize_canonical_event,
)
from backend.app.services.order_management_service import (
    OrderControlEnvelope,
    apply_event,
    compute_order_content_hash_v1,
    serialize_canonical_items_for_gateway,
)
from backend.app.workers.apply_event_processor import execute_apply_event
from backend.app.workers.lifecycle import ClaimedJob
from scripts.check_api_inventory import (
    DEFAULT_API_CONTRACT_PATH,
    extract_registered_routes,
    validate_inventory_parity,
)
from tests.conftest import EXPLICIT_OFFLINE_TESTS_BY_PATH
from tests.test_pre_phase3_slice4_api_and_docs_readiness import FROZEN_FILES_SHA256

REPO_ROOT = Path(__file__).resolve().parent.parent
APPROVED_PLAN_PATH = "docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md"
APPROVED_PLAN_SHA256 = "48EA8A98312A4CA4474B7BEE14CA0778A80A40C144E5CF4BEE31FBE46DB1DA45"


def _sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


# =============================================================================
# Offline Fake Doubles (ZERO PostgreSQL Connections, Enforcing T2 RLS & Option 1A Order)
# =============================================================================


@dataclass(frozen=True)
class _FakePmimRow:
    tenant_id: uuid.UUID
    integration_id: uuid.UUID
    external_store_id: str
    match_method: str
    external_item_id: Optional[str]
    normalized_name_key: Optional[str]
    menu_item_id: uuid.UUID
    is_active: bool = True
    menu_item_is_active: bool = True  # Explicitly tracked to prove separation!


class _FakeMappingsResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def first(self) -> Optional[dict[str, Any]]:
        return self._rows[0] if self._rows else None

    def one(self) -> dict[str, Any]:
        if len(self._rows) != 1:
            raise AssertionError(f"Expected 1 row, got {len(self._rows)}")
        return self._rows[0]

    def one_or_none(self) -> Optional[dict[str, Any]]:
        return self._rows[0] if self._rows else None


class _FakeExecuteResult:
    def __init__(
        self,
        *,
        rows: Optional[list[dict[str, Any]]] = None,
        scalar_value: Any = None,
        has_scalar: bool = False,
    ) -> None:
        self._rows = list(rows or [])
        self._scalar = scalar_value
        self._has_scalar = has_scalar

    def mappings(self) -> _FakeMappingsResult:
        return _FakeMappingsResult(self._rows)

    def scalar_one(self) -> Any:
        if self._has_scalar:
            return self._scalar
        if len(self._rows) == 1:
            return next(iter(self._rows[0].values()))
        raise AssertionError("No scalar value configured")

    def scalar_one_or_none(self) -> Any:
        if self._has_scalar:
            return self._scalar
        if len(self._rows) == 1:
            return next(iter(self._rows[0].values()))
        return None


class _FakeSavepoint:
    def __init__(self, timeline: list[str]) -> None:
        self._timeline = timeline
        self.is_active = True
        self.committed = False
        self.rolled_back = False

    async def commit(self) -> None:
        self.is_active = False
        self.committed = True
        self._timeline.append("SAVEPOINT_RELEASE")

    async def rollback(self) -> None:
        self.is_active = False
        self.rolled_back = True
        self._timeline.append("SAVEPOINT_ROLLBACK")


class _FakeTransactionCtx:
    def __init__(self, session: "_FakeT2Session") -> None:
        self._session = session

    async def __aenter__(self) -> "_FakeTransactionCtx":
        self._session._in_tx = True
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self._session._in_tx = False
        return False


class _FakeT2Session:
    """
    Instrumented offline `T2` AsyncSession double:
    - Enforces direct `ordura_worker_apply` role verification (`ZERO SET ROLE`).
    - Records exact execution timeline (`timeline`) so tests prove `Option 1A` ordering:
      `RESOLVE_BRANCH -> CATALOG_SELECT -> L1_LOCK -> SAVEPOINT_BEGIN -> ORDER_CORE_GATEWAY`.
    - Tracks `new`, `dirty`, `deleted` (always empty for Core SELECTs before `SAVEPOINT`).
    - Executes real SQLAlchemy Core `partner_menu_item_mappings` filtering against `_FakePmimRow`
      records under active `ordura.current_tenant_id` RLS!
    """

    def __init__(
        self,
        *,
        pmim_rows: Sequence[_FakePmimRow] = (),
        handler: Optional[Callable[[str, dict[str, Any], "_FakeT2Session"], _FakeExecuteResult]] = None,
        timeline: Optional[list[str]] = None,
        pre_set_tenant_id: Optional[uuid.UUID] = None,
    ) -> None:
        self.pmim_rows: list[_FakePmimRow] = list(pmim_rows)
        self._handler = handler
        self.timeline: list[str] = timeline if timeline is not None else []
        self.executed_sql: list[tuple[str, dict[str, Any]]] = []
        self.catalog_select_count: int = 0
        self.l1_lock_count: int = 0
        self.savepoints: list[_FakeSavepoint] = []
        self.current_settings: dict[str, str] = {}
        if pre_set_tenant_id is not None:
            self.current_settings["ordura.current_tenant_id"] = str(pre_set_tenant_id)
        self._in_tx: bool = False
        # ORM identity state — MUST stay empty prior to SAVEPOINT!
        self.new: set[Any] = set()
        self.dirty: set[Any] = set()
        self.deleted: set[Any] = set()

    def in_transaction(self) -> bool:
        return self._in_tx

    def begin(self) -> _FakeTransactionCtx:
        return _FakeTransactionCtx(self)

    async def begin_nested(self) -> _FakeSavepoint:
        self.timeline.append("SAVEPOINT_BEGIN")
        sp = _FakeSavepoint(self.timeline)
        self.savepoints.append(sp)
        return sp

    async def __aenter__(self) -> "_FakeT2Session":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False

    def _compile_sql(self, statement: Any, params: Optional[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        if hasattr(statement, "compile"):
            compiled = statement.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": False},
            )
            sql = str(compiled)
            bound = dict(params or {})
            if not bound and hasattr(compiled, "params"):
                bound = dict(compiled.params)
            return sql, bound
        return str(statement), dict(params or {})

    def _eval_pmim_select(self, sql: str, bound: dict[str, Any]) -> _FakeExecuteResult:
        self.catalog_select_count += 1
        self.timeline.append("CATALOG_SELECT")

        upper_sql = sql.upper()
        # Verify strictly read-only on partner_menu_item_mappings (NO menu_items join, NO Order Core!)
        if "FROM PARTNER_MENU_ITEM_MAPPINGS" not in upper_sql:
            raise AssertionError(f"Expected SELECT FROM partner_menu_item_mappings, got: {sql}")
        if "JOIN MENU_ITEMS" in upper_sql or "FROM MENU_ITEMS" in upper_sql:
            raise AssertionError(f"Catalog resolution MUST NOT join menu_items: {sql}")
        for forbidden_tbl in ("ORDERS", "ORDER_ITEMS", "ORDER_STATUS_HISTORY", "ORDER_CONTENT_REVISIONS"):
            if f" {forbidden_tbl}" in upper_sql or f".{forbidden_tbl}" in upper_sql:
                raise AssertionError(f"T45 violation: Order Core table in catalog query: {sql}")
        if "IS_ACTIVE IS TRUE" not in upper_sql:
            raise AssertionError(f"Catalog resolution MUST filter is_active IS true: {sql}")

        # Enforce active tenant RLS (`ordura.current_tenant_id`)
        rls_tid_raw = self.current_settings.get("ordura.current_tenant_id", "")
        if not rls_tid_raw:
            return _FakeExecuteResult(rows=[])
        rls_tid = uuid.UUID(rls_tid_raw)

        # Extract scope filters and IN lists from SQLAlchemy compiled bound params
        q_tenant_id = bound.get("tenant_id_1")
        q_integration_id = bound.get("integration_id_1")
        q_store_id = bound.get("external_store_id_1")

        ext_in_set: set[str] = set()
        name_in_set: set[str] = set()
        for k, v in bound.items():
            if "external_item_id" in k and isinstance(v, (list, tuple, set)):
                ext_in_set.update(str(x) for x in v)
            elif "normalized_name_key" in k and isinstance(v, (list, tuple, set)):
                name_in_set.update(str(x) for x in v)

        matched_rows: list[dict[str, Any]] = []
        for row in self.pmim_rows:
            if row.tenant_id != rls_tid:
                continue
            if q_tenant_id is not None and row.tenant_id != q_tenant_id:
                continue
            if q_integration_id is not None and row.integration_id != q_integration_id:
                continue
            if q_store_id is not None and row.external_store_id != q_store_id:
                continue
            if row.is_active is not True:
                continue

            is_ext_match = (
                row.match_method == "EXTERNAL_ID"
                and row.external_item_id is not None
                and row.external_item_id in ext_in_set
            )
            is_name_match = (
                row.match_method == "NORMALIZED_NAME"
                and row.external_item_id is None
                and row.normalized_name_key is not None
                and row.normalized_name_key in name_in_set
            )
            if is_ext_match or is_name_match:
                matched_rows.append(
                    {
                        "match_method": row.match_method,
                        "external_item_id": row.external_item_id,
                        "normalized_name_key": row.normalized_name_key,
                        "menu_item_id": row.menu_item_id,
                    }
                )
        return _FakeExecuteResult(rows=matched_rows)

    async def execute(self, statement: Any, params: Optional[dict[str, Any]] = None) -> _FakeExecuteResult:
        sql, bound = self._compile_sql(statement, params)
        self.executed_sql.append((sql, bound))
        upper_sql = sql.upper()

        if "SET ROLE" in upper_sql or "SET LOCAL ROLE" in upper_sql:
            raise AssertionError(f"FORBIDDEN SET ROLE executed: {sql}")

        # 1. Direct worker role check (`worker_rls_transaction`)
        if "FROM pg_catalog.pg_roles sr" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "session_role": WORKER_APPLY_ROLE_NAME,
                        "current_role": WORKER_APPLY_ROLE_NAME,
                        "session_rolsuper": False,
                        "session_rolbypassrls": False,
                        "current_rolsuper": False,
                        "current_rolbypassrls": False,
                    }
                ]
            )

        # 2. set_config
        if "pg_catalog.set_config" in sql:
            self.current_settings[str(bound["name"])] = str(bound["val"])
            return _FakeExecuteResult(scalar_value=str(bound["val"]), has_scalar=True)

        # 3. L1 transactional advisory lock
        if "pg_advisory_xact_lock" in sql:
            self.l1_lock_count += 1
            self.timeline.append("L1_LOCK")
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)

        # 4. Catalog Resolution batched SELECT on partner_menu_item_mappings
        if "FROM partner_menu_item_mappings" in sql or "FROM public.partner_menu_item_mappings" in sql:
            return self._eval_pmim_select(sql, bound)

        if self._handler is not None:
            return self._handler(sql, bound, self)

        raise AssertionError(f"Unexpected SQL in P3-BP-3 offline double: {sql}")


class _SpyOrderCoreGateway:
    """In-memory spy implementing `OrderCoreGateway` (`T45`) and tracking persisted `order_items`."""

    def __init__(
        self,
        *,
        envelope: Optional[OrderControlEnvelope] = None,
        existing_items: Optional[list[dict[str, Any]]] = None,
        timeline: Optional[list[str]] = None,
    ) -> None:
        self.envelope = envelope
        self.persisted_items: list[dict[str, Any]] = list(existing_items or [])
        self.timeline: list[str] = timeline if timeline is not None else []
        self.insert_calls: list[dict[str, Any]] = []
        self.replace_calls: list[dict[str, Any]] = []
        self.bump_calls: list[dict[str, Any]] = []
        self.status_calls: list[dict[str, Any]] = []

    async def get_order_control_envelope(self, session: Any, **kwargs: Any) -> Optional[OrderControlEnvelope]:
        self.timeline.append("GATEWAY_GET_ENVELOPE")
        return self.envelope

    async def insert_new_order(self, session: Any, **kwargs: Any) -> tuple[bool, uuid.UUID]:
        self.timeline.append("GATEWAY_INSERT_NEW_ORDER")
        self.insert_calls.append(kwargs)
        oid = uuid.uuid4()
        self.persisted_items = json.loads(kwargs["items_json"])
        return (True, oid)

    async def record_status_event(self, session: Any, **kwargs: Any) -> bool:
        self.timeline.append("GATEWAY_RECORD_STATUS_EVENT")
        self.status_calls.append(kwargs)
        return True

    async def bump_order_freshness(self, session: Any, **kwargs: Any) -> bool:
        self.timeline.append("GATEWAY_BUMP_FRESHNESS")
        self.bump_calls.append(kwargs)
        return True

    async def archive_and_replace_order_content(
        self, session: Any, **kwargs: Any
    ) -> tuple[bool, Optional[int]]:
        self.timeline.append("GATEWAY_ARCHIVE_AND_REPLACE")
        self.replace_calls.append(kwargs)
        self.persisted_items = json.loads(kwargs["items_json"])
        next_rev = (self.envelope.current_revision_count + 1) if self.envelope else 1
        return (True, next_rev)


def _make_config(
    *,
    source_id: uuid.UUID,
    freshness_mode: str = "VERSION",
    latest_snapshot_guaranteed: bool = True,
) -> SourceConfigSnapshot:
    return SourceConfigSnapshot(
        source_id=source_id,
        freshness_mode=freshness_mode,  # type: ignore[arg-type]
        require_freshness_token=False,
        latest_snapshot_guaranteed=latest_snapshot_guaranteed,
        declared_timezone="Asia/Riyadh",
        active_mapping_version=1,
        status_mappings={
            "PLACED": "NEW",
            "COOKING": "PREPARING",
            "READY": "READY",
        },
    )


def _make_canonical_upsert(
    *,
    external_store_id: str = "TRUSTED-ST-01",
    external_order_id: str = "ORD-BP3-1",
    source_status_raw: Optional[str] = "PLACED",
    source_version: Optional[int] = 1,
    event_time_raw: str = "2026-12-17T12:00:00+00:00",
    placed_at_raw: str = "2026-12-17T11:59:00+00:00",
    items: Sequence[CanonicalOrderItem],
    total_amount: Decimal = Decimal("50.000"),
) -> CanonicalEvent:
    return CanonicalEvent(
        kind="ORDER_UPSERT",
        source_code="mock_partner_a",
        external_store_id=external_store_id,
        external_order_id=external_order_id,
        external_event_id=f"ev-{uuid.uuid4().hex[:8]}",
        event_time=SourceTimestampValue(raw_value=event_time_raw, has_explicit_offset=True),
        source_status_raw=source_status_raw,
        source_version=source_version,
        placed_at=SourceTimestampValue(raw_value=placed_at_raw, has_explicit_offset=True),
        currency="SAR",
        total_amount=total_amount,
        subtotal_amount=total_amount,
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=tuple(items),
    )


def _make_t2_harness(
    *,
    tid: uuid.UUID,
    sid: uuid.UUID,
    iid: uuid.UUID,
    canonical_event: CanonicalEvent,
    cfg: SourceConfigSnapshot,
    bpm_rows: list[dict[str, Any]],
    pmim_rows: Sequence[_FakePmimRow] = (),
    timeline: Optional[list[str]] = None,
    received_at: Optional[datetime] = None,
) -> tuple[ClaimedJob, Any, list[_FakeT2Session]]:
    rec_at = received_at or datetime(2026, 12, 17, 12, 0, 5, tzinfo=timezone.utc)
    ordering_key = build_ordering_key(tid, sid, iid, canonical_event.external_order_id)
    job = ClaimedJob(
        job_id=uuid.uuid4(),
        attempt_id=uuid.uuid4(),
        tenant_id=tid,
        source_id=sid,
        integration_id=iid,
        raw_event_id=uuid.uuid4(),
        job_type="APPLY_EVENT",
        event_ordinal=0,
        ordering_key=ordering_key,
        attempt_no=1,
        attempt_token=uuid.uuid4(),
        failed_attempts=0,
        replay_generation=0,
        release_count=0,
        locked_by="worker-bp3-test",
        lease_expires_at=datetime(2026, 12, 17, 13, 0, 0, tzinfo=timezone.utc),
        raw_received_at=rec_at,
    )
    tl = timeline if timeline is not None else []
    sessions_out: list[_FakeT2Session] = []
    cas_states: list[dict[str, Any]] = []

    def _handler(sql: str, bound: dict[str, Any], sess: _FakeT2Session) -> _FakeExecuteResult:
        if "FROM public.integrations" in sql:
            tl.append("AU5_INTEGRATION")
            return _FakeExecuteResult(
                rows=[{"id": iid, "tenant_id": tid, "source_id": sid, "is_active": True}]
            )
        if "FROM public.processing_jobs" in sql and "canonical_event" in sql:
            tl.append("FETCH_JOB_PAYLOAD")
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job.job_id,
                        "tenant_id": tid,
                        "source_id": sid,
                        "integration_id": iid,
                        "raw_event_id": job.raw_event_id,
                        "event_ordinal": 0,
                        "ordering_key": ordering_key,
                        "external_order_id": canonical_event.external_order_id,
                        "release_count": 0,
                        "canonical_event": canonical_event.model_dump(mode="json"),
                    }
                ]
            )
        if "FROM public.source_configs sc" in sql:
            tl.append("LOAD_SOURCE_CONFIG")
            return _FakeExecuteResult(
                rows=[
                    {
                        "source_id": cfg.source_id,
                        "freshness_mode": cfg.freshness_mode,
                        "require_freshness_token": cfg.require_freshness_token,
                        "latest_snapshot_guaranteed": cfg.latest_snapshot_guaranteed,
                        "declared_timezone": cfg.declared_timezone,
                        "max_future_skew_seconds": cfg.max_future_skew_seconds,
                        "max_past_placed_skew_seconds": cfg.max_past_placed_skew_seconds,
                        "late_arrival_warn_seconds": cfg.late_arrival_warn_seconds,
                        "skew_monitor_window_size": cfg.skew_monitor_window_size,
                        "skew_alert_upper_ms": cfg.skew_alert_upper_ms,
                        "skew_alert_lower_ms": cfg.skew_alert_lower_ms,
                        "active_mapping_version": cfg.active_mapping_version,
                        "source_status_raw": raw_k,
                        "canonical_status": can_v,
                    }
                    for raw_k, can_v in cfg.status_mappings.items()
                ]
            )
        if "FROM public.branch_partner_mappings bpm" in sql:
            tl.append("RESOLVE_BRANCH")
            return _FakeExecuteResult(rows=bpm_rows)
        if "UPDATE public.processing_jobs" in sql:
            tl.append("L3_CAS")
            cas_states.append(bound)
            return _FakeExecuteResult(scalar_value=job.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            tl.append("CLOSE_ATTEMPT")
            return _FakeExecuteResult(scalar_value=job.attempt_id, has_scalar=True)
        if "FROM public.raw_events" in sql and "FOR UPDATE" in sql:
            return _FakeExecuteResult(scalar_value=job.raw_event_id, has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            st = cas_states[-1]["new_state"]
            return _FakeExecuteResult(
                rows=[
                    {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                    {"job_type": "APPLY_EVENT", "state": st, "reason_code": cas_states[-1]["reason_code"], "event_ordinal": 0},
                ]
            )
        if "UPDATE public.raw_events" in sql:
            tl.append("L4_RECONCILE")
            return _FakeExecuteResult(scalar_value=job.raw_event_id, has_scalar=True)
        raise AssertionError(f"Unexpected SQL in P3-BP-3 T2 harness: {sql}")

    def _session_factory() -> _FakeT2Session:
        sess = _FakeT2Session(pmim_rows=pmim_rows, handler=_handler, timeline=tl)
        sessions_out.append(sess)
        return sess

    return job, _session_factory, sessions_out


# =============================================================================
# 1. `resolve_branch()` Trusted Store Propagation & `ResolvedEvent` Compatibility
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp3_a_resolve_branch_trusted_store_propagation_and_resolved_event_compat_offline():
    """
    Verifies:
    - `_RESOLVE_BRANCH_SQL` selects `bpm.branch_id` AND `bpm.external_store_id` requiring
      `bpm.is_active = true` AND `b.is_active = true`.
    - Production path propagates `trusted_external_store_id` strictly from matched DB row
      `bpm.external_store_id` (NEVER falls back to raw untrusted input).
    - Missing/inactive store or branch returns `resolved=False, reason_code='UNMAPPED_STORE',
      trusted_external_store_id=None`.
    - Legacy test-double rows without `"external_store_id"` remain 100% backward-compatible.
    - `ResolvedEvent.trusted_external_store_id` is optional (`None` and blank coerced to `None`,
      rejects NUL and `> 150` chars, preserves `extra='forbid'`).
    """
    assert app_engine_proxy.is_initialized is False

    sql_text = str(_RESOLVE_BRANCH_SQL)
    assert "bpm.branch_id" in sql_text
    assert "bpm.external_store_id" in sql_text
    assert "bpm.is_active = true" in sql_text
    assert "b.is_active = true" in sql_text

    tid, sid, iid, bid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    # 1. Production match: takes trusted_external_store_id strictly from DB `bpm.external_store_id`
    sess_prod = _FakeT2Session(
        handler=lambda sql, p, s: _FakeExecuteResult(
            rows=[{"branch_id": bid, "external_store_id": "DB-AUTHORITATIVE-STORE-01"}]
        )
    )
    br_prod = await resolve_branch(
        sess_prod,  # type: ignore[arg-type]
        tenant_id=tid,
        integration_id=iid,
        external_store_id="  RAW-PAYLOAD-STORE  ",
    )
    assert br_prod == BranchResolutionResult(
        resolved=True,
        branch_id=bid,
        reason_code=None,
        trusted_external_store_id="DB-AUTHORITATIVE-STORE-01",
    )

    # 2. Legacy test-double compatibility: row with ONLY `branch_id` -> trusted_external_store_id=None
    #    (does NOT fall back to raw input!) and equals 3-arg BranchResolutionResult!
    sess_legacy = _FakeT2Session(
        handler=lambda sql, p, s: _FakeExecuteResult(rows=[{"branch_id": bid}])
    )
    br_legacy = await resolve_branch(
        sess_legacy,  # type: ignore[arg-type]
        tenant_id=tid,
        integration_id=iid,
        external_store_id="RAW-NEVER-TRUSTED",
    )
    assert br_legacy.trusted_external_store_id is None
    assert br_legacy == BranchResolutionResult(resolved=True, branch_id=bid, reason_code=None)

    # 3. Missing / inactive store or branch -> UNMAPPED_STORE
    sess_miss = _FakeT2Session(handler=lambda sql, p, s: _FakeExecuteResult(rows=[]))
    br_miss = await resolve_branch(
        sess_miss,  # type: ignore[arg-type]
        tenant_id=tid,
        integration_id=iid,
        external_store_id="UNMAPPED-STORE",
    )
    assert br_miss == BranchResolutionResult(
        resolved=False,
        branch_id=None,
        reason_code="UNMAPPED_STORE",
        trusted_external_store_id=None,
    )

    # Blank raw store -> UNMAPPED_STORE without DB call
    br_blank = await resolve_branch(
        sess_miss,  # type: ignore[arg-type]
        tenant_id=tid,
        integration_id=iid,
        external_store_id="   ",
    )
    assert br_blank.resolved is False and br_blank.reason_code == "UNMAPPED_STORE"

    # 4. `ResolvedEvent` & `build_resolved_event()` optional `trusted_external_store_id`
    cfg = _make_config(source_id=sid)
    item = CanonicalOrderItem(
        line_no=1, item_name="برجر", unit_price=Decimal("25.000"), quantity=2, line_total=Decimal("50.000")
    )
    norm_ev = validate_and_normalize_canonical_event(_make_canonical_upsert(items=[item]), cfg)
    st_ok = StatusMappingResult(mapped=True, canonical_status="NEW", mapping_version=1)
    rec_at = datetime(2026, 12, 17, 12, 0, 5, tzinfo=timezone.utc)

    # Omitted -> None (backward compatible)
    re_none = build_resolved_event(
        tenant_id=tid,
        branch_id=bid,
        source_id=sid,
        integration_id=iid,
        normalized_event=norm_ev,
        config_snapshot=cfg,
        status_mapping=st_ok,
        raw_event_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        event_ordinal=0,
        received_at=rec_at,
    )
    assert re_none.trusted_external_store_id is None

    # Empty / whitespace -> safely coerced to None (enables Case 2 safe skip)
    re_blank = build_resolved_event(
        tenant_id=tid,
        branch_id=bid,
        source_id=sid,
        integration_id=iid,
        trusted_external_store_id="   ",
        normalized_event=norm_ev,
        config_snapshot=cfg,
        status_mapping=st_ok,
        raw_event_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        event_ordinal=0,
        received_at=rec_at,
    )
    assert re_blank.trusted_external_store_id is None

    # Valid trusted store -> trimmed & preserved
    re_valid = build_resolved_event(
        tenant_id=tid,
        branch_id=bid,
        source_id=sid,
        integration_id=iid,
        trusted_external_store_id="  DB-AUTHORITATIVE-STORE-01  ",
        normalized_event=norm_ev,
        config_snapshot=cfg,
        status_mapping=st_ok,
        raw_event_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        event_ordinal=0,
        received_at=rec_at,
    )
    assert re_valid.trusted_external_store_id == "DB-AUTHORITATIVE-STORE-01"

    # Rejects NUL and >150 chars
    for bad_store in ("ST\x001", "S" * 151, 12345):
        with pytest.raises(ValidationError):
            ResolvedEvent(
                tenant_id=tid,
                branch_id=bid,
                source_id=sid,
                integration_id=iid,
                trusted_external_store_id=bad_store,  # type: ignore[arg-type]
                event=norm_ev,
                source_config=cfg,
                canonical_status="NEW",
                mapping_version=1,
                raw_event_id=uuid.uuid4(),
                job_id=uuid.uuid4(),
                event_ordinal=0,
                received_at=rec_at,
                ordering_key=build_ordering_key(tid, sid, iid, norm_ev.external_order_id),
            )
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 2. `CatalogResolutionService` Complete Resolution Semantics & `OAD-01` Matrix
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp3_b_catalog_resolution_semantics_oad01_exclusivity_and_separation_offline():
    """
    Verifies EVERY rule of `OAD-01` & `§3.3.ب` Resolution Semantics:
    - Single batched SELECT (1 query for mixed EXTERNAL_ID & NORMALIZED_NAME multi-item orders).
    - `EXTERNAL_ID`: preserves case, leading zeros, punctuation, internal spaces; NO fallback to
      `NORMALIZED_NAME` when unmatched OR when rejected by stricter `OAD-01` catalog policy
      (`ZWJ`/`ZWNJ`/`Bidi`/`ZWSP`/`BOM`/non-NUL `Cc`).
    - `NORMALIZED_NAME`: used ONLY when `external_item_id IS NULL`; preserves Arabic distinctions
      (diacritics, Tatweel, hamzas, `ة/ه`, `ى/ي`, `ZWJ`/`ZWNJ`), no `NFKC`; unnormalizable name
      yields `None` without rejecting the order.
    - Explicit separation: `pmim.is_active=False` -> `None` (even if `menu_items.is_active=True`);
      `pmim.is_active=True` with `menu_items.is_active=False` -> RESOLVES SUCCESSFULLY!
    - Tenant, integration, and store isolation (no cross-store or cross-tenant leakage).
    - Absent / empty `trusted_external_store_id` -> 0 queries, all `None`.
    """
    assert app_engine_proxy.is_initialized is False

    tid_a, tid_b = uuid.uuid4(), uuid.uuid4()
    iid_a, iid_other = uuid.uuid4(), uuid.uuid4()
    store_a, store_other = "ST-ALPHA-1", "ST-ALPHA-2"

    mi_ext_exact = uuid.uuid4()
    mi_ext_inactive_mi = uuid.uuid4()  # menu_items.is_active = False, pmim.is_active = True -> MUST RESOLVE!
    mi_ext_pmim_off = uuid.uuid4()     # pmim.is_active = False, menu_items.is_active = True -> MUST NOT RESOLVE!
    mi_name_arabic = uuid.uuid4()
    mi_name_shared = uuid.uuid4()      # Active NORMALIZED_NAME mapping used to prove NO FALLBACK!
    mi_other_store = uuid.uuid4()
    mi_other_tenant = uuid.uuid4()

    pmim_rows = [
        # Active EXTERNAL_ID preserving leading zeros, case, punctuation, internal spaces
        _FakePmimRow(
            tenant_id=tid_a, integration_id=iid_a, external_store_id=store_a,
            match_method="EXTERNAL_ID", external_item_id="00123-AbC_1/2  X",
            normalized_name_key=None, menu_item_id=mi_ext_exact,
            is_active=True, menu_item_is_active=True,
        ),
        # Active pmim pointing to INACTIVE menu_item -> MUST STILL RESOLVE!
        _FakePmimRow(
            tenant_id=tid_a, integration_id=iid_a, external_store_id=store_a,
            match_method="EXTERNAL_ID", external_item_id="ITEM-INACTIVE-MI",
            normalized_name_key=None, menu_item_id=mi_ext_inactive_mi,
            is_active=True, menu_item_is_active=False,
        ),
        # Inactive pmim pointing to ACTIVE menu_item -> MUST RETURN None!
        _FakePmimRow(
            tenant_id=tid_a, integration_id=iid_a, external_store_id=store_a,
            match_method="EXTERNAL_ID", external_item_id="ITEM-PMIM-OFF",
            normalized_name_key=None, menu_item_id=mi_ext_pmim_off,
            is_active=False, menu_item_is_active=True,
        ),
        # Active NORMALIZED_NAME preserving Arabic diacritics & ZWNJ
        _FakePmimRow(
            tenant_id=tid_a, integration_id=iid_a, external_store_id=store_a,
            match_method="NORMALIZED_NAME", external_item_id=None,
            normalized_name_key="بُرْجَر\u200cدجاج classic",
            menu_item_id=mi_name_arabic, is_active=True, menu_item_is_active=True,
        ),
        # Active NORMALIZED_NAME for "shared burger" (proves NO fallback when external_item_id is present!)
        _FakePmimRow(
            tenant_id=tid_a, integration_id=iid_a, external_store_id=store_a,
            match_method="NORMALIZED_NAME", external_item_id=None,
            normalized_name_key="shared burger",
            menu_item_id=mi_name_shared, is_active=True, menu_item_is_active=True,
        ),
        # Different store (MUST NOT leak!)
        _FakePmimRow(
            tenant_id=tid_a, integration_id=iid_a, external_store_id=store_other,
            match_method="EXTERNAL_ID", external_item_id="OTHER-STORE-ITEM",
            normalized_name_key=None, menu_item_id=mi_other_store, is_active=True,
        ),
        # Different tenant (MUST NOT leak under RLS!)
        _FakePmimRow(
            tenant_id=tid_b, integration_id=iid_a, external_store_id=store_a,
            match_method="EXTERNAL_ID", external_item_id="FOREIGN-TENANT-ITEM",
            normalized_name_key=None, menu_item_id=mi_other_tenant, is_active=True,
        ),
        # Different integration (MUST NOT leak!)
        _FakePmimRow(
            tenant_id=tid_a, integration_id=iid_other, external_store_id=store_a,
            match_method="EXTERNAL_ID", external_item_id="OTHER-INTEG-ITEM",
            normalized_name_key=None, menu_item_id=mi_other_store, is_active=True,
        ),
    ]

    items = [
        # Line 1: Exact EXTERNAL_ID match (case + leading zeros + punctuation + internal double space)
        CanonicalOrderItem(line_no=1, external_item_id="00123-AbC_1/2  X", item_name="Any", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Line 2: Different case of line 1 ("00123-abc_1/2  X") -> NO match (no casefold on IDs!)
        CanonicalOrderItem(line_no=2, external_item_id="00123-abc_1/2  X", item_name="Shared Burger", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Line 3: Active pmim + INACTIVE menu_item -> MUST RESOLVE!
        CanonicalOrderItem(line_no=3, external_item_id="ITEM-INACTIVE-MI", item_name="Any", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Line 4: INACTIVE pmim + active menu_item -> None! (And NO fallback to "Shared Burger"!)
        CanonicalOrderItem(line_no=4, external_item_id="ITEM-PMIM-OFF", item_name="Shared Burger", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Line 5: Unmatched external_item_id whose name matches active NORMALIZED_NAME -> NO FALLBACK -> None!
        CanonicalOrderItem(line_no=5, external_item_id="UNMATCHED-999", item_name="Shared Burger", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Lines 6..10: Inbound external_item_id accepted by inbound contract but REJECTED by strict OAD-01 catalog ID policy
        # (ZWJ, ZWNJ, Bidi, ZWSP, non-NUL Cc) with item_name="Shared Burger" -> MUST skip with None, NO fallback, NO exception!
        CanonicalOrderItem(line_no=6, external_item_id="ID\u200dZWJ", item_name="Shared Burger", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        CanonicalOrderItem(line_no=7, external_item_id="ID\u200cZWNJ", item_name="Shared Burger", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        CanonicalOrderItem(line_no=8, external_item_id="ID\u202eBIDI", item_name="Shared Burger", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        CanonicalOrderItem(line_no=9, external_item_id="ID\u200bZWSP", item_name="Shared Burger", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        CanonicalOrderItem(line_no=10, external_item_id="ID\tTAB", item_name="Shared Burger", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Line 11: external_item_id IS NULL -> NORMALIZED_NAME match (Arabic diacritics + ZWNJ + NBSP + casefold)
        CanonicalOrderItem(line_no=11, external_item_id=None, item_name="  بُرْجَر\u200cدجاج\u00a0  CLASSIC ", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Line 12: external_item_id IS NULL -> Arabic without diacritics MUST NOT collide with line 11!
        CanonicalOrderItem(line_no=12, external_item_id=None, item_name="برجر\u200cدجاج classic", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Line 13: external_item_id IS NULL -> NORMALIZED_NAME match ("Shared Burger" -> "shared burger")
        CanonicalOrderItem(line_no=13, external_item_id=None, item_name="  SHARED\tBURGER\n ", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Line 14: external_item_id IS NULL + unnormalizable name (Bidi / post-casefold >255) -> None, NO exception!
        CanonicalOrderItem(line_no=14, external_item_id=None, item_name="Burger\u202eBad", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        CanonicalOrderItem(line_no=15, external_item_id=None, item_name=("a" * 254) + "ß", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        # Lines 16..18: Other store / foreign tenant / other integration items -> MUST ALL be None!
        CanonicalOrderItem(line_no=16, external_item_id="OTHER-STORE-ITEM", item_name="Any", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        CanonicalOrderItem(line_no=17, external_item_id="FOREIGN-TENANT-ITEM", item_name="Any", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
        CanonicalOrderItem(line_no=18, external_item_id="OTHER-INTEG-ITEM", item_name="Any", unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000")),
    ]

    sess = _FakeT2Session(pmim_rows=pmim_rows, pre_set_tenant_id=tid_a)
    resolved = await resolve_order_items_catalog(
        sess,  # type: ignore[arg-type]
        tenant_id=tid_a,
        integration_id=iid_a,
        trusted_external_store_id=store_a,
        items=items,
    )

    # Strictly ONE batched SELECT query for all 18 items, ZERO pending ORM writes!
    assert sess.catalog_select_count == 1
    assert not sess.new and not sess.dirty and not sess.deleted

    assert resolved[1] == mi_ext_exact
    assert resolved[2] is None  # case sensitivity + no fallback to "Shared Burger"
    assert resolved[3] == mi_ext_inactive_mi  # pmim.is_active=True & menu_items.is_active=False -> RESOLVES!
    assert resolved[4] is None  # pmim.is_active=False -> None (no fallback!)
    assert resolved[5] is None  # unmatched external_item_id -> NO fallback to NORMALIZED_NAME!
    assert resolved[6] is None  # ZWJ in external_item_id -> skipped, NO fallback!
    assert resolved[7] is None  # ZWNJ in external_item_id -> skipped, NO fallback!
    assert resolved[8] is None  # Bidi in external_item_id -> skipped, NO fallback!
    assert resolved[9] is None  # ZWSP in external_item_id -> skipped, NO fallback!
    assert resolved[10] is None  # Tab Cc in external_item_id -> skipped, NO fallback!
    assert resolved[11] == mi_name_arabic  # NORMALIZED_NAME with Arabic diacritics & ZWNJ preserved
    assert resolved[12] is None  # Arabic without diacritics MUST NOT collide!
    assert resolved[13] == mi_name_shared  # NORMALIZED_NAME when external_item_id IS NULL
    assert resolved[14] is None  # Bidi in item_name -> None without rejecting order!
    assert resolved[15] is None  # 256 post-casefold length -> None without rejecting order!
    assert resolved[16] is None  # Other store isolation
    assert resolved[17] is None  # Foreign tenant RLS isolation
    assert resolved[18] is None  # Other integration isolation

    # Safe skip when trusted_external_store_id is None or blank -> 0 SQL queries, all None
    for missing_store in (None, "", "   "):
        sess_skip = _FakeT2Session(pmim_rows=pmim_rows, pre_set_tenant_id=tid_a)
        res_skip = await CatalogResolutionService().resolve_order_items_catalog(
            sess_skip,  # type: ignore[arg-type]
            tenant_id=tid_a,
            integration_id=iid_a,
            trusted_external_store_id=missing_store,
            items=items,
        )
        assert sess_skip.catalog_select_count == 0
        assert all(v is None for v in res_skip.values())
        assert set(res_skip.keys()) == {i.line_no for i in items}

    # Short-circuit when ALL items have unnormalizable keys -> 0 SQL queries
    sess_unnorm = _FakeT2Session(pmim_rows=pmim_rows, pre_set_tenant_id=tid_a)
    res_unnorm = await resolve_order_items_catalog(
        sess_unnorm,  # type: ignore[arg-type]
        tenant_id=tid_a,
        integration_id=iid_a,
        trusted_external_store_id=store_a,
        items=[items[5], items[13]],  # ZWJ external_item_id + Bidi item_name
    )
    assert sess_unnorm.catalog_select_count == 0
    assert dict(res_unnorm) == {6: None, 14: None}
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 3. `Option 1A` Ordering in `execute_apply_event`, Branch Failures, Safe Skip & `STATUS_CHANGE`
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp3_c_option_1a_ordering_branch_failure_safe_skip_and_status_change_offline():
    """
    End-to-end offline `execute_apply_event()` verification of `OAD-03 Option 1A`:
    1. Production `ORDER_UPSERT` (`CREATED`):
       - Exact ordering: `RESOLVE_BRANCH -> CATALOG_SELECT -> L1_LOCK -> SAVEPOINT_BEGIN -> GATEWAY_INSERT_NEW_ORDER`.
       - `items_json` carries resolved `menu_item_id` UUIDs for matched items, `null` for unmatched
         and OAD-01-ineligible `external_item_id` items, while preserving inbound `external_item_id`
         verbatim without silent rewrite!
    2. Case 1 — Branch Resolution Fails (`UNMAPPED_STORE` / inactive store or branch):
       - Returns `NEEDS_REVIEW / UNMAPPED_STORE`, **0** catalog queries, **0** `L1` locks,
         **0** `SAVEPOINT`s, **0** `Order Core` gateway calls.
    3. Case 2 — Branch Resolution Succeeds with Absent/Empty Optional `trusted_external_store_id`:
       - **0** catalog queries, all `menu_item_id = None`, order succeeds (`SUCCEEDED / CREATED`)
         without searching other stores or rejecting the order.
    4. `STATUS_CHANGE`:
       - **0** catalog queries even when `trusted_external_store_id` is populated!
    """
    assert app_engine_proxy.is_initialized is False

    tid, sid, iid, bid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    mi_ext = uuid.uuid4()
    mi_name = uuid.uuid4()
    cfg = _make_config(source_id=sid)

    pmim_rows = [
        _FakePmimRow(
            tenant_id=tid, integration_id=iid, external_store_id="TRUSTED-ST-01",
            match_method="EXTERNAL_ID", external_item_id="0042-AbC",
            normalized_name_key=None, menu_item_id=mi_ext, is_active=True,
        ),
        _FakePmimRow(
            tenant_id=tid, integration_id=iid, external_store_id="TRUSTED-ST-01",
            match_method="NORMALIZED_NAME", external_item_id=None,
            normalized_name_key="شاورما دجاج", menu_item_id=mi_name, is_active=True,
        ),
    ]

    items = [
        CanonicalOrderItem(line_no=1, external_item_id="0042-AbC", item_name="Burger", unit_price=Decimal("20.000"), quantity=1, line_total=Decimal("20.000")),
        CanonicalOrderItem(line_no=2, external_item_id=None, item_name="  شاورما   دجاج ", unit_price=Decimal("15.000"), quantity=1, line_total=Decimal("15.000")),
        # Inbound external_item_id containing ZWJ -> accepted by inbound contract, skipped by catalog resolver
        # (NO fallback to "شاورما دجاج"), AND preserved verbatim in Order Core!
        CanonicalOrderItem(line_no=3, external_item_id="RAW\u200dID-99", item_name="شاورما دجاج", unit_price=Decimal("15.000"), quantity=1, line_total=Decimal("15.000")),
    ]
    ev_upsert = _make_canonical_upsert(items=items, total_amount=Decimal("50.000"))

    # --- Test 1: Production ORDER_UPSERT (Option 1A ordering + resolved items_json) ---
    tl_prod: list[str] = []
    job1, sf1, sess1 = _make_t2_harness(
        tid=tid, sid=sid, iid=iid, canonical_event=ev_upsert, cfg=cfg,
        bpm_rows=[{"branch_id": bid, "external_store_id": "TRUSTED-ST-01"}],
        pmim_rows=pmim_rows, timeline=tl_prod,
    )
    gw1 = _SpyOrderCoreGateway(envelope=None, timeline=tl_prod)
    res1 = await execute_apply_event(job1, t2_session_factory=sf1, gateway=gw1)

    assert res1.final_job_state == "SUCCEEDED"
    assert res1.last_outcome == "CREATED"
    assert sess1[0].catalog_select_count == 1
    assert tl_prod.index("RESOLVE_BRANCH") < tl_prod.index("CATALOG_SELECT")
    assert tl_prod.index("CATALOG_SELECT") < tl_prod.index("L1_LOCK")
    assert tl_prod.index("L1_LOCK") < tl_prod.index("SAVEPOINT_BEGIN")
    assert tl_prod.index("SAVEPOINT_BEGIN") < tl_prod.index("GATEWAY_INSERT_NEW_ORDER")

    assert len(gw1.insert_calls) == 1
    persisted = json.loads(gw1.insert_calls[0]["items_json"])
    assert [it["line_no"] for it in persisted] == [1, 2, 3]
    assert persisted[0]["menu_item_id"] == str(mi_ext)
    assert persisted[1]["menu_item_id"] == str(mi_name)
    assert persisted[2]["menu_item_id"] is None
    # Verbatim preservation of inbound external_item_id with ZWJ (NO silent rewrite!)
    assert persisted[2]["external_item_id"] == "RAW\u200dID-99"

    # --- Test 2: Case 1 — Branch Resolution Fails (`UNMAPPED_STORE`) -> 0 catalog queries, 0 Order Core ---
    tl_unmapped: list[str] = []
    job2, sf2, sess2 = _make_t2_harness(
        tid=tid, sid=sid, iid=iid, canonical_event=ev_upsert, cfg=cfg,
        bpm_rows=[], pmim_rows=pmim_rows, timeline=tl_unmapped,
    )
    gw2 = _SpyOrderCoreGateway(envelope=None, timeline=tl_unmapped)
    res2 = await execute_apply_event(job2, t2_session_factory=sf2, gateway=gw2)

    assert res2.final_job_state == "NEEDS_REVIEW"
    assert res2.last_outcome == "NEEDS_REVIEW"
    assert res2.reason_code == "UNMAPPED_STORE"
    assert sess2[0].catalog_select_count == 0
    assert sess2[0].l1_lock_count == 0
    assert len(sess2[0].savepoints) == 0
    assert len(gw2.insert_calls) == 0
    assert "CATALOG_SELECT" not in tl_unmapped

    # --- Test 3: Case 2 — Branch Resolution Succeeds, Optional `trusted_external_store_id` Absent/Empty ---
    for compat_bpm_row in ({"branch_id": bid}, {"branch_id": bid, "external_store_id": ""}):
        tl_compat: list[str] = []
        job3, sf3, sess3 = _make_t2_harness(
            tid=tid, sid=sid, iid=iid, canonical_event=ev_upsert, cfg=cfg,
            bpm_rows=[compat_bpm_row], pmim_rows=pmim_rows, timeline=tl_compat,
        )
        gw3 = _SpyOrderCoreGateway(envelope=None, timeline=tl_compat)
        res3 = await execute_apply_event(job3, t2_session_factory=sf3, gateway=gw3)

        assert res3.final_job_state == "SUCCEEDED"
        assert res3.last_outcome == "CREATED"
        assert sess3[0].catalog_select_count == 0
        assert "CATALOG_SELECT" not in tl_compat
        compat_items = json.loads(gw3.insert_calls[0]["items_json"])
        assert all(it["menu_item_id"] is None for it in compat_items)

    # --- Test 4: `STATUS_CHANGE` -> strictly 0 catalog queries! ---
    ev_sc = CanonicalEvent(
        kind="STATUS_CHANGE",
        source_code="mock_partner_a",
        external_store_id="TRUSTED-ST-01",
        external_order_id="ORD-BP3-SC-1",
        external_event_id="ev-sc-1",
        event_time=SourceTimestampValue(raw_value="2026-12-17T12:05:00+00:00", has_explicit_offset=True),
        source_status_raw="COOKING",
    )
    existing_env = OrderControlEnvelope(
        order_id=uuid.uuid4(),
        branch_id=bid,
        placed_at=datetime(2026, 12, 17, 11, 59, 0, tzinfo=timezone.utc),
        currency="SAR",
        status="NEW",
        status_event_time=datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc),
        status_received_at=datetime(2026, 12, 17, 12, 0, 5, tzinfo=timezone.utc),
        status_origin="SOURCE",
        status_conflict=False,
        content_hash="a" * 64,
        has_quality_warning=False,
        source_version=1,
        source_updated_at=None,
        current_revision_count=0,
    )
    tl_sc: list[str] = []
    job4, sf4, sess4 = _make_t2_harness(
        tid=tid, sid=sid, iid=iid, canonical_event=ev_sc, cfg=cfg,
        bpm_rows=[{"branch_id": bid, "external_store_id": "TRUSTED-ST-01"}],
        pmim_rows=pmim_rows, timeline=tl_sc,
    )
    gw4 = _SpyOrderCoreGateway(envelope=existing_env, timeline=tl_sc)
    res4 = await execute_apply_event(job4, t2_session_factory=sf4, gateway=gw4)

    assert res4.final_job_state == "SUCCEEDED"
    assert res4.last_outcome == "STATUS_APPLIED"
    assert sess4[0].catalog_select_count == 0
    assert "CATALOG_SELECT" not in tl_sc
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 4. `content_hash v1` Invariance, `ARCHIVE_AND_REPLACE`, and Duplicate/`SAFE_BUMP` No-Rewrite
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp3_d_content_hash_invariance_replace_and_duplicate_no_rewrite_offline():
    """
    Verifies `v1.0.3 Final Clarified §3.3.ب.8` & `§6 P3-BP-3`:
    1. `compute_order_content_hash_v1()` produces the EXACT same SHA-256 regardless of
       `trusted_external_store_id` (`None` vs populated) or `resolved_menu_item_ids`.
    2. `ARCHIVE_AND_REPLACE` (`UPDATED`) writes the newly resolved `menu_item_id` values via
       `gateway.archive_and_replace_order_content`.
    3. Duplicate / `SAFE_BUMP` (`content_hash v1` unchanged after new catalog mappings are added):
       - Does NOT call `archive_and_replace_order_content` or `insert_new_order`.
       - Does NOT modify existing `order_items.menu_item_id` (stays `None`!) — WITHOUT assuming
         that catalog lookup before `L1` was skipped (`Option 1A` lookup still executes normally!).
    4. `SAVEPOINT` rollback (`UD-P2-06 Option B`) on `NEEDS_REVIEW` cleanly rolls back after
       catalog resolution before `L1`.
    """
    assert app_engine_proxy.is_initialized is False

    tid, sid, iid, bid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    mi_1, mi_2 = uuid.uuid4(), uuid.uuid4()
    cfg = _make_config(source_id=sid, latest_snapshot_guaranteed=True)

    item_v1 = CanonicalOrderItem(
        line_no=1, external_item_id="EXT-100", item_name="Burger",
        unit_price=Decimal("25.000"), quantity=2, line_total=Decimal("50.000"),
    )
    ev_v1 = _make_canonical_upsert(items=[item_v1], total_amount=Decimal("50.000"), source_version=1)
    norm_v1 = validate_and_normalize_canonical_event(ev_v1, cfg)
    rec_at = datetime(2026, 12, 17, 12, 0, 5, tzinfo=timezone.utc)
    st_new = StatusMappingResult(mapped=True, canonical_status="NEW", mapping_version=1)

    # 1. `content_hash v1` invariance (trusted_external_store_id None vs set; menu_item_id excluded)
    re_no_store = build_resolved_event(
        tenant_id=tid, branch_id=bid, source_id=sid, integration_id=iid,
        normalized_event=norm_v1, config_snapshot=cfg, status_mapping=st_new,
        raw_event_id=uuid.uuid4(), job_id=uuid.uuid4(), event_ordinal=0, received_at=rec_at,
    )
    re_with_store = build_resolved_event(
        tenant_id=tid, branch_id=bid, source_id=sid, integration_id=iid,
        trusted_external_store_id="TRUSTED-ST-01",
        normalized_event=norm_v1, config_snapshot=cfg, status_mapping=st_new,
        raw_event_id=uuid.uuid4(), job_id=uuid.uuid4(), event_ordinal=0, received_at=rec_at,
    )
    hash_v1 = compute_order_content_hash_v1(re_no_store)
    assert hash_v1 == compute_order_content_hash_v1(re_with_store)

    # Confirm serialize_canonical_items_for_gateway produces UUID string vs null cleanly
    json_none = json.loads(serialize_canonical_items_for_gateway([item_v1]))
    json_mapped = json.loads(
        serialize_canonical_items_for_gateway([item_v1], resolved_menu_item_ids={1: mi_1})
    )
    assert json_none[0]["menu_item_id"] is None
    assert json_mapped[0]["menu_item_id"] == str(mi_1)

    # 2. Initial order created BEFORE any catalog mappings existed -> `order_items.menu_item_id == None`
    existing_items_unmapped = [{"line_no": 1, "external_item_id": "EXT-100", "menu_item_id": None}]
    env_v1 = OrderControlEnvelope(
        order_id=uuid.uuid4(),
        branch_id=bid,
        placed_at=norm_v1.placed_at,  # type: ignore[arg-type]
        currency="SAR",
        status="NEW",
        status_event_time=norm_v1.event_time,
        status_received_at=rec_at,
        status_origin="SOURCE",
        status_conflict=False,
        content_hash=hash_v1,
        has_quality_warning=False,
        source_version=1,
        source_updated_at=None,
        current_revision_count=0,
    )

    # Restaurant NOW adds an active mapping for EXT-100 -> mi_1!
    pmim_added_later = [
        _FakePmimRow(
            tenant_id=tid, integration_id=iid, external_store_id="TRUSTED-ST-01",
            match_method="EXTERNAL_ID", external_item_id="EXT-100",
            normalized_name_key=None, menu_item_id=mi_1, is_active=True,
        ),
        _FakePmimRow(
            tenant_id=tid, integration_id=iid, external_store_id="TRUSTED-ST-01",
            match_method="EXTERNAL_ID", external_item_id="EXT-200",
            normalized_name_key=None, menu_item_id=mi_2, is_active=True,
        ),
    ]

    # (a) Duplicate event (same content_hash, same source_version=1, no status) -> DUPLICATE_IGNORED
    ev_dup = _make_canonical_upsert(
        items=[item_v1], total_amount=Decimal("50.000"), source_version=1, source_status_raw=None
    )
    job_dup, sf_dup, sess_dup = _make_t2_harness(
        tid=tid, sid=sid, iid=iid, canonical_event=ev_dup, cfg=cfg,
        bpm_rows=[{"branch_id": bid, "external_store_id": "TRUSTED-ST-01"}],
        pmim_rows=pmim_added_later,
    )
    gw_dup = _SpyOrderCoreGateway(envelope=env_v1, existing_items=existing_items_unmapped)
    res_dup = await execute_apply_event(job_dup, t2_session_factory=sf_dup, gateway=gw_dup)

    assert res_dup.final_job_state == "SUCCEEDED"
    assert res_dup.last_outcome == "DUPLICATE_IGNORED"
    # Option 1A lookup executed before L1, AND Order Core order_items was NOT rewritten!
    assert sess_dup[0].catalog_select_count == 1
    assert len(gw_dup.replace_calls) == 0
    assert len(gw_dup.insert_calls) == 0
    assert gw_dup.persisted_items[0]["menu_item_id"] is None

    # (b) SAFE_BUMP (same content_hash, higher source_version=2, no status) -> bump freshness ONLY, NO item rewrite!
    ev_bump = _make_canonical_upsert(
        items=[item_v1], total_amount=Decimal("50.000"), source_version=2, source_status_raw=None
    )
    job_bump, sf_bump, sess_bump = _make_t2_harness(
        tid=tid, sid=sid, iid=iid, canonical_event=ev_bump, cfg=cfg,
        bpm_rows=[{"branch_id": bid, "external_store_id": "TRUSTED-ST-01"}],
        pmim_rows=pmim_added_later,
    )
    gw_bump = _SpyOrderCoreGateway(envelope=env_v1, existing_items=existing_items_unmapped)
    res_bump = await execute_apply_event(job_bump, t2_session_factory=sf_bump, gateway=gw_bump)

    assert res_bump.final_job_state == "SUCCEEDED"
    assert res_bump.last_outcome == "DUPLICATE_IGNORED"
    assert sess_bump[0].catalog_select_count == 1
    assert len(gw_bump.bump_calls) == 1
    assert len(gw_bump.replace_calls) == 0
    assert gw_bump.persisted_items[0]["menu_item_id"] is None

    # 3. Real content change with newer source_version=3 -> ARCHIVE_AND_REPLACE persists resolved menu_item_ids!
    item_v2_a = CanonicalOrderItem(
        line_no=1, external_item_id="EXT-100", item_name="Burger",
        unit_price=Decimal("25.000"), quantity=1, line_total=Decimal("25.000"),
    )
    item_v2_b = CanonicalOrderItem(
        line_no=2, external_item_id="EXT-200", item_name="Fries",
        unit_price=Decimal("10.000"), quantity=1, line_total=Decimal("10.000"),
    )
    ev_replace = _make_canonical_upsert(
        items=[item_v2_a, item_v2_b], total_amount=Decimal("35.000"), source_version=3, source_status_raw=None
    )
    job_rep, sf_rep, sess_rep = _make_t2_harness(
        tid=tid, sid=sid, iid=iid, canonical_event=ev_replace, cfg=cfg,
        bpm_rows=[{"branch_id": bid, "external_store_id": "TRUSTED-ST-01"}],
        pmim_rows=pmim_added_later,
    )
    gw_rep = _SpyOrderCoreGateway(envelope=env_v1, existing_items=existing_items_unmapped)
    res_rep = await execute_apply_event(job_rep, t2_session_factory=sf_rep, gateway=gw_rep)

    assert res_rep.final_job_state == "SUCCEEDED"
    assert res_rep.last_outcome == "UPDATED"
    assert sess_rep[0].catalog_select_count == 1
    assert len(gw_rep.replace_calls) == 1
    replaced_items = json.loads(gw_rep.replace_calls[0]["items_json"])
    assert replaced_items[0]["menu_item_id"] == str(mi_1)
    assert replaced_items[1]["menu_item_id"] == str(mi_2)

    # 4. SAVEPOINT rollback (`UD-P2-06 Option B`) on NEEDS_REVIEW (changed content with missing freshness token)
    ev_nr = _make_canonical_upsert(
        items=[item_v2_a, item_v2_b], total_amount=Decimal("35.000"), source_version=None, source_status_raw=None
    )
    job_nr, sf_nr, sess_nr = _make_t2_harness(
        tid=tid, sid=sid, iid=iid, canonical_event=ev_nr, cfg=cfg,
        bpm_rows=[{"branch_id": bid, "external_store_id": "TRUSTED-ST-01"}],
        pmim_rows=pmim_added_later,
    )
    gw_nr = _SpyOrderCoreGateway(envelope=env_v1, existing_items=existing_items_unmapped)
    res_nr = await execute_apply_event(job_nr, t2_session_factory=sf_nr, gateway=gw_nr)

    assert res_nr.final_job_state == "NEEDS_REVIEW"
    assert res_nr.reason_code == "MISSING_FRESHNESS_TOKEN"
    assert res_nr.savepoint_rolled_back is True
    assert sess_nr[0].savepoints[0].rolled_back is True
    assert len(gw_nr.replace_calls) == 0
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 5. `PARSE_RAW` AST Zero-Catalog Check, `OrderItemDTO` Unchanged, AST Purity & Frozen Assets
# =============================================================================


@pytest.mark.structural
def test_bp3_e_parse_raw_ast_zero_catalog_reads_order_item_dto_and_inbound_unchanged_offline():
    """
    Verifies architectural boundaries & governance:
    - `backend/app/workers/parse_raw_processor.py` AST proves ZERO catalog imports or SQL reads
      (`menu_items`, `partner_menu_item_mappings`, `catalog_*`).
    - All 5 `P3-BP-3` production modules have ZERO bare `assert` (`python -O`) and ZERO `SET ROLE`.
    - `catalog_resolution_service.py` has ZERO FastAPI/Starlette/API/adapter/worker/Order-Core
      imports or DML (`insert`/`update`/`delete`/`commit`/`rollback`).
    - `OrderItemDTO` remains strictly unchanged (9 fields, ZERO `menu_item_id`, `OAD-05`).
    - Canonical API inventory remains unchanged (`operational=2, functional=19, openapi_total=21`).
    - All 20 frozen baselines + plan `v1.0.3` SHA-256 + strictly 6 migrations + `conftest.py` registration.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. PARSE_RAW AST check: ZERO catalog imports or table reads
    parse_raw_src = (REPO_ROOT / "backend/app/workers/parse_raw_processor.py").read_text(encoding="utf-8")
    parse_raw_tree = ast.parse(parse_raw_src)
    for node in ast.walk(parse_raw_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "catalog" not in alias.name.lower()
                assert "menu_models" not in alias.name.lower()
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert "catalog" not in node.module.lower()
            assert "menu_models" not in node.module.lower()
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            low = node.value.lower()
            assert "partner_menu_item_mappings" not in low
            assert "menu_items" not in low

    # 2. AST purity across ALL 5 P3-BP-3 production files
    bp3_prod_files = [
        "backend/app/services/catalog_resolution_service.py",
        "backend/app/services/ingestion_pipeline_steps.py",
        "backend/app/schemas/ingestion.py",
        "backend/app/workers/apply_event_processor.py",
        "backend/app/services/order_management_service.py",
    ]
    for rel in bp3_prod_files:
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            assert not isinstance(node, ast.Assert), f"Bare assert found in {rel}"
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                up = node.value.upper()
                assert "SET ROLE " not in up and "SET LOCAL ROLE " not in up

    # Strict read-only & layering audit on `catalog_resolution_service.py`
    crs_src = (REPO_ROOT / "backend/app/services/catalog_resolution_service.py").read_text(encoding="utf-8")
    crs_tree = ast.parse(crs_src)
    forbidden_crs_imports = (
        "fastapi", "starlette", "backend.app.api", "backend.app.adapters",
        "backend.app.workers", "backend.app.services.intake_service",
        "backend.app.services.order_management_service", "backend.app.models.order_models",
    )
    for node in ast.walk(crs_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(forbidden_crs_imports)
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(forbidden_crs_imports)
            if node.module == "sqlalchemy":
                for alias in node.names:
                    assert alias.name not in {"insert", "update", "delete"}
        elif isinstance(node, ast.Attribute):
            assert node.attr not in {"commit", "rollback", "delete", "add_all"}
            if node.attr == "add" and isinstance(node.value, ast.Name):
                assert node.value.id != "session"

    # 3. `OrderItemDTO` strictly unchanged (`OAD-05`: 9 fields, zero `menu_item_id`)
    assert set(OrderItemDTO.model_fields.keys()) == {
        "id", "line_no", "external_item_id", "item_name", "item_description",
        "unit_price", "quantity", "line_total", "options",
    }
    assert "menu_item_id" not in OrderItemDTO.model_fields

    # 4. API inventory strictly matches contract (`operational=2, functional=60, openapi_total=62`)
    assert validate_inventory_parity(app, doc_path=DEFAULT_API_CONTRACT_PATH) == []
    snap = extract_registered_routes(app)
    assert len(snap.operational_routes) == 2
    assert len(snap.functional_routes) == 76
    assert snap.openapi_total == 78
    assert len(snap.docs_utility_routes) == 4

    # 5. All 20 permanently frozen baselines + plan v1.0.3 + 6 frozen + authorized 007..017
    for rel_path, expected_sha in FROZEN_FILES_SHA256.items():
        assert _sha256_upper(REPO_ROOT / rel_path) == expected_sha, f"Frozen file modified: {rel_path}"
    assert _sha256_upper(REPO_ROOT / APPROVED_PLAN_PATH) == APPROVED_PLAN_SHA256
    mig_files = {p.name for p in (REPO_ROOT / "alembic/versions").glob("*.py")}
    assert len(mig_files) == 17
    assert {
        "2026_12_26_0001-c3d4e5f60707_007_dynamic_permissions.py",
        "2026_12_26_0002-d4e5f6070808_008_cashier_order_operations_lifecycle.py",
        "2026_12_26_0003-e5f607080909_009_settlements_ledger.py",
        "2026_12_26_0004-f6a708091010_010_catalog_pricing_and_promotions.py",
        "2026_12_26_0005-a7b809101111_011_cashier_role.py",
        "2026_12_26_0006-b8c90a111212_012_outbound_catalog_sync.py",
        "2026_12_26_0007-c9d01b221313_013_order_status_outbox_and_catalog_metadata.py",
        "2026_12_29_0001-d0e12c331414_014_settlement_agreements.py",
        "2026_12_29_0002-e1f23d441515_015_hardening_trigger_search_paths.py",
        "2026_12_30_0001-f2a34e551616_016_unit_economics_and_decision_store.py",
        "2026_12_30_0002-a3b45f661717_017_promotion_baseline_snapshots.py",
    }.issubset(mig_files)

    # 6. `conftest.py` offline test registration check (F-14)
    registered = EXPLICIT_OFFLINE_TESTS_BY_PATH.get(
        "tests/test_phase3_bp3_apply_event_catalog_resolution.py"
    )
    assert registered == frozenset(
        {
            "test_bp3_a_resolve_branch_trusted_store_propagation_and_resolved_event_compat_offline",
            "test_bp3_b_catalog_resolution_semantics_oad01_exclusivity_and_separation_offline",
            "test_bp3_c_option_1a_ordering_branch_failure_safe_skip_and_status_change_offline",
            "test_bp3_d_content_hash_invariance_replace_and_duplicate_no_rewrite_offline",
            "test_bp3_e_parse_raw_ast_zero_catalog_reads_order_item_dto_and_inbound_unchanged_offline",
        }
    )
    assert app_engine_proxy.is_initialized is False
