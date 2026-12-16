"""
ORDURA Phase 2 (Slice 1) — Contracts, Timestamp Normalization, Production Fail-Closed,
LK-8 Worker Timing Invariants, and Worker DB/RLS Guards Verification Suite.

Offline (`@pytest.mark.structural` — strictly allowlisted per-function in `tests/conftest.py`):
- Zero PostgreSQL connections; runs cleanly with ALL database DSN env vars removed.
- Verifies HTTP-independent domain exceptions, contract separation & immutability,
  timestamp UTC normalization (explicit offset, local declared_timezone, missing timezone,
  DST nonexistent gap & ambiguous overlap), ordering_key construction, CanonicalOrderItem
  types (`item_description`, no `notes`, `Decimal` NUMERIC(14,3), strict `int` quantity),
  SourceConfigSnapshot completeness, ApplyResult dual-path & Migration 002 compatibility,
  ENVIRONMENT whitelist + Production Fail-Closed Guard (`UD-P2-02`), LK-8 timing invariants
  (`T15`), process-local rate-limit config (without Slice 3 intake routes), worker DSN &
  identity guards (`F-14` parity), and AST proof of zero `SET ROLE`/`SET LOCAL ROLE`.

Live (`@pytest.mark.db_integration` — registered in `PER_TEST_REQUIRED_DSNS` for separately
authorized isolated `127.0.0.1:15432 / ordura_test` verification):
- Verifies live worker role identity guards for `ordura_worker_queue`, `ordura_worker_parse`,
  and `ordura_worker_apply` (and rejection of wrong/elevated roles).
"""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
from types import MappingProxyType
import uuid

from pydantic import ValidationError
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.core import database as database_module
from backend.app.core.config import (
    ALLOWED_ENVIRONMENTS,
    REQUIRED_WORKER_APPLY_ROLE,
    REQUIRED_WORKER_PARSE_ROLE,
    REQUIRED_WORKER_QUEUE_ROLE,
    Settings,
    is_dev_mock_partner_auth_enabled,
    resolve_validated_worker_settings,
    resolve_worker_database_url,
    validate_environment_value,
    validate_production_fail_closed,
    validate_worker_database_url,
    validate_worker_timing_invariants,
)
from backend.app.core.database import (
    _assert_worker_role_identity_row,
    _attach_worker_role_pool_guards,
    create_heartbeat_autocommit_engine,
    create_role_async_engine,
    create_worker_session_factory,
    get_heartbeat_autocommit_engine,
    get_parse_raw_session_factory,
    get_queue_session_factory,
    get_t2_session_factory,
    initialize_worker_runtime_factories,
    reset_worker_engine_caches,
    verify_worker_connection_role,
)
from backend.app.core.exceptions import (
    AdapterDriftError,
    ConfigurationError,
    ContractValidationError,
    IntakeAuthError,
    LeaseLostRollbackSignal,
    OrduraDomainError,
    ParseError,
    RateLimitExceededError,
    SourceConfigNotReadyError,
    TransientProcessingError,
    WorkerDatabaseGuardError,
)
from backend.app.core.rls import (
    ALLOWED_WORKER_ROLE_NAMES,
    WORKER_APPLY_ROLE_NAME,
    WORKER_PARSE_ROLE_NAME,
    WORKER_QUEUE_ROLE_NAME,
    assert_direct_worker_apply_role,
    assert_direct_worker_parse_role,
    assert_direct_worker_queue_role,
    assert_direct_worker_role,
)
from backend.app.schemas.common import (
    APPLY_RESULT_OUTCOME_VALUES,
    CANONICAL_ORDER_STATUSES,
    JOB_LAST_OUTCOME_VALUES,
)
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
    resolve_source_timestamp_to_utc,
)
from tests.db_guard import assert_safe_live_db, get_expected_isolated_port

REPO_ROOT = Path(__file__).resolve().parent.parent
SENTINEL_SECRET = "Slice1RedactedSentinelSecret77!"


def _sample_item(**overrides) -> CanonicalOrderItem:
    base = {
        "line_no": 1,
        "external_item_id": "SKU-100",
        "item_name": "Grilled Chicken Shawarma",
        "item_description": "Extra garlic sauce, no pickles",
        "unit_price": Decimal("24.500"),
        "quantity": 2,
        "line_total": Decimal("49.000"),
        "options": (
            CanonicalItemOption(
                name="Garlic Sauce",
                price_delta=Decimal("2.000"),
                quantity=1,
            ),
        ),
    }
    base.update(overrides)
    return CanonicalOrderItem(**base)


def _sample_config_snapshot(source_id: uuid.UUID, **overrides) -> SourceConfigSnapshot:
    base = {
        "source_id": source_id,
        "freshness_mode": "VERSION",
        "require_freshness_token": True,
        "latest_snapshot_guaranteed": True,
        "declared_timezone": "Asia/Riyadh",
        "active_mapping_version": 1,
        "status_mappings": {
            "ORDER_CREATED": "NEW",
            "KITCHEN_PREPARING": "PREPARING",
            "READY_FOR_COURIER": "READY",
        },
    }
    base.update(overrides)
    return SourceConfigSnapshot(**base)


# =============================================================================
# 1. Offline Unit & Structural Tests (ZERO Database Connections)
# =============================================================================


@pytest.mark.structural
def test_slice1_domain_exceptions_http_independent_and_structured():
    """Domain exceptions must be completely decoupled from HTTP/FastAPI and carry structured reason codes."""
    exc_path = REPO_ROOT / "backend" / "app" / "core" / "exceptions.py"
    tree = ast.parse(exc_path.read_text(encoding="utf-8"))
    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module.split(".")[0])

    assert "fastapi" not in imported_modules
    assert "starlette" not in imported_modules
    assert "httpx" not in imported_modules

    e_parse = ParseError("Bad field", reason_code="MISSING_FIELD")
    assert isinstance(e_parse, OrduraDomainError)
    assert e_parse.reason_code == "MISSING_FIELD"

    e_contract = ContractValidationError("Missing status", reason_code="MISSING_REQUIRED_STATUS")
    assert e_contract.reason_code == "MISSING_REQUIRED_STATUS"

    e_lease = LeaseLostRollbackSignal("CAS returned 0 rows")
    assert e_lease.reason_code == "LEASE_LOST"

    e_auth = IntakeAuthError("Invalid signature")
    assert e_auth.reason_code == "INTAKE_AUTH_FAILED"

    e_sc = SourceConfigNotReadyError("SourceConfig missing")
    assert e_sc.reason_code == "SOURCE_CONFIG_NOT_READY"

    e_rl = RateLimitExceededError(retry_after_seconds=30)
    assert e_rl.reason_code == "RATE_LIMIT_EXCEEDED"
    assert e_rl.retry_after_seconds == 30

    e_tr = TransientProcessingError("Lock wait exceeded", reason_code="LOCK_TIMEOUT")
    assert e_tr.reason_code == "LOCK_TIMEOUT"

    e_drift = AdapterDriftError("Version mismatch")
    assert e_drift.reason_code == "ADAPTER_DRIFT"

    e_cfg = ConfigurationError("Bad LK-8")
    assert isinstance(e_cfg, RuntimeError)
    assert isinstance(e_cfg, OrduraDomainError)

    e_wdb = WorkerDatabaseGuardError("Bad worker role")
    assert isinstance(e_wdb, RuntimeError)
    assert isinstance(e_wdb, OrduraDomainError)


@pytest.mark.structural
def test_slice1_contract_separation_and_immutability():
    """
    Verifies strict immutability (`frozen=True`), stage boundary separation:
    - CanonicalEvent has NO branch_id, NO canonical_status, NO content_hash.
    - NormalizedCanonicalEvent has NO branch_id and NO final content_hash.
    - ResolvedEvent holds trusted (tenant_id, branch_id, source_id, integration_id) and ordering_key.
    - `schemas/ingestion.py` NEVER calculates final `content_hash`.
    """
    ing_path = REPO_ROOT / "backend" / "app" / "schemas" / "ingestion.py"
    ing_source = ing_path.read_text(encoding="utf-8")
    ing_tree = ast.parse(ing_source)
    for node in ast.walk(ing_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in {"hashlib", "sqlalchemy", "asyncpg", "fastapi"}
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in {"hashlib", "sqlalchemy", "asyncpg", "fastapi"}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assert "content_hash" not in node.name.lower()

    assert "branch_id" not in CanonicalEvent.model_fields
    assert "content_hash" not in CanonicalEvent.model_fields
    assert "canonical_status" not in CanonicalEvent.model_fields
    assert "tenant_id" not in CanonicalEvent.model_fields

    assert "branch_id" not in NormalizedCanonicalEvent.model_fields
    assert "content_hash" not in NormalizedCanonicalEvent.model_fields

    ts_utc = SourceTimestampValue(raw_value="2026-12-08T11:30:00Z", has_explicit_offset=True)
    item = _sample_item()

    # Smuggling forbidden fields into CanonicalEvent or NormalizedCanonicalEvent is rejected
    with pytest.raises(ValidationError):
        CanonicalEvent(
            kind="ORDER_UPSERT",
            source_code="mock_partner_a",
            external_store_id="STORE-1",
            external_order_id="ORD-1",
            event_time=ts_utc,
            placed_at=ts_utc,
            currency="SAR",
            total_amount=Decimal("49.000"),
            items=(item,),
            branch_id=uuid.uuid4(),  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        CanonicalEvent(
            kind="ORDER_UPSERT",
            source_code="mock_partner_a",
            external_store_id="STORE-1",
            external_order_id="ORD-1",
            event_time=ts_utc,
            placed_at=ts_utc,
            currency="SAR",
            total_amount=Decimal("49.000"),
            items=(item,),
            content_hash="a" * 64,  # type: ignore[call-arg]
        )

    ce = CanonicalEvent(
        kind="ORDER_UPSERT",
        source_code="mock_partner_a",
        external_store_id="STORE-1",
        external_order_id="ORD-1",
        external_event_id="EVT-1",
        event_time=ts_utc,
        source_status_raw="ORDER_CREATED",
        source_version=1,
        placed_at=ts_utc,
        currency="SAR",
        total_amount=Decimal("49.000"),
        items=(item,),
    )
    with pytest.raises(ValidationError):
        ce.external_order_id = "MUTATED"  # type: ignore[misc]

    # NormalizedCanonicalEvent rejects naive datetimes and extra branch_id/content_hash
    utc_dt = datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)
    with pytest.raises(ValidationError):
        NormalizedCanonicalEvent(
            kind="STATUS_CHANGE",
            source_code="mock_partner_a",
            external_store_id="STORE-1",
            external_order_id="ORD-1",
            event_time=datetime(2026, 12, 8, 11, 30, 0),  # naive datetime rejected
            source_status_raw="READY_FOR_COURIER",
        )
    with pytest.raises(ValidationError):
        NormalizedCanonicalEvent(
            kind="STATUS_CHANGE",
            source_code="mock_partner_a",
            external_store_id="STORE-1",
            external_order_id="ORD-1",
            event_time=utc_dt,
            source_status_raw=None,  # STATUS_CHANGE requires non-empty source_status_raw
        )

    nce = NormalizedCanonicalEvent(
        kind="ORDER_UPSERT",
        source_code="mock_partner_a",
        external_store_id="STORE-1",
        external_order_id="ORD-1",
        external_event_id="EVT-1",
        event_time=utc_dt,
        source_status_raw="ORDER_CREATED",
        source_version=1,
        placed_at=utc_dt,
        currency="SAR",
        total_amount=Decimal("49.000"),
        items=(item,),
    )
    with pytest.raises(ValidationError):
        nce.currency = "USD"  # type: ignore[misc]

    tid, bid, sid, iid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cfg = _sample_config_snapshot(sid)
    ord_key = build_ordering_key(tid, sid, iid, "ORD-1")

    resolved = ResolvedEvent(
        tenant_id=tid,
        branch_id=bid,
        source_id=sid,
        integration_id=iid,
        event=nce,
        source_config=cfg,
        canonical_status="NEW",
        mapping_version=1,
        raw_event_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        event_ordinal=0,
        received_at=utc_dt,
        ordering_key=ord_key,
    )
    assert resolved.tenant_id == tid
    assert resolved.branch_id == bid
    assert resolved.source_id == sid
    assert resolved.integration_id == iid
    with pytest.raises(ValidationError):
        resolved.branch_id = uuid.uuid4()  # type: ignore[misc]

    # ResolvedEvent rejects mismatched source_config.source_id or tampered ordering_key
    with pytest.raises(ValidationError):
        ResolvedEvent(
            tenant_id=tid,
            branch_id=bid,
            source_id=sid,
            integration_id=iid,
            event=nce,
            source_config=_sample_config_snapshot(uuid.uuid4()),
            canonical_status="NEW",
            mapping_version=1,
            raw_event_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            event_ordinal=0,
            received_at=utc_dt,
            ordering_key=ord_key,
        )
    with pytest.raises(ValidationError):
        ResolvedEvent(
            tenant_id=tid,
            branch_id=bid,
            source_id=sid,
            integration_id=iid,
            event=nce,
            source_config=cfg,
            canonical_status="NEW",
            mapping_version=1,
            raw_event_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            event_ordinal=0,
            received_at=utc_dt,
            ordering_key="wrong:key",
        )


@pytest.mark.structural
def test_slice1_timestamp_normalization_explicit_offset_and_local_equivalence():
    """
    Verifies explicit UTC offset vs local declared_timezone resolution:
    - Explicit offset normalizes directly to UTC even when declared_timezone is None.
    - Local timestamp resolves strictly via declared_timezone and matches equivalent explicit offset.
    - Inconsistent SourceTimestampValue (syntax vs has_explicit_offset) is rejected.
    """
    with pytest.raises(ValidationError):
        SourceTimestampValue(raw_value="2026-12-08T14:30:00", has_explicit_offset=True)
    with pytest.raises(ValidationError):
        SourceTimestampValue(raw_value="2026-12-08T14:30:00+03:00", has_explicit_offset=False)
    with pytest.raises(ValidationError):
        SourceTimestampValue(raw_value="2026-12-08", has_explicit_offset=False)

    ts_z = SourceTimestampValue(raw_value="2026-12-08T11:30:00Z", has_explicit_offset=True)
    ts_plus3 = SourceTimestampValue(raw_value="2026-12-08T14:30:00+03:00", has_explicit_offset=True)
    ts_local = SourceTimestampValue(raw_value="2026-12-08T14:30:00", has_explicit_offset=False)

    utc_from_z_no_tz = resolve_source_timestamp_to_utc(ts_z, declared_timezone=None)
    utc_from_plus3_no_tz = resolve_source_timestamp_to_utc(ts_plus3, declared_timezone=None)
    utc_from_plus3_with_tz = resolve_source_timestamp_to_utc(ts_plus3, declared_timezone="America/New_York")
    utc_from_local_riyadh = resolve_source_timestamp_to_utc(ts_local, declared_timezone="Asia/Riyadh")

    expected_utc = datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)
    assert utc_from_z_no_tz == expected_utc
    assert utc_from_plus3_no_tz == expected_utc
    assert utc_from_plus3_with_tz == expected_utc
    assert utc_from_local_riyadh == expected_utc
    assert utc_from_local_riyadh.tzinfo == timezone.utc


@pytest.mark.structural
def test_slice1_timestamp_missing_timezone_and_dst_invalid_ambiguous_rejected():
    """
    Verifies fail-closed rejection with `ContractValidationError` for:
    - Local timestamp when `declared_timezone` is None or blank (`UD-P2-05`).
    - Unknown IANA timezone.
    - Nonexistent DST spring-forward local timestamp (gap).
    - Ambiguous DST fall-back local timestamp (overlap).
    """
    local_ts = SourceTimestampValue(raw_value="2026-12-08T14:30:00", has_explicit_offset=False)

    for missing_tz in (None, "", "   "):
        with pytest.raises(ContractValidationError) as exc_miss:
            resolve_source_timestamp_to_utc(local_ts, declared_timezone=missing_tz)
        assert exc_miss.value.reason_code == "MISSING_DECLARED_TIMEZONE"

    with pytest.raises(ContractValidationError) as exc_bad_tz:
        resolve_source_timestamp_to_utc(local_ts, declared_timezone="Mars/Olympus_Mons")
    assert exc_bad_tz.value.reason_code == "INVALID_DECLARED_TIMEZONE"

    # America/New_York spring forward on 2026-03-08: 02:00 -> 03:00 (02:30 does not exist)
    dst_gap_ts = SourceTimestampValue(raw_value="2026-03-08T02:30:00", has_explicit_offset=False)
    with pytest.raises(ContractValidationError) as exc_gap:
        resolve_source_timestamp_to_utc(dst_gap_ts, declared_timezone="America/New_York")
    assert exc_gap.value.reason_code == "NONEXISTENT_LOCAL_TIMESTAMP"

    # America/New_York fall back on 2026-11-01: 01:00..01:59 occurs twice (01:30 is ambiguous)
    dst_fold_ts = SourceTimestampValue(raw_value="2026-11-01T01:30:00", has_explicit_offset=False)
    with pytest.raises(ContractValidationError) as exc_fold:
        resolve_source_timestamp_to_utc(dst_fold_ts, declared_timezone="America/New_York")
    assert exc_fold.value.reason_code == "AMBIGUOUS_LOCAL_TIMESTAMP"

    # Explicit offset on the exact same wall clock IS unambiguous and succeeds!
    explicit_edt = SourceTimestampValue(raw_value="2026-11-01T01:30:00-04:00", has_explicit_offset=True)
    explicit_est = SourceTimestampValue(raw_value="2026-11-01T01:30:00-05:00", has_explicit_offset=True)
    assert resolve_source_timestamp_to_utc(explicit_edt, None) == datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)
    assert resolve_source_timestamp_to_utc(explicit_est, None) == datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)


@pytest.mark.structural
def test_slice1_ordering_key_construction_and_validation():
    """Verifies canonical 4-part `ordering_key` construction and VARCHAR(300) / input validation."""
    tid, sid, iid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    key = build_ordering_key(tid, sid, iid, "  ORD-2026-001  ")
    assert key == f"{tid}:{sid}:{iid}:ORD-2026-001"
    assert len(key) <= 300

    # Max 128-char external_order_id fits strictly within VARCHAR(300) (239 chars)
    max_key = build_ordering_key(str(tid), str(sid), str(iid), "X" * 128)
    assert len(max_key) == 239

    with pytest.raises(ContractValidationError):
        build_ordering_key("not-a-uuid", sid, iid, "ORD-1")
    with pytest.raises(ContractValidationError):
        build_ordering_key(tid, sid, iid, "   ")
    with pytest.raises(ContractValidationError):
        build_ordering_key(tid, sid, iid, "X" * 129)


@pytest.mark.structural
def test_slice1_canonical_item_field_types_and_item_description_preservation():
    """
    Verifies `CanonicalOrderItem` matches `Canonical Order Model v1.1 §4`:
    - Preserves `item_description`; rejects `notes`.
    - Enforces `Decimal` with `NUMERIC(14, 3)` precision (rejects float, bool, negative, >3 decimals).
    - Enforces strict integer `quantity > 0` and `line_no >= 1` (rejects bool, float, 0, negative).
    """
    item = _sample_item(unit_price="12.5", line_total=Decimal("25"))
    assert item.item_description == "Extra garlic sauce, no pickles"
    assert item.unit_price == Decimal("12.500")
    assert item.line_total == Decimal("25.000")
    assert isinstance(item.quantity, int) and item.quantity == 2

    # Rejects `notes` substitution
    with pytest.raises(ValidationError):
        _sample_item(notes="Should be rejected")

    # Rejects binary float for monetary fields
    with pytest.raises(ValidationError):
        _sample_item(unit_price=12.5)
    with pytest.raises(ValidationError):
        _sample_item(line_total=25.0)

    # Rejects > 3 fractional digits or negative money or NaN/Infinity
    for bad_money in (Decimal("1.2345"), Decimal("-0.001"), Decimal("NaN"), Decimal("Infinity"), True):
        with pytest.raises(ValidationError):
            _sample_item(unit_price=bad_money)

    # Rejects non-int / non-positive quantity or line_no
    for bad_qty in (0, -1, 1.5, True, "2"):
        with pytest.raises(ValidationError):
            _sample_item(quantity=bad_qty)
    for bad_line in (0, -2, True, 1.0):
        with pytest.raises(ValidationError):
            _sample_item(line_no=bad_line)


@pytest.mark.structural
def test_slice1_source_config_snapshot_completeness_and_immutability():
    """Verifies `SourceConfigSnapshot` captures all `source_configs` columns & read-only status mappings."""
    sid = uuid.uuid4()
    cfg = _sample_config_snapshot(
        sid,
        freshness_mode="UPDATED_AT",
        require_freshness_token=False,
        latest_snapshot_guaranteed=False,
        declared_timezone=None,
    )
    assert cfg.source_id == sid
    assert cfg.freshness_mode == "UPDATED_AT"
    assert cfg.require_freshness_token is False
    assert cfg.latest_snapshot_guaranteed is False
    assert cfg.declared_timezone is None
    assert cfg.max_future_skew_seconds == 300
    assert cfg.max_past_placed_skew_seconds == 300
    assert cfg.late_arrival_warn_seconds == 86400
    assert cfg.skew_monitor_window_size == 50
    assert cfg.skew_alert_upper_ms == 600000
    assert cfg.skew_alert_lower_ms == -300000
    assert cfg.active_mapping_version == 1
    assert cfg.status_mappings["ORDER_CREATED"] == "NEW"

    # Frozen model + read-only MappingProxyType status_mappings
    with pytest.raises(ValidationError):
        cfg.freshness_mode = "VERSION"  # type: ignore[misc]
    with pytest.raises(TypeError):
        cfg.status_mappings["NEW_KEY"] = "READY"  # type: ignore[index]

    # Invalid IANA timezone, skew bounds, or unapproved canonical status rejected
    with pytest.raises(ValidationError):
        _sample_config_snapshot(sid, declared_timezone="Invalid/Zone")
    with pytest.raises(ValidationError):
        _sample_config_snapshot(sid, skew_alert_lower_ms=10)
    with pytest.raises(ValidationError):
        _sample_config_snapshot(sid, status_mappings={"X": "UNKNOWN_STATUS"})
    with pytest.raises(ValidationError):
        _sample_config_snapshot(sid, active_mapping_version=None, status_mappings={"X": "NEW"})


@pytest.mark.structural
def test_slice1_apply_result_dual_path_and_migration_002_compatibility():
    """
    Verifies `ApplyResult`:
    - Preserves independent Content & Status outcomes.
    - Keeps all outcomes strictly inside Migration 002 `ck_jobs_last_outcome_values`.
    - Enforces `UD-P2-06 Option B` SAVEPOINT rollback coupling (`STATUS_RECORDED_ONLY` is SUCCEEDED,
      ONLY `NEEDS_REVIEW` & `REJECTED_CONFLICT` trigger `requires_order_core_rollback=True`).
    - Enforces `I10` coupling (`UPDATED` content outcome must resolve to `outcome='UPDATED'`).
    - Supports `UD-P2-07 Option A` (`NEEDS_REVIEW / MISSING_FRESHNESS_TOKEN` with rollback).
    """
    assert APPLY_RESULT_OUTCOME_VALUES.issubset(JOB_LAST_OUTCOME_VALUES)
    assert len(CANONICAL_ORDER_STATUSES) == 7
    oid = uuid.uuid4()

    # 1. Dual-path success: Content DUPLICATE_IGNORED + Status STATUS_APPLIED
    res_dup_status = ApplyResult(
        outcome="STATUS_APPLIED",
        order_id=oid,
        content_outcome="DUPLICATE_IGNORED",
        content_reason="CONTENT_HASH_MATCH",
        status_outcome="STATUS_APPLIED",
        mapping_version_used=1,
        requires_order_core_rollback=False,
    )
    assert res_dup_status.to_job_state() == "SUCCEEDED"
    assert res_dup_status.content_outcome == "DUPLICATE_IGNORED"
    assert res_dup_status.status_outcome == "STATUS_APPLIED"

    # 2. Dual-path success: Content UPDATED + Status STATUS_RECORDED_ONLY -> outcome MUST stay UPDATED (I10)
    res_upd_rec = ApplyResult(
        outcome="UPDATED",
        order_id=oid,
        content_outcome="UPDATED",
        revision_no=1,
        status_outcome="STATUS_RECORDED_ONLY",
        status_reason="BACKWARD_TRANSITION",
        ignored_reason="BACKWARD_TRANSITION",
        mapping_version_used=1,
        requires_order_core_rollback=False,
    )
    assert res_upd_rec.to_job_state() == "SUCCEEDED"

    # Overwriting committed UPDATED outcome with STATUS_APPLIED violates I10 and must be rejected
    with pytest.raises(ValidationError):
        ApplyResult(
            outcome="STATUS_APPLIED",
            order_id=oid,
            content_outcome="UPDATED",
            revision_no=1,
            status_outcome="STATUS_APPLIED",
            requires_order_core_rollback=False,
        )

    # 3. STATUS_RECORDED_ONLY alone is SUCCEEDED and NEVER triggers SAVEPOINT rollback
    res_rec_only = ApplyResult(
        outcome="STATUS_RECORDED_ONLY",
        order_id=oid,
        content_outcome="DUPLICATE_IGNORED",
        content_reason="STALE_UPDATE",
        status_outcome="STATUS_RECORDED_ONLY",
        status_reason="SAME_STATUS",
        ignored_reason="SAME_STATUS",
        requires_order_core_rollback=False,
    )
    assert res_rec_only.to_job_state() == "SUCCEEDED"
    with pytest.raises(ValidationError):
        ApplyResult(
            outcome="STATUS_RECORDED_ONLY",
            order_id=oid,
            requires_order_core_rollback=True,
        )

    # 4. UD-P2-07 Option A + UD-P2-06 Option B: missing incoming freshness token -> NEEDS_REVIEW + rollback
    res_missing_tok = ApplyResult(
        outcome="NEEDS_REVIEW",
        order_id=oid,
        review_required=True,
        review_reason="MISSING_FRESHNESS_TOKEN",
        content_outcome="NEEDS_REVIEW",
        content_reason="MISSING_FRESHNESS_TOKEN",
        status_outcome="STATUS_APPLIED",
        mapping_version_used=1,
        requires_order_core_rollback=True,
    )
    assert res_missing_tok.to_job_state() == "NEEDS_REVIEW"
    assert res_missing_tok.requires_order_core_rollback is True
    assert res_missing_tok.revision_no is None

    # NEEDS_REVIEW without rollback flag or with persisted revision_no must fail closed
    with pytest.raises(ValidationError):
        ApplyResult(
            outcome="NEEDS_REVIEW",
            order_id=oid,
            review_required=True,
            review_reason="MISSING_FRESHNESS_TOKEN",
            requires_order_core_rollback=False,
        )
    with pytest.raises(ValidationError):
        ApplyResult(
            outcome="NEEDS_REVIEW",
            order_id=oid,
            review_required=True,
            review_reason="OUT_OF_ORDER_EVENT",
            content_outcome="UPDATED",
            revision_no=1,  # forbidden when rolled back!
            status_outcome="NEEDS_REVIEW",
            status_reason="OUT_OF_ORDER_EVENT",
            requires_order_core_rollback=True,
        )

    # 5. REJECTED_CONFLICT requires rollback and conflict reason
    res_conflict = ApplyResult(
        outcome="REJECTED_CONFLICT",
        order_id=oid,
        ignored_reason="IMMUTABLE_FIELD_CONFLICT",
        content_outcome="REJECTED_CONFLICT",
        content_reason="IMMUTABLE_FIELD_CONFLICT",
        requires_order_core_rollback=True,
    )
    assert res_conflict.to_job_state() == "REJECTED"

    # 6. ORDER_NOT_FOUND is a valid non-exception return value -> WAITING_FOR_ORDER
    res_missing_order = ApplyResult(
        outcome="ORDER_NOT_FOUND",
        status_outcome="ORDER_NOT_FOUND",
        requires_order_core_rollback=False,
    )
    assert res_missing_order.to_job_state() == "WAITING_FOR_ORDER"


@pytest.mark.structural
def test_slice1_environment_whitelist_and_production_fail_closed(monkeypatch: pytest.MonkeyPatch):
    """
    Verifies strict ENVIRONMENT whitelist and Mandatory Production Fail-Closed Guard (`UD-P2-02`):
    - Rejects missing, empty, or unknown ENVIRONMENT values.
    - Defaults ALLOW_DEV_MOCK_PARTNER_AUTH=False and DEV_MOCK_PARTNER_CREDENTIALS_JSON=''.
    - Rejects ALLOW_DEV_MOCK_PARTNER_AUTH=True or non-empty credentials JSON in production
      without leaking secret content.
    """
    assert ALLOWED_ENVIRONMENTS == frozenset({"development", "testing", "production"})

    for bad_env in (None, "", "   ", "staging", "prod", "dev", "local", "qa"):
        with pytest.raises(ValueError):
            validate_environment_value(bad_env)
        with pytest.raises(ValidationError):
            Settings(_env_file=None, ENVIRONMENT=bad_env)  # type: ignore[arg-type]

    # Missing ENVIRONMENT when deleted from os.environ and _env_file=None MUST fail closed
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)

    # Safe defaults in development/testing
    s_dev = Settings(_env_file=None, ENVIRONMENT="development")
    assert s_dev.ALLOW_DEV_MOCK_PARTNER_AUTH is False
    assert s_dev.DEV_MOCK_PARTNER_CREDENTIALS_JSON == ""
    assert s_dev.is_dev_mock_partner_auth_enabled() is False

    # Explicit opt-in allowed in development/testing
    s_test_mock = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        ALLOW_DEV_MOCK_PARTNER_AUTH=True,
        DEV_MOCK_PARTNER_CREDENTIALS_JSON='{"mock_a":{"secret":"synthetic-only"}}',
    )
    assert is_dev_mock_partner_auth_enabled(s_test_mock) is True

    # Production with safe hardened production settings passes (`DEF-01` + `DEF-02` + `UD-P2-02`)
    s_prod_ok = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        ALLOW_DEV_MOCK_PARTNER_AUTH=False,
        DEV_MOCK_PARTNER_CREDENTIALS_JSON="",
        SECRET_KEY="SyntheticProdAppKey!9f8e7d6c5b4a3210fedcba987654",
        JWT_SECRET_KEY="SyntheticProdJwtKey!1a2b3c4d5e6f7890abcdef123456",
        PARTNER_KEY_PEPPER_V1="SyntheticProdPepKey!0192837465abcfed0987654321ab",
        CORS_ORIGINS=["https://app.ordura.example"],
    )
    validate_production_fail_closed(s_prod_ok)
    assert is_dev_mock_partner_auth_enabled(s_prod_ok) is False

    # Production with ALLOW_DEV_MOCK_PARTNER_AUTH=True -> FAIL CLOSED (RuntimeError / ConfigurationError)
    with pytest.raises(ConfigurationError, match="FAIL-CLOSED PRODUCTION GUARD") as exc_flag:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            ALLOW_DEV_MOCK_PARTNER_AUTH=True,
        )
    assert isinstance(exc_flag.value, RuntimeError)

    # Production with non-empty DEV_MOCK_PARTNER_CREDENTIALS_JSON -> FAIL CLOSED & REDACTED
    secret_json = f'{{"mock_a":{{"secret":"{SENTINEL_SECRET}"}}}}'
    with pytest.raises(ConfigurationError, match="FAIL-CLOSED PRODUCTION GUARD") as exc_cred:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            ALLOW_DEV_MOCK_PARTNER_AUTH=False,
            DEV_MOCK_PARTNER_CREDENTIALS_JSON=secret_json,
        )
    assert isinstance(exc_cred.value, RuntimeError)
    assert SENTINEL_SECRET not in str(exc_cred.value)


@pytest.mark.structural
def test_slice1_lk8_worker_timing_invariants_and_rate_limit_config():
    """
    Verifies exact `LK-8` timing defaults, violation errors naming each broken invariant (`T15`),
    and process-local rate-limit config without any Slice 3 intake endpoint registered.
    """
    s_default = Settings(_env_file=None, ENVIRONMENT="testing")
    assert s_default.WORKER_LEASE_SECONDS == 60
    assert s_default.WORKER_HEARTBEAT_INTERVAL_SECONDS == 20
    assert s_default.WORKER_REAPER_INTERVAL_SECONDS == 15
    assert s_default.WORKER_RELEASER_INTERVAL_SECONDS == 5
    assert s_default.WORKER_SWEEPER_INTERVAL_SECONDS == 60
    assert s_default.WORKER_T2_DEADLINE_SECONDS == 45
    assert s_default.WORKER_STATEMENT_TIMEOUT_MS == 15000
    assert s_default.WORKER_LOCK_TIMEOUT_MS == 5000
    assert s_default.WORKER_IDLE_IN_TX_TIMEOUT_MS == 30000
    assert s_default.HEARTBEAT_STATEMENT_TIMEOUT_MS == 5000

    # Defaults pass cleanly
    validate_worker_timing_invariants(s_default)
    s_default.validate_worker_timing_invariants()

    # Process-local rate-limit configuration (A9) defaults & bounds
    assert s_default.INTAKE_RATE_LIMIT_ENABLED is True
    assert s_default.INTAKE_RATE_LIMIT_MAX_REQUESTS >= 1
    assert s_default.INTAKE_RATE_LIMIT_WINDOW_SECONDS >= 1
    assert s_default.INTAKE_MAX_PAYLOAD_BYTES == 262144
    assert s_default.INTAKE_MAX_JSON_DEPTH == 64

    # Verify Slice 3 intake endpoint has NOT been implemented in Slice 1
    from backend.app.main import app

    route_paths = {getattr(r, "path", "") for r in app.routes}
    assert not any("/ingest" in p for p in route_paths)

    # Every LK-8 invariant violation must raise RuntimeError/ConfigurationError naming the invariant
    invalid_cases = [
        ({"WORKER_LEASE_SECONDS": 0}, "positive_timing"),
        ({"WORKER_HEARTBEAT_INTERVAL_SECONDS": 30}, r"Lease >= 3 \* Heartbeat"),
        ({"WORKER_REAPER_INTERVAL_SECONDS": 16}, r"Reaper <= Lease / 4"),
        ({"WORKER_STATEMENT_TIMEOUT_MS": 31000}, r"statement_timeout <= Lease / 2"),
        ({"WORKER_IDLE_IN_TX_TIMEOUT_MS": 31000}, r"idle_in_transaction <= Lease / 2"),
        ({"WORKER_LOCK_TIMEOUT_MS": 16000}, r"lock_timeout <= statement_timeout"),
        ({"WORKER_T2_DEADLINE_SECONDS": 60}, r"T2_deadline < Lease"),
        ({"WORKER_T2_DEADLINE_SECONDS": 65}, r"T2_deadline < Lease"),
        ({"HEARTBEAT_STATEMENT_TIMEOUT_MS": 20000}, r"heartbeat_statement_timeout < Heartbeat"),
    ]
    for overrides, expected_pattern in invalid_cases:
        bad_cfg = Settings(_env_file=None, ENVIRONMENT="testing", **overrides)
        with pytest.raises(ConfigurationError, match=expected_pattern) as exc_info:
            validate_worker_timing_invariants(bad_cfg)
        assert isinstance(exc_info.value, RuntimeError)


@pytest.mark.structural
def test_slice1_worker_dsn_validation_and_role_guards_offline(monkeypatch: pytest.MonkeyPatch):
    """
    Verifies fail-closed worker DSN validation and role identity guards for all 3 worker roles
    (`ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`):
    - Zero fallback to `APP_DATABASE_URL`, `DATABASE_URL`, or `POSTGRES_USER`.
    - Rejects wrong roles, malformed URLs, non-PostgreSQL drivers, missing DB names with zero secret leakage.
    - Enforces `session_user == current_user == expected_role`, `rolsuper=False`, `rolbypassrls=False`.
    """
    worker_specs = (
        ("WORKER_QUEUE_DATABASE_URL", REQUIRED_WORKER_QUEUE_ROLE, get_queue_session_factory),
        ("WORKER_PARSE_DATABASE_URL", REQUIRED_WORKER_PARSE_ROLE, get_parse_raw_session_factory),
        ("WORKER_APPLY_DATABASE_URL", REQUIRED_WORKER_APPLY_ROLE, get_t2_session_factory),
    )
    app_dsn = f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    pg_dsn = f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"

    monkeypatch.setenv("APP_DATABASE_URL", app_dsn)
    monkeypatch.setenv("DATABASE_URL", pg_dsn)
    monkeypatch.setenv("POSTGRES_USER", "postgres")
    for env_var, _, _ in worker_specs:
        monkeypatch.delenv(env_var, raising=False)
    reset_worker_engine_caches()

    try:
        # 1. Missing worker DSN MUST fail closed (never falls back to ordura_app or postgres)
        for env_var, role, getter in worker_specs:
            with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD") as e1:
                resolve_worker_database_url(role)
            assert SENTINEL_SECRET not in str(e1.value)

            with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD") as e2:
                getter()
            assert SENTINEL_SECRET not in str(e2.value)

        with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD"):
            get_heartbeat_autocommit_engine()

        # 2. Wrong role or malformed DSN MUST fail closed with zero secret leakage
        for env_var, role, _ in worker_specs:
            other_roles = [
                "postgres",
                "ordura_app",
                "ordura_migrator",
                *(r for _, r, _ in worker_specs if r != role),
            ]
            for wrong_role in other_roles:
                bad_dsn = f"postgresql://{wrong_role}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
                with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD") as exc:
                    validate_worker_database_url(bad_dsn, expected_role=role, env_var=env_var)
                assert SENTINEL_SECRET not in str(exc.value)
                assert bad_dsn not in str(exc.value)

            for malformed in (
                "",
                "   ",
                f"sqlite+aiosqlite:///{SENTINEL_SECRET}.db",
                "postgresql://127.0.0.1:15432/ordura_test",
                f"postgresql://{role}:{SENTINEL_SECRET}@127.0.0.1:15432/",
            ):
                with pytest.raises(WorkerDatabaseGuardError) as exc_m:
                    validate_worker_database_url(malformed, expected_role=role, env_var=env_var)
                assert SENTINEL_SECRET not in str(exc_m.value)

        # 3. Valid worker DSN accepted, normalized, and builds guarded engine without connecting
        for env_var, role, getter in worker_specs:
            valid_dsn = f"postgresql://{role}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
            norm = validate_worker_database_url(valid_dsn, expected_role=role)
            assert norm.startswith(f"postgresql+asyncpg://{role}:")

            monkeypatch.setenv(env_var, valid_dsn)
            factory = getter()
            assert factory is not None
            eng, _ = create_worker_session_factory(valid_dsn, expected_role=role, testing=True)
            assert len(eng.sync_engine.pool.dispatch.connect) >= 1
            assert len(eng.sync_engine.pool.dispatch.checkout) >= 1

        hb_eng = get_heartbeat_autocommit_engine()
        assert len(hb_eng.sync_engine.pool.dispatch.connect) >= 1
        assert len(hb_eng.sync_engine.pool.dispatch.checkout) >= 1
        with pytest.raises(WorkerDatabaseGuardError):
            create_heartbeat_autocommit_engine(
                f"postgresql://ordura_worker_apply:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
                expected_role=REQUIRED_WORKER_APPLY_ROLE,
            )

        # 4. Live row identity assertions for worker roles
        for role in (REQUIRED_WORKER_QUEUE_ROLE, REQUIRED_WORKER_PARSE_ROLE, REQUIRED_WORKER_APPLY_ROLE):
            assert _assert_worker_role_identity_row(
                (role, role, False, False, False, False), expected_role=role
            ) == (role, role)

            # Reject elevated privileges, SET ROLE masking, or wrong role
            for bad_row in (
                None,
                (role, role, True, False, True, False),  # rolsuper=True
                (role, role, False, True, False, True),  # rolbypassrls=True
                ("postgres", role, True, True, False, False),  # SET LOCAL ROLE masking
                ("ordura_app", "ordura_app", False, False, False, False),  # wrong role
            ):
                with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD"):
                    _assert_worker_role_identity_row(bad_row, expected_role=role)
    finally:
        reset_worker_engine_caches()


@pytest.mark.structural
def test_slice1_runtime_modules_contain_no_set_role_or_set_local_role():
    """
    AST verification across all Slice 1 runtime modules proving ZERO executable SQL or calls
    contain `SET ROLE` or `SET LOCAL ROLE`.
    """
    target_files = (
        REPO_ROOT / "backend" / "app" / "core" / "config.py",
        REPO_ROOT / "backend" / "app" / "core" / "database.py",
        REPO_ROOT / "backend" / "app" / "core" / "rls.py",
        REPO_ROOT / "backend" / "app" / "core" / "exceptions.py",
        REPO_ROOT / "backend" / "app" / "schemas" / "common.py",
        REPO_ROOT / "backend" / "app" / "schemas" / "ingestion.py",
    )

    def _extract_strings(node: ast.AST) -> list[str]:
        return [
            sub.value
            for sub in ast.walk(node)
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str)
        ]

    for path in target_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func_name = ""
                if isinstance(node.func, ast.Name):
                    func_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    func_name = node.func.attr
                if func_name in {"text", "execute"}:
                    for literal in _extract_strings(node):
                        upper = literal.upper()
                        assert "SET LOCAL ROLE" not in upper, f"Forbidden SQL in {path.name}: {literal!r}"
                        assert "SET ROLE" not in upper, f"Forbidden SQL in {path.name}: {literal!r}"

    assert ALLOWED_WORKER_ROLE_NAMES == frozenset(
        {WORKER_QUEUE_ROLE_NAME, WORKER_PARSE_ROLE_NAME, WORKER_APPLY_ROLE_NAME}
    )


@pytest.mark.structural
def test_slice1_lk8_wired_into_worker_startup_and_no_bypass(monkeypatch: pytest.MonkeyPatch):
    """
    Verifies Finding 1 (`LK-8` startup wiring — fail-closed BEFORE engine construction):
    1. Valid `LK-8` timings allow constructing all worker factories and heartbeat engine.
    2. Invalid `LK-8` timings (via env vars OR explicit timeout overrides) prevent worker
       startup and block EVERY worker engine construction path — proving `create_async_engine`
       is called 0 times when `LK-8` validation fails.
    3. No alternate bypass path exists (including direct calls to `create_role_async_engine`
       with any worker role URL, and warm caches never mask newly invalid env timings).
    """
    q_dsn = f"postgresql://{REQUIRED_WORKER_QUEUE_ROLE}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    p_dsn = f"postgresql://{REQUIRED_WORKER_PARSE_ROLE}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    a_dsn = f"postgresql://{REQUIRED_WORKER_APPLY_ROLE}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    app_dsn = f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"

    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("WORKER_QUEUE_DATABASE_URL", q_dsn)
    monkeypatch.setenv("WORKER_PARSE_DATABASE_URL", p_dsn)
    monkeypatch.setenv("WORKER_APPLY_DATABASE_URL", a_dsn)
    reset_worker_engine_caches()

    try:
        # 1. Valid default LK-8 settings allow full worker bootstrap & individual factories
        valid_cfg = resolve_validated_worker_settings()
        assert valid_cfg.WORKER_LEASE_SECONDS == 60
        factories = initialize_worker_runtime_factories()
        assert set(factories.keys()) == {
            "queue_session_factory",
            "heartbeat_autocommit_engine",
            "parse_raw_session_factory",
            "t2_session_factory",
        }
        assert factories["queue_session_factory"] is get_queue_session_factory()
        assert factories["parse_raw_session_factory"] is get_parse_raw_session_factory()
        assert factories["t2_session_factory"] is get_t2_session_factory()
        assert factories["heartbeat_autocommit_engine"] is get_heartbeat_autocommit_engine()

        # 2. Invalid LK-8 settings via env MUST block EVERY path BEFORE create_async_engine()
        #    (even with previously warmed worker caches!)
        engine_calls: list[tuple[tuple, dict]] = []

        def _forbid_engine_creation(*args, **kwargs):
            engine_calls.append((args, kwargs))
            raise AssertionError("create_async_engine MUST NOT be called when LK-8 validation fails!")

        monkeypatch.setattr(database_module, "create_async_engine", _forbid_engine_creation)
        monkeypatch.setenv("WORKER_HEARTBEAT_INTERVAL_SECONDS", "30")  # violates Lease >= 3 * Heartbeat

        # Authoritative worker startup entrypoint fails closed -> worker cannot start
        with pytest.raises(ConfigurationError, match=r"Lease >= 3 \* Heartbeat"):
            initialize_worker_runtime_factories()

        # Every getter fails closed (warm cache cannot bypass fresh LK-8 validation)
        for getter in (
            get_queue_session_factory,
            get_parse_raw_session_factory,
            get_t2_session_factory,
            get_heartbeat_autocommit_engine,
        ):
            with pytest.raises(ConfigurationError, match=r"Lease >= 3 \* Heartbeat"):
                getter()

        # Direct factory constructors fail closed
        for role, dsn in (
            (REQUIRED_WORKER_QUEUE_ROLE, q_dsn),
            (REQUIRED_WORKER_PARSE_ROLE, p_dsn),
            (REQUIRED_WORKER_APPLY_ROLE, a_dsn),
        ):
            with pytest.raises(ConfigurationError, match=r"Lease >= 3 \* Heartbeat"):
                create_worker_session_factory(dsn, expected_role=role, testing=True)

        with pytest.raises(ConfigurationError, match=r"Lease >= 3 \* Heartbeat"):
            create_heartbeat_autocommit_engine(q_dsn, testing=True)

        # Alternate low-level path (`create_role_async_engine`) MUST NOT bypass LK-8 for worker roles
        for dsn in (q_dsn, p_dsn, a_dsn):
            with pytest.raises(ConfigurationError, match=r"Lease >= 3 \* Heartbeat"):
                create_role_async_engine(dsn, testing=True)
        with pytest.raises(ConfigurationError, match=r"Lease >= 3 \* Heartbeat"):
            create_role_async_engine(q_dsn, isolation_level="AUTOCOMMIT", testing=True)

        assert engine_calls == [], f"Engine creation was erroneously attempted: {engine_calls}"

        # 3. Restore valid env timings and prove explicit invalid timeout kwargs ALSO fail closed
        monkeypatch.setenv("WORKER_HEARTBEAT_INTERVAL_SECONDS", "20")
        with pytest.raises(ConfigurationError, match=r"statement_timeout <= Lease / 2"):
            create_worker_session_factory(
                a_dsn,
                expected_role=REQUIRED_WORKER_APPLY_ROLE,
                statement_timeout_ms=35000,
                testing=True,
            )
        with pytest.raises(ConfigurationError, match=r"lock_timeout <= statement_timeout"):
            create_worker_session_factory(
                a_dsn,
                expected_role=REQUIRED_WORKER_APPLY_ROLE,
                statement_timeout_ms=10000,
                lock_timeout_ms=12000,
                testing=True,
            )
        with pytest.raises(ConfigurationError, match=r"idle_in_transaction <= Lease / 2"):
            create_role_async_engine(
                p_dsn,
                idle_in_transaction_session_timeout_ms=35000,
                testing=True,
            )
        with pytest.raises(ConfigurationError, match=r"heartbeat_statement_timeout < Heartbeat"):
            create_heartbeat_autocommit_engine(
                q_dsn,
                statement_timeout_ms=20000,
                testing=True,
            )
        with pytest.raises(ConfigurationError, match=r"heartbeat_statement_timeout < Heartbeat"):
            create_role_async_engine(
                q_dsn,
                statement_timeout_ms=25000,
                isolation_level="AUTOCOMMIT",
                testing=True,
            )
        assert engine_calls == []

        # 4. Non-worker `ordura_app` URL on `create_role_async_engine` is NOT blocked by worker LK-8
        monkeypatch.undo()
        app_eng = create_role_async_engine(app_dsn, testing=True)
        assert app_eng is not None
    finally:
        reset_worker_engine_caches()


@pytest.mark.structural
def test_slice1_source_extras_deep_immutability_and_json_serialization():
    """
    Verifies Finding 3 (`source_extras` deep immutability across CanonicalEvent &
    NormalizedCanonicalEvent / ResolvedEvent):
    - Blocks direct field reassignment, top-level key mutation, nested dict mutation,
      nested list mutation, and multi-level nested structure mutation.
    - Guarantees post-construction mutations to caller input dict/lists do NOT affect models.
    - Preserves exact Pydantic v2 JSON serialization (`model_dump`, `model_dump(mode='json')`,
      `model_dump_json`, round-trip `model_validate_json`, and `model_json_schema`).
    """
    ts_utc = SourceTimestampValue(raw_value="2026-12-08T11:30:00Z", has_explicit_offset=True)
    utc_dt = datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)
    item = _sample_item()

    raw_extras: dict = {
        "channel": "mobile_ios",
        "flags": ["vip", "contactless"],
        "nested_dict": {"driver_note": "ring bell", "priority": 1},
        "deep": {
            "matrix": [
                {"level3": {"tags": ["alpha", "beta"], "meta": {"enabled": True, "score": 9.5}}},
                [1, 2, {"inner_key": "original"}],
            ]
        },
    }
    expected_plain = json.loads(json.dumps(raw_extras))

    ce = CanonicalEvent(
        kind="ORDER_UPSERT",
        source_code="mock_partner_a",
        external_store_id="STORE-1",
        external_order_id="ORD-EXTRAS-1",
        event_time=ts_utc,
        placed_at=ts_utc,
        currency="SAR",
        total_amount=Decimal("49.000"),
        items=(item,),
        source_extras=raw_extras,
    )
    nce = NormalizedCanonicalEvent(
        kind="ORDER_UPSERT",
        source_code="mock_partner_a",
        external_store_id="STORE-1",
        external_order_id="ORD-EXTRAS-1",
        event_time=utc_dt,
        placed_at=utc_dt,
        currency="SAR",
        total_amount=Decimal("49.000"),
        items=(item,),
        source_extras=raw_extras,
    )
    # Passing already-frozen `ce.source_extras` into NormalizedCanonicalEvent must also succeed
    nce_from_frozen = NormalizedCanonicalEvent(
        kind="ORDER_UPSERT",
        source_code="mock_partner_a",
        external_store_id="STORE-1",
        external_order_id="ORD-EXTRAS-1",
        event_time=utc_dt,
        placed_at=utc_dt,
        currency="SAR",
        total_amount=Decimal("49.000"),
        items=(item,),
        source_extras=ce.source_extras,
    )

    # Mutate caller's original input aggressively at EVERY nesting level AFTER construction
    raw_extras["channel"] = "TAMPERED"
    raw_extras["injected_top"] = True
    raw_extras["flags"].append("INJECTED")
    raw_extras["flags"][0] = "TAMPERED"
    raw_extras["nested_dict"]["priority"] = 999
    raw_extras["deep"]["matrix"][0]["level3"]["tags"].append("INJECTED")
    raw_extras["deep"]["matrix"][0]["level3"]["meta"]["enabled"] = False
    raw_extras["deep"]["matrix"][1][2]["inner_key"] = "TAMPERED"

    for model in (ce, nce, nce_from_frozen):
        assert model.source_extras is not None
        assert isinstance(model.source_extras, MappingProxyType)
        assert isinstance(model.source_extras["nested_dict"], MappingProxyType)
        assert isinstance(model.source_extras["flags"], tuple)
        assert isinstance(model.source_extras["deep"]["matrix"], tuple)
        assert isinstance(model.source_extras["deep"]["matrix"][0], MappingProxyType)
        assert isinstance(model.source_extras["deep"]["matrix"][0]["level3"]["tags"], tuple)
        assert isinstance(model.source_extras["deep"]["matrix"][1][2], MappingProxyType)

        # Verify caller post-construction mutation had ZERO effect on model
        assert model.source_extras["channel"] == "mobile_ios"
        assert "injected_top" not in model.source_extras
        assert model.source_extras["flags"] == ("vip", "contactless")
        assert model.source_extras["nested_dict"]["priority"] == 1
        assert model.source_extras["deep"]["matrix"][0]["level3"]["tags"] == ("alpha", "beta")
        assert model.source_extras["deep"]["matrix"][0]["level3"]["meta"]["enabled"] is True
        assert model.source_extras["deep"]["matrix"][1][2]["inner_key"] == "original"

        # 1. Direct field reassignment rejected
        with pytest.raises(ValidationError):
            model.source_extras = {"new": 1}  # type: ignore[misc]

        # 2. Top-level dict mutation rejected
        with pytest.raises(TypeError):
            model.source_extras["channel"] = "web"  # type: ignore[index]
        with pytest.raises(TypeError):
            del model.source_extras["channel"]  # type: ignore[attr-defined]

        # 3. Nested dict mutation rejected
        with pytest.raises(TypeError):
            model.source_extras["nested_dict"]["priority"] = 42  # type: ignore[index]

        # 4. Nested list mutation rejected
        with pytest.raises(TypeError):
            model.source_extras["flags"][0] = "changed"  # type: ignore[index]
        with pytest.raises(AttributeError):
            model.source_extras["flags"].append("extra")  # type: ignore[attr-defined]

        # 5. Multi-level nested mutation rejected
        with pytest.raises(TypeError):
            model.source_extras["deep"]["matrix"][0]["level3"]["meta"]["enabled"] = False  # type: ignore[index]
        with pytest.raises(AttributeError):
            model.source_extras["deep"]["matrix"][0]["level3"]["tags"].append("gamma")  # type: ignore[attr-defined]
        with pytest.raises(TypeError):
            model.source_extras["deep"]["matrix"][1][2]["inner_key"] = "mutated"  # type: ignore[index]

        # 6. JSON serialization preserves exact external contract shape & stays decoupled
        dumped_py = model.model_dump()
        dumped_json_mode = model.model_dump(mode="json")
        dumped_str = model.model_dump_json()
        assert dumped_py["source_extras"] == expected_plain
        assert dumped_json_mode["source_extras"] == expected_plain
        assert json.loads(dumped_str)["source_extras"] == expected_plain

        # Mutating dumped dict must NOT mutate the model
        dumped_py["source_extras"]["nested_dict"]["priority"] = -1
        assert model.source_extras["nested_dict"]["priority"] == 1

    # Round-trip JSON validation reconstructs a deeply immutable CanonicalEvent
    ce_roundtrip = CanonicalEvent.model_validate_json(ce.model_dump_json())
    assert ce_roundtrip == ce
    assert isinstance(ce_roundtrip.source_extras, MappingProxyType)
    with pytest.raises(TypeError):
        ce_roundtrip.source_extras["nested_dict"]["priority"] = 7  # type: ignore[index]

    # Pydantic v2 JSON schema generation remains intact
    assert "source_extras" in CanonicalEvent.model_json_schema()["properties"]
    assert "source_extras" in NormalizedCanonicalEvent.model_json_schema()["properties"]

    # Negative validation: circular refs, non-string nested keys, NaN, and >16384 bytes rejected
    cyclic: dict = {}
    cyclic["self"] = cyclic
    for bad_extras in (
        cyclic,
        {"nested": {1: "int-key-invalid"}},
        {"bad_float": float("nan")},
        {"oversized": "x" * 16400},
    ):
        with pytest.raises(ValidationError):
            CanonicalEvent(
                kind="STATUS_CHANGE",
                source_code="mock_partner_a",
                external_store_id="STORE-1",
                external_order_id="ORD-BAD",
                event_time=ts_utc,
                source_status_raw="READY",
                source_extras=bad_extras,
            )


@pytest.mark.structural
def test_slice1_source_timestamp_preserves_raw_value_verbatim():
    """
    Verifies Finding 4 (`SourceTimestampValue.raw_value` verbatim preservation):
    - Leading spaces, trailing spaces, and both are preserved verbatim without trimming.
    - Parsing and UTC normalization use a separate trimmed copy without mutating `raw_value`.
    - Empty strings, whitespace-only strings, and NUL bytes are rejected.
    """
    cases = (
        ("   2026-12-08T14:30:00+03:00", True, None, datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)),
        ("2026-12-08T11:30:00Z   ", True, None, datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)),
        ("  2026-12-08T14:30:00+03:00  ", True, None, datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)),
        ("\t 2026-12-08T14:30:00 \n", False, "Asia/Riyadh", datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)),
        ("2026-12-08 14:30:00  ", False, "Asia/Riyadh", datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)),
    )
    for raw_str, explicit_offset, declared_tz, expected_utc in cases:
        ts = SourceTimestampValue(raw_value=raw_str, has_explicit_offset=explicit_offset)
        assert ts.raw_value == raw_str
        resolved = resolve_source_timestamp_to_utc(ts, declared_timezone=declared_tz)
        assert resolved == expected_utc
        assert ts.raw_value == raw_str

    # Verbatim preservation inside CanonicalEvent and across JSON round-trip
    verbatim_raw = "  2026-12-08T14:30:00+03:00  "
    ce = CanonicalEvent(
        kind="STATUS_CHANGE",
        source_code="mock_partner_a",
        external_store_id="STORE-1",
        external_order_id="ORD-RAW-TS",
        event_time=SourceTimestampValue(raw_value=verbatim_raw, has_explicit_offset=True),
        source_status_raw="READY",
    )
    assert ce.event_time.raw_value == verbatim_raw
    ce_rt = CanonicalEvent.model_validate_json(ce.model_dump_json())
    assert ce_rt.event_time.raw_value == verbatim_raw

    # Empty, whitespace-only, and NUL-byte strings MUST be rejected
    for bad_raw in ("", " ", "     ", "\t\n\r ", "2026-12-08T11:30:00Z\x00"):
        with pytest.raises(ValidationError):
            SourceTimestampValue(raw_value=bad_raw, has_explicit_offset=True)
        with pytest.raises(ValidationError):
            SourceTimestampValue(raw_value=bad_raw, has_explicit_offset=False)


@pytest.mark.structural
def test_slice1_aud_s1_05_direct_worker_engine_attaches_guards_without_duplicates(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Offline verification for AUD-S1-05 (`create_role_async_engine` worker identity pool guards):
    1. Direct `create_role_async_engine(worker_url)` attaches BOTH `connect` and `checkout`
       guards for all 3 worker roles (`READ COMMITTED` and `AUTOCOMMIT` heartbeat).
    2. Attached listeners actively verify live role identity rows (accepting exact role,
       rejecting wrong/superuser roles, closing on bad connect and invalidating on bad checkout).
    3. Non-worker URLs (`ordura_app`, `ordura_migrator`) do NOT receive worker guards.
    4. `create_worker_session_factory`, `create_heartbeat_autocommit_engine`, all public getters,
       and repeated `_attach_worker_role_pool_guards` calls register ZERO duplicate listeners
       (strictly idempotent; conflicting role guard registration fails closed).
    5. Invalid `LK-8` configuration fails closed BEFORE `create_async_engine` is ever called.
    """
    q_dsn = f"postgresql://{REQUIRED_WORKER_QUEUE_ROLE}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    p_dsn = f"postgresql://{REQUIRED_WORKER_PARSE_ROLE}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    a_dsn = f"postgresql://{REQUIRED_WORKER_APPLY_ROLE}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    app_dsn = f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    mig_dsn = f"postgresql://ordura_migrator:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"

    class _FakeCursor:
        def __init__(self, row):
            self._row = row
            self.executed_sql: list[str] = []
            self.closed = False

        def execute(self, sql: str) -> None:
            self.executed_sql.append(sql)

        def fetchone(self):
            return self._row

        def close(self) -> None:
            self.closed = True

    class _FakeDbapiConn:
        def __init__(self, row):
            self._row = row
            self.closed = False
            self.rolled_back = 0

        def cursor(self) -> _FakeCursor:
            return _FakeCursor(self._row)

        def rollback(self) -> None:
            self.rolled_back += 1

        def close(self) -> None:
            self.closed = True

    class _FakeConnRecord:
        def __init__(self):
            self.info: dict = {}

    class _FakeConnProxy:
        def __init__(self):
            self.invalidated_with: list[Exception] = []

        def invalidate(self, e=None) -> None:
            self.invalidated_with.append(e)

    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("WORKER_QUEUE_DATABASE_URL", q_dsn)
    monkeypatch.setenv("WORKER_PARSE_DATABASE_URL", p_dsn)
    monkeypatch.setenv("WORKER_APPLY_DATABASE_URL", a_dsn)
    reset_worker_engine_caches()

    try:
        # Baseline listener count on an unguarded non-worker engine
        app_eng = create_role_async_engine(app_dsn, testing=True)
        mig_eng = create_role_async_engine(mig_dsn, testing=True)
        baseline_connect = len(app_eng.sync_engine.pool.dispatch.connect)
        baseline_checkout = len(app_eng.sync_engine.pool.dispatch.checkout)

        # Non-worker roles must NOT receive worker-specific guards
        assert getattr(app_eng.sync_engine, "_ordura_f14_role_guard_spec", None) is None
        assert getattr(mig_eng.sync_engine, "_ordura_f14_role_guard_spec", None) is None
        assert len(mig_eng.sync_engine.pool.dispatch.connect) == baseline_connect
        assert len(mig_eng.sync_engine.pool.dispatch.checkout) == baseline_checkout

        # 1. Direct create_role_async_engine(worker_url) attaches exact 1 connect + 1 checkout guard
        worker_cases = (
            (REQUIRED_WORKER_QUEUE_ROLE, q_dsn, "READ COMMITTED"),
            (REQUIRED_WORKER_QUEUE_ROLE, q_dsn, "AUTOCOMMIT"),
            (REQUIRED_WORKER_PARSE_ROLE, p_dsn, "READ COMMITTED"),
            (REQUIRED_WORKER_APPLY_ROLE, a_dsn, "READ COMMITTED"),
        )
        for role, dsn, iso in worker_cases:
            direct_eng = create_role_async_engine(dsn, isolation_level=iso, testing=True)
            assert len(direct_eng.sync_engine.pool.dispatch.connect) == baseline_connect + 1
            assert len(direct_eng.sync_engine.pool.dispatch.checkout) == baseline_checkout + 1
            assert getattr(direct_eng.sync_engine, "_ordura_f14_role_guard_spec")[0] == role

            # Exercise the actual attached connect & checkout listeners offline using fake DBAPI conns
            connect_fn = list(direct_eng.sync_engine.pool.dispatch.connect)[-1]
            checkout_fn = list(direct_eng.sync_engine.pool.dispatch.checkout)[-1]

            # Valid worker role passes connect, marks record, skips redundant first checkout,
            # and re-verifies on subsequent pooled checkout!
            good_conn = _FakeDbapiConn((role, role, False, False, False, False))
            rec = _FakeConnRecord()
            proxy = _FakeConnProxy()
            connect_fn(good_conn, rec)
            assert good_conn.rolled_back == 1 and good_conn.closed is False
            checkout_fn(good_conn, rec, proxy)  # first checkout after connect consumes marker
            assert good_conn.rolled_back == 1
            checkout_fn(good_conn, rec, proxy)  # second (reused) checkout executes live role query
            assert good_conn.rolled_back == 2 and proxy.invalidated_with == []

            # Bad role on connect fails closed and closes DBAPI connection
            bad_conn = _FakeDbapiConn(("postgres", "postgres", True, True, True, True))
            with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD"):
                connect_fn(bad_conn, _FakeConnRecord())
            assert bad_conn.closed is True

            # Bad/masked role on reused checkout fails closed and invalidates pooled proxy
            masked_conn = _FakeDbapiConn(("postgres", role, True, True, False, False))
            bad_proxy = _FakeConnProxy()
            with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD"):
                checkout_fn(masked_conn, _FakeConnRecord(), bad_proxy)
            assert len(bad_proxy.invalidated_with) == 1

            # Idempotent re-attachment registers ZERO duplicate listeners
            _attach_worker_role_pool_guards(direct_eng, expected_role=role)
            assert len(direct_eng.sync_engine.pool.dispatch.connect) == baseline_connect + 1
            assert len(direct_eng.sync_engine.pool.dispatch.checkout) == baseline_checkout + 1

            # Conflicting role guard attachment fails closed
            other_role = (
                REQUIRED_WORKER_APPLY_ROLE
                if role != REQUIRED_WORKER_APPLY_ROLE
                else REQUIRED_WORKER_QUEUE_ROLE
            )
            with pytest.raises(WorkerDatabaseGuardError, match="Conflicting role guard registration"):
                _attach_worker_role_pool_guards(direct_eng, expected_role=other_role)

        # 2. Existing factory paths & getters register ZERO duplicate listeners
        for role, dsn in (
            (REQUIRED_WORKER_QUEUE_ROLE, q_dsn),
            (REQUIRED_WORKER_PARSE_ROLE, p_dsn),
            (REQUIRED_WORKER_APPLY_ROLE, a_dsn),
        ):
            sf_eng, _ = create_worker_session_factory(dsn, expected_role=role, testing=True)
            assert len(sf_eng.sync_engine.pool.dispatch.connect) == baseline_connect + 1
            assert len(sf_eng.sync_engine.pool.dispatch.checkout) == baseline_checkout + 1

        hb_eng = create_heartbeat_autocommit_engine(q_dsn, testing=True)
        assert len(hb_eng.sync_engine.pool.dispatch.connect) == baseline_connect + 1
        assert len(hb_eng.sync_engine.pool.dispatch.checkout) == baseline_checkout + 1

        factories = initialize_worker_runtime_factories()
        for key in ("queue_session_factory", "parse_raw_session_factory", "t2_session_factory"):
            bound_eng = factories[key].kw["bind"]
            assert len(bound_eng.sync_engine.pool.dispatch.connect) == baseline_connect + 1
            assert len(bound_eng.sync_engine.pool.dispatch.checkout) == baseline_checkout + 1
        hb_from_init = factories["heartbeat_autocommit_engine"]
        assert len(hb_from_init.sync_engine.pool.dispatch.connect) == baseline_connect + 1
        assert len(hb_from_init.sync_engine.pool.dispatch.checkout) == baseline_checkout + 1

        # 3. Invalid LK-8 still fails closed BEFORE create_async_engine is invoked
        calls: list[tuple] = []
        monkeypatch.setattr(
            database_module,
            "create_async_engine",
            lambda *a, **kw: calls.append((a, kw)),
        )
        monkeypatch.setenv("WORKER_T2_DEADLINE_SECONDS", "60")  # violates T2_deadline < Lease (60)
        for dsn in (q_dsn, p_dsn, a_dsn):
            with pytest.raises(ConfigurationError, match=r"T2_deadline < Lease"):
                create_role_async_engine(dsn, testing=True)
        with pytest.raises(ConfigurationError, match=r"T2_deadline < Lease"):
            initialize_worker_runtime_factories()
        assert calls == []
    finally:
        reset_worker_engine_caches()


@pytest.mark.structural
def test_slice1_aud_s1_07_apply_result_cross_field_matrix():
    """
    Table-driven offline verification for AUD-S1-07 (`ApplyResult` cross-field invariants
    aligned strictly with `Plan v1.7.0-draft §7 Slice 5` and `UD-P2-06 Approved Option B`):
    - Accepts EVERY valid dual-path (`ORDER_UPSERT`), new-order (`CREATED`), single-path
      (`STATUS_CHANGE`), and pre-path (`content_outcome=None, status_outcome=None`) combination.
    - Rejects EVERY genuinely contradictory combination (including partial SUCCEEDED masking
      NEEDS_REVIEW/REJECTED_CONFLICT, NEEDS_REVIEW overriding REJECTED_CONFLICT, dropped
      independent status on DUPLICATE_IGNORED/STALE_UPDATE, I10 violations, ORDER_NOT_FOUND
      mismatch, and rollback flag contradiction).
    """
    oid = uuid.uuid4()

    # 1. Exhaustive valid matrix: (label, kwargs, expected_job_state, expected_rollback)
    valid_cases: list[tuple[str, dict, str, bool]] = [
        # ORDER_UPSERT — New order CREATED
        (
            "created_initial_applied",
            dict(
                outcome="CREATED",
                order_id=oid,
                order_created=True,
                content_outcome="CREATED",
                status_outcome="INITIAL_APPLIED",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "created_default_new_no_mapping",
            dict(
                outcome="CREATED",
                order_id=oid,
                order_created=True,
                content_outcome="CREATED",
                status_outcome="INITIAL_APPLIED",
                mapping_version_used=None,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        # ORDER_UPSERT — Existing order UPDATED x all 4 succeeded status outcomes (I10 -> outcome='UPDATED')
        (
            "updated_plus_status_none",
            dict(
                outcome="UPDATED",
                order_id=oid,
                content_outcome="UPDATED",
                revision_no=1,
                status_outcome="NONE",
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "updated_plus_status_duplicate",
            dict(
                outcome="UPDATED",
                order_id=oid,
                content_outcome="UPDATED",
                revision_no=1,
                status_outcome="DUPLICATE_IGNORED",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "updated_plus_status_recorded_only",
            dict(
                outcome="UPDATED",
                order_id=oid,
                content_outcome="UPDATED",
                revision_no=2,
                status_outcome="STATUS_RECORDED_ONLY",
                status_reason="BACKWARD_TRANSITION",
                ignored_reason="BACKWARD_TRANSITION",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "updated_plus_status_applied",
            dict(
                outcome="UPDATED",
                order_id=oid,
                content_outcome="UPDATED",
                revision_no=2,
                status_outcome="STATUS_APPLIED",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        # ORDER_UPSERT — Existing order DUPLICATE_IGNORED / STALE_UPDATE x independent status path
        (
            "dup_content_plus_status_applied",
            dict(
                outcome="STATUS_APPLIED",
                order_id=oid,
                content_outcome="DUPLICATE_IGNORED",
                content_reason="CONTENT_HASH_MATCH",
                status_outcome="STATUS_APPLIED",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "stale_content_plus_status_applied",
            dict(
                outcome="STATUS_APPLIED",
                order_id=oid,
                content_outcome="DUPLICATE_IGNORED",
                content_reason="STALE_UPDATE",
                status_outcome="STATUS_APPLIED",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "stale_content_plus_status_recorded_only",
            dict(
                outcome="STATUS_RECORDED_ONLY",
                order_id=oid,
                content_outcome="DUPLICATE_IGNORED",
                content_reason="STALE_UPDATE",
                status_outcome="STATUS_RECORDED_ONLY",
                status_reason="SAME_STATUS",
                ignored_reason="SAME_STATUS",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "dup_content_plus_status_none",
            dict(
                outcome="DUPLICATE_IGNORED",
                order_id=oid,
                content_outcome="DUPLICATE_IGNORED",
                content_reason="CONTENT_HASH_MATCH",
                status_outcome="NONE",
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "stale_content_plus_status_duplicate",
            dict(
                outcome="DUPLICATE_IGNORED",
                order_id=oid,
                ignored_reason="STALE_UPDATE",
                content_outcome="DUPLICATE_IGNORED",
                content_reason="STALE_UPDATE",
                status_outcome="DUPLICATE_IGNORED",
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        # ORDER_UPSERT — UD-P2-06 Option B Atomic Rollback (Cases 1..4)
        (
            "content_needs_review_plus_status_applied_rolls_back",
            dict(
                outcome="NEEDS_REVIEW",
                order_id=oid,
                review_required=True,
                review_reason="MISSING_FRESHNESS_TOKEN",
                content_outcome="NEEDS_REVIEW",
                content_reason="MISSING_FRESHNESS_TOKEN",
                status_outcome="STATUS_APPLIED",
                mapping_version_used=1,
                requires_order_core_rollback=True,
            ),
            "NEEDS_REVIEW",
            True,
        ),
        (
            "content_updated_plus_status_needs_review_rolls_back",
            dict(
                outcome="NEEDS_REVIEW",
                order_id=oid,
                review_required=True,
                review_reason="OUT_OF_ORDER_EVENT",
                content_outcome="UPDATED",
                revision_no=None,
                status_outcome="NEEDS_REVIEW",
                status_reason="OUT_OF_ORDER_EVENT",
                mapping_version_used=1,
                requires_order_core_rollback=True,
            ),
            "NEEDS_REVIEW",
            True,
        ),
        (
            "both_paths_needs_review_content_priority",
            dict(
                outcome="NEEDS_REVIEW",
                order_id=oid,
                review_required=True,
                review_reason="FRESHNESS_TIE_CONFLICT",
                content_outcome="NEEDS_REVIEW",
                content_reason="FRESHNESS_TIE_CONFLICT",
                status_outcome="NEEDS_REVIEW",
                status_reason="OUT_OF_ORDER_EVENT",
                requires_order_core_rollback=True,
            ),
            "NEEDS_REVIEW",
            True,
        ),
        (
            "rejected_conflict_dominates_status_applied",
            dict(
                outcome="REJECTED_CONFLICT",
                order_id=oid,
                ignored_reason="IMMUTABLE_FIELD_CONFLICT",
                content_outcome="REJECTED_CONFLICT",
                content_reason="IMMUTABLE_FIELD_CONFLICT",
                status_outcome="STATUS_APPLIED",
                requires_order_core_rollback=True,
            ),
            "REJECTED",
            True,
        ),
        (
            "rejected_conflict_dominates_status_needs_review",
            dict(
                outcome="REJECTED_CONFLICT",
                order_id=oid,
                ignored_reason="FINAL_ORDER_MODIFIED",
                content_outcome="REJECTED_CONFLICT",
                content_reason="FINAL_ORDER_MODIFIED",
                status_outcome="NEEDS_REVIEW",
                status_reason="OUT_OF_ORDER_EVENT",
                requires_order_core_rollback=True,
            ),
            "REJECTED",
            True,
        ),
        # STATUS_CHANGE single-path (`content_outcome=None`)
        (
            "status_change_applied",
            dict(
                outcome="STATUS_APPLIED",
                order_id=oid,
                status_outcome="STATUS_APPLIED",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "status_change_recorded_only",
            dict(
                outcome="STATUS_RECORDED_ONLY",
                order_id=oid,
                ignored_reason="ALREADY_FINAL",
                status_outcome="STATUS_RECORDED_ONLY",
                status_reason="ALREADY_FINAL",
                mapping_version_used=1,
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "status_change_duplicate_idm2",
            dict(
                outcome="DUPLICATE_IGNORED",
                order_id=oid,
                status_outcome="DUPLICATE_IGNORED",
                requires_order_core_rollback=False,
            ),
            "SUCCEEDED",
            False,
        ),
        (
            "status_change_order_not_found",
            dict(
                outcome="ORDER_NOT_FOUND",
                status_outcome="ORDER_NOT_FOUND",
                requires_order_core_rollback=False,
            ),
            "WAITING_FOR_ORDER",
            False,
        ),
        (
            "status_change_needs_review",
            dict(
                outcome="NEEDS_REVIEW",
                order_id=oid,
                review_required=True,
                review_reason="OUT_OF_ORDER_EVENT",
                status_outcome="NEEDS_REVIEW",
                status_reason="OUT_OF_ORDER_EVENT",
                requires_order_core_rollback=True,
            ),
            "NEEDS_REVIEW",
            True,
        ),
        # Pre-path single-field outcomes (`content_outcome=None, status_outcome=None`)
        (
            "pre_l1_unmapped_status_needs_review",
            dict(
                outcome="NEEDS_REVIEW",
                review_required=True,
                review_reason="UNMAPPED_STATUS",
                requires_order_core_rollback=True,
            ),
            "NEEDS_REVIEW",
            True,
        ),
    ]

    for label, kwargs, expected_state, expected_rb in valid_cases:
        res = ApplyResult(**kwargs)
        assert res.to_job_state() == expected_state, f"[{label}] wrong job state"
        assert res.requires_order_core_rollback is expected_rb, f"[{label}] wrong rollback flag"
        assert res.outcome in JOB_LAST_OUTCOME_VALUES, f"[{label}] incompatible with Migration 002"
        # Deep immutability preserved (`frozen=True` + tuple warnings)
        assert isinstance(res.warnings, tuple)

    # 2. Exhaustive contradictory / invalid matrix: (label, kwargs, error_pattern)
    invalid_cases: list[tuple[str, dict, str]] = [
        (
            "content_needs_review_masked_as_status_applied",
            dict(
                outcome="STATUS_APPLIED",
                order_id=oid,
                content_outcome="NEEDS_REVIEW",
                content_reason="MISSING_FRESHNESS_TOKEN",
                status_outcome="STATUS_APPLIED",
                requires_order_core_rollback=False,
            ),
            "UD-P2-06 Option B violation",
        ),
        (
            "status_needs_review_masked_as_updated",
            dict(
                outcome="UPDATED",
                order_id=oid,
                content_outcome="UPDATED",
                revision_no=1,
                status_outcome="NEEDS_REVIEW",
                status_reason="OUT_OF_ORDER_EVENT",
                requires_order_core_rollback=False,
            ),
            "UD-P2-06 Option B violation",
        ),
        (
            "rejected_conflict_downgraded_to_needs_review",
            dict(
                outcome="NEEDS_REVIEW",
                order_id=oid,
                review_required=True,
                review_reason="OUT_OF_ORDER_EVENT",
                content_outcome="REJECTED_CONFLICT",
                content_reason="IMMUTABLE_FIELD_CONFLICT",
                status_outcome="NEEDS_REVIEW",
                status_reason="OUT_OF_ORDER_EVENT",
                requires_order_core_rollback=True,
            ),
            "UD-P2-06 Option B violation",
        ),
        (
            "rejected_conflict_masked_as_status_applied",
            dict(
                outcome="STATUS_APPLIED",
                order_id=oid,
                content_outcome="REJECTED_CONFLICT",
                content_reason="FINAL_ORDER_MODIFIED",
                status_outcome="STATUS_APPLIED",
                requires_order_core_rollback=False,
            ),
            "UD-P2-06 Option B violation",
        ),
        (
            "dup_content_drops_valid_status_applied",
            dict(
                outcome="DUPLICATE_IGNORED",
                order_id=oid,
                content_outcome="DUPLICATE_IGNORED",
                content_reason="CONTENT_HASH_MATCH",
                status_outcome="STATUS_APPLIED",
                requires_order_core_rollback=False,
            ),
            "Dual-path violation",
        ),
        (
            "stale_content_drops_status_recorded_only",
            dict(
                outcome="DUPLICATE_IGNORED",
                order_id=oid,
                content_outcome="DUPLICATE_IGNORED",
                content_reason="STALE_UPDATE",
                status_outcome="STATUS_RECORDED_ONLY",
                status_reason="BACKWARD_TRANSITION",
                requires_order_core_rollback=False,
            ),
            "Dual-path violation",
        ),
        (
            "dup_content_plus_none_fabricates_status_applied",
            dict(
                outcome="STATUS_APPLIED",
                order_id=oid,
                content_outcome="DUPLICATE_IGNORED",
                status_outcome="NONE",
                requires_order_core_rollback=False,
            ),
            "Dual-path violation",
        ),
        (
            "updated_overridden_by_status_applied_i10",
            dict(
                outcome="STATUS_APPLIED",
                order_id=oid,
                content_outcome="UPDATED",
                revision_no=1,
                status_outcome="STATUS_APPLIED",
                requires_order_core_rollback=False,
            ),
            "Invariant I10 violation",
        ),
        (
            "outcome_updated_missing_revision_no_i10",
            dict(
                outcome="UPDATED",
                order_id=oid,
                revision_no=None,
                requires_order_core_rollback=False,
            ),
            "Invariant I10 violation",
        ),
        (
            "outcome_updated_with_duplicate_content",
            dict(
                outcome="UPDATED",
                order_id=oid,
                content_outcome="DUPLICATE_IGNORED",
                revision_no=1,
                requires_order_core_rollback=False,
            ),
            "Invariant I10 violation",
        ),
        (
            "created_content_with_updated_outcome",
            dict(
                outcome="UPDATED",
                order_id=oid,
                content_outcome="CREATED",
                revision_no=1,
                requires_order_core_rollback=False,
            ),
            "Committed content_outcome='CREATED'",
        ),
        (
            "order_not_found_with_content_outcome",
            dict(
                outcome="ORDER_NOT_FOUND",
                content_outcome="DUPLICATE_IGNORED",
                status_outcome="ORDER_NOT_FOUND",
                requires_order_core_rollback=False,
            ),
            "ORDER_NOT_FOUND",
        ),
        (
            "single_path_status_change_mismatch",
            dict(
                outcome="DUPLICATE_IGNORED",
                order_id=oid,
                content_outcome=None,
                status_outcome="STATUS_APPLIED",
                requires_order_core_rollback=False,
            ),
            "Single-path STATUS_CHANGE violation",
        ),
        (
            "status_recorded_only_cannot_trigger_rollback",
            dict(
                outcome="STATUS_RECORDED_ONLY",
                order_id=oid,
                status_outcome="STATUS_RECORDED_ONLY",
                requires_order_core_rollback=True,
            ),
            "requires_order_core_rollback must be False",
        ),
        (
            "needs_review_must_trigger_rollback",
            dict(
                outcome="NEEDS_REVIEW",
                order_id=oid,
                review_required=True,
                review_reason="MISSING_FRESHNESS_TOKEN",
                content_outcome="NEEDS_REVIEW",
                requires_order_core_rollback=False,
            ),
            "requires_order_core_rollback must be True",
        ),
    ]

    for label, kwargs, expected_err in invalid_cases:
        with pytest.raises(ValidationError, match=expected_err):
            ApplyResult(**kwargs)


# =============================================================================
# 2. Prepared Live DB Tests (Isolated 127.0.0.1:15432 / ordura_test ONLY)
#    Executed ONLY in a separately authorized Live verification stage.
# =============================================================================


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_worker_connection_role_guards_on_isolated_pg_15432():
    """
    LIVE verification on isolated PostgreSQL (`127.0.0.1:15432 / ordura_test`):
    - Each of the 3 worker session factories + heartbeat engine connects directly as its
      expected least-privilege role (`session_user == current_user == expected_role`,
      `rolsuper = false`, `rolbypassrls = false`) under BOTH `NullPool` AND `QueuePool`
      (verifying pooled `checkout` reuse and zero transaction/GUC state leakage across checkouts).
    - Direct `create_role_async_engine(worker_url)` also enforces live `connect`/`checkout` guards
      (`AUD-S1-05`).
    - Cross-role and superuser (`postgres`) connections are rejected by pool `connect` guards
      and `assert_direct_worker_role`.
    """
    expected_port = get_expected_isolated_port()
    role_checks = (
        (
            WORKER_QUEUE_ROLE_NAME,
            "WORKER_QUEUE_DATABASE_URL",
            get_queue_session_factory,
            assert_direct_worker_queue_role,
        ),
        (
            WORKER_PARSE_ROLE_NAME,
            "WORKER_PARSE_DATABASE_URL",
            get_parse_raw_session_factory,
            assert_direct_worker_parse_role,
        ),
        (
            WORKER_APPLY_ROLE_NAME,
            "WORKER_APPLY_DATABASE_URL",
            get_t2_session_factory,
            assert_direct_worker_apply_role,
        ),
    )

    reset_worker_engine_caches()
    try:
        # 1. NullPool verification across all 3 worker session factories
        for role_name, env_var, factory_getter, rls_checker in role_checks:
            sf = factory_getter()
            async with sf() as session:
                async with session.begin():
                    live_id = await assert_safe_live_db(
                        session,
                        scope="functional",
                        expected_port=expected_port,
                        allowed_users={role_name},
                        allowed_current_users={role_name},
                    )
                    assert live_id.session_user == role_name
                    assert live_id.current_user == role_name
                    assert await verify_worker_connection_role(
                        session, expected_role=role_name
                    ) == (role_name, role_name)
                    assert await rls_checker(session) == role_name

                    # Wrong expected worker role MUST fail closed
                    other_role = (
                        WORKER_APPLY_ROLE_NAME
                        if role_name != WORKER_APPLY_ROLE_NAME
                        else WORKER_QUEUE_ROLE_NAME
                    )
                    with pytest.raises(WorkerDatabaseGuardError):
                        await verify_worker_connection_role(session, expected_role=other_role)
                    with pytest.raises(RuntimeError):
                        await assert_direct_worker_role(session, other_role)
                    await session.rollback()

            # 2. QueuePool (`testing=False`) reuse & checkout verification (AUD-S1-05):
            #    Acquires conn1 (triggers `connect`), sets transaction-local tenant GUC & rolls back,
            #    then acquires conn2 from the same pool (triggers `checkout` on reused connection)
            #    proving clean idle state, zero GUC leakage, and live role verification on reuse.
            worker_url = os.environ[env_var].strip()
            pooled_eng = create_role_async_engine(worker_url, pool_size=1, max_overflow=0, testing=False)
            try:
                sentinel_tid = str(uuid.uuid4())
                async with pooled_eng.connect() as conn1:
                    assert conn1.in_transaction() is False
                    res1 = await conn1.execute(text("SELECT session_user::text, current_user::text"))
                    assert res1.one() == (role_name, role_name)
                    await conn1.execute(
                        text("SELECT pg_catalog.set_config('ordura.current_tenant_id', :tid, true)"),
                        {"tid": sentinel_tid},
                    )
                    await conn1.rollback()

                # Second checkout reuses the pooled DBAPI connection -> invokes `_on_checkout`!
                async with pooled_eng.connect() as conn2:
                    assert conn2.in_transaction() is False
                    res2 = await conn2.execute(
                        text(
                            "SELECT session_user::text, current_user::text, "
                            "COALESCE(pg_catalog.current_setting('ordura.current_tenant_id', true), '')"
                        )
                    )
                    su2, cu2, leaked_tid = res2.one()
                    assert (su2, cu2) == (role_name, role_name)
                    assert leaked_tid == "", f"Transaction-local GUC leaked across QueuePool checkout: {leaked_tid!r}"
                    await conn2.rollback()
            finally:
                await pooled_eng.dispose()

        # 3. Heartbeat AUTOCOMMIT engine verifies direct ordura_worker_queue identity (NullPool & QueuePool)
        hb_engine = get_heartbeat_autocommit_engine()
        async with hb_engine.connect() as conn:
            assert await verify_worker_connection_role(
                conn, expected_role=WORKER_QUEUE_ROLE_NAME
            ) == (WORKER_QUEUE_ROLE_NAME, WORKER_QUEUE_ROLE_NAME)

        hb_pooled = create_heartbeat_autocommit_engine(
            os.environ["WORKER_QUEUE_DATABASE_URL"].strip(),
            testing=False,
        )
        try:
            async with hb_pooled.connect() as hb1:
                assert await verify_worker_connection_role(
                    hb1, expected_role=WORKER_QUEUE_ROLE_NAME
                ) == (WORKER_QUEUE_ROLE_NAME, WORKER_QUEUE_ROLE_NAME)
            async with hb_pooled.connect() as hb2:
                assert await verify_worker_connection_role(
                    hb2, expected_role=WORKER_QUEUE_ROLE_NAME
                ) == (WORKER_QUEUE_ROLE_NAME, WORKER_QUEUE_ROLE_NAME)
        finally:
            await hb_pooled.dispose()

        # 4. Pool connect guard MUST reject a live postgres superuser connection
        admin_url = os.environ["ORDURA_BOOTSTRAP_ADMIN_URL"].replace(
            "postgresql://", "postgresql+asyncpg://", 1
        )
        guarded_pg = _attach_worker_role_pool_guards(
            create_async_engine(admin_url, poolclass=NullPool),
            expected_role=WORKER_APPLY_ROLE_NAME,
        )
        try:
            with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD"):
                async with guarded_pg.connect() as conn:
                    await conn.execute(text("SELECT 1"))
        finally:
            await guarded_pg.dispose()
    finally:
        reset_worker_engine_caches()
