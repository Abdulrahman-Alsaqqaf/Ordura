"""
ORDURA Phase 2 — Slice 4 Test Suite: Durable Worker Lifecycle, `PARSE_RAW` & Maintenance.

Part A — Offline Unit & Architectural Structural Tests (`@pytest.mark.structural`,
registered individually in `tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH`):
  1. `derive_raw_event_state` complete truth table (`T26` + `S4-D1`, incl. `PARSE_RAW=CANCELLED -> REJECTED/MANUALLY_CLOSED` & fail-closed 0-apply `SUCCEEDED`).
  2. `S4-D4` production backoff schedule guard & `run_worker_forever` protection.
  3. `LK-8` startup validation (`T15`) & `F-14` worker runtime factory guards.
  4. `TC` claim (`S4-D2` `PARSE_RAW`-only filter & explicit column projection).
  5. Independent `AUTOCOMMIT` `Heartbeat` (`LK-3`, `LK-4`) & clean loop shutdown.
  6. `TF` transient failure backoff `1..4`, 5th failure `RETRIES_EXHAUSTED`, and lost lease.
  7. `PARSE_RAW` `IN-2` payload integrity fail-closed (`S4-D3` — 0 adapter, 0 apply, 0 TF).
  8. `PARSE_RAW` `TP` (Partner A batch + Partner B local timestamp preserved), `TPr`, rollback & CAS.
  9. `PARSE_RAW` `ADAPTER_DRIFT` (`T32` — 0 apply inserts/mutations, version preserved).
 10. Maintenance (`Reaper`, `Releaser`, `Sweeper`, `I5` repair, ascending `L4`, invariant checks).
 11. Fail-closed `job_attempt_history` close across ALL 6 `RUNNING` exit paths (`TP`, `TPr`, `IN-2`, `ADAPTER_DRIFT`, `TF`, `Reaper`).
 12. `JobDispatcher` & `WorkerRuntime` (`T2_DEADLINE`, `LeaseLostRollbackSignal`, `S4-D2`).
 13. Static `AST` security & isolation checks across all 6 `backend/app/workers/*.py` modules.

Part B — Live PostgreSQL 18.4 Verification Tests (Stage 4-B ONLY; NEVER executed in Stage 4-A;
registered with exact role DSN tuples in `tests/conftest.py::PER_TEST_REQUIRED_DSNS`).
"""

from __future__ import annotations

import ast
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
from typing import Any, Callable, Optional, Sequence
import uuid

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.app.adapters.base import AdapterParseContext, BasePartnerAdapter
from backend.app.adapters.registry import DEFAULT_ADAPTER_REGISTRY, AdapterRegistry
from backend.app.core.config import Settings
from backend.app.core.database import (
    create_heartbeat_autocommit_engine,
    create_worker_session_factory,
)
from backend.app.core.exceptions import (
    ConfigurationError,
    LeaseLostRollbackSignal,
    ParseError,
    TransientProcessingError,
    WorkerDatabaseGuardError,
)
from backend.app.core.rls import (
    WORKER_APPLY_ROLE_NAME,
    WORKER_PARSE_ROLE_NAME,
    WORKER_QUEUE_ROLE_NAME,
)
from backend.app.schemas.ingestion import CanonicalEvent
from backend.app.workers.dispatcher import DispatchResult, JobDispatcher
from backend.app.workers.lifecycle import (
    DEFAULT_TRANSIENT_BACKOFF_SECONDS,
    ClaimedJob,
    DerivedRawEventState,
    HeartbeatLoop,
    JobStateSnapshot,
    claim_next_job,
    derive_raw_event_state,
    record_transient_failure,
    resolve_backoff_seconds,
    send_heartbeat_once,
    validate_allowed_job_types,
    validate_backoff_schedule,
)
from backend.app.workers.maintenance import (
    REAPER_ADVISORY_LOCK_KEY,
    check_slice4_invariants,
    run_reaper_batch,
    run_releaser_batch,
    run_sweeper_batch,
)
from backend.app.workers.parse_raw_processor import (
    ADAPTER_DRIFT_ERROR_CODE,
    PAYLOAD_INTEGRITY_ERROR_CODE,
    ExistingApplyJobSnapshot,
    detect_adapter_drift,
    execute_parse_raw,
    verify_raw_payload_integrity,
)
from backend.app.workers.runtime import (
    WorkerRuntime,
    build_worker_runtime,
    run_worker_forever,
    run_worker_once,
)
from tests.conftest import (
    require_test_app_database_url,
    require_test_bootstrap_admin_database_url,
    require_test_worker_database_url,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKERS_DIR = REPO_ROOT / "backend" / "app" / "workers"


# =============================================================================
# Offline Fake DB Harness (Zero PostgreSQL Connections)
# =============================================================================


class _FakeMappingsResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def first(self) -> Optional[dict[str, Any]]:
        return self._rows[0] if self._rows else None

    def one(self) -> dict[str, Any]:
        if len(self._rows) != 1:
            raise AssertionError(f"Expected 1 mapping row, got {len(self._rows)}.")
        return self._rows[0]

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)


class _FakeExecuteResult:
    def __init__(
        self,
        *,
        rows: Optional[list[dict[str, Any]]] = None,
        scalar_value: Any = None,
        has_scalar: bool = False,
    ) -> None:
        self._rows = rows or []
        self._scalar_value = scalar_value
        self._has_scalar = has_scalar

    def mappings(self) -> _FakeMappingsResult:
        return _FakeMappingsResult(self._rows)

    def scalar_one(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        if len(self._rows) == 1:
            return next(iter(self._rows[0].values()))
        raise AssertionError(f"Expected 1 scalar row, got {len(self._rows)} rows.")

    def scalar_one_or_none(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        if not self._rows:
            return None
        return next(iter(self._rows[0].values()))


class _ScriptedFakeSession:
    """In-memory scripted AsyncSession stand-in for offline SQL/transaction testing."""

    def __init__(
        self,
        *,
        role_name: str,
        handler: Callable[[str, dict[str, Any]], _FakeExecuteResult],
    ) -> None:
        self.role_name = role_name
        self._handler = handler
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.rolled_back: bool = False
        self.committed: bool = False
        self.in_tx: bool = False

    def begin(self):
        session = self

        class _TxCtx:
            async def __aenter__(self_inner):
                session.in_tx = True
                return self_inner

            async def __aexit__(self_inner, exc_type, exc, tb):
                session.in_tx = False
                if exc_type is not None:
                    session.rolled_back = True
                else:
                    session.committed = True

        return _TxCtx()

    async def execute(self, statement: Any, params: Optional[dict[str, Any]] = None) -> _FakeExecuteResult:
        sql = str(statement)
        bound = dict(params or {})
        self.executed.append((sql, bound))

        # Satisfy assert_non_superuser_role inside worker_rls_transaction
        if "FROM pg_catalog.pg_roles" in sql and "session_user" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "session_role": self.role_name,
                        "current_role": self.role_name,
                        "session_rolsuper": False,
                        "session_rolbypassrls": False,
                        "current_rolsuper": False,
                        "current_rolbypassrls": False,
                    }
                ]
            )
        if "set_config(" in sql or sql.strip().upper().startswith("SET TRANSACTION"):
            return _FakeExecuteResult(scalar_value="ok", has_scalar=True)

        return self._handler(sql, bound)


def _make_fake_session_factory(
    *,
    role_name: str,
    handler: Callable[[str, dict[str, Any]], _FakeExecuteResult],
    sessions_out: Optional[list[_ScriptedFakeSession]] = None,
) -> Callable[[], Any]:
    @asynccontextmanager
    async def _factory():
        sess = _ScriptedFakeSession(role_name=role_name, handler=handler)
        if sessions_out is not None:
            sessions_out.append(sess)
        yield sess

    return _factory


class _FakeHeartbeatEngine:
    """In-memory stand-in for `heartbeat_autocommit_engine`."""

    def __init__(self, responses: Sequence[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    @asynccontextmanager
    async def connect(self):
        engine = self

        class _Conn:
            async def execute(self_inner, stmt: Any, params: Optional[dict[str, Any]] = None):
                engine.calls.append((str(stmt), dict(params or {})))
                if not engine._responses:
                    return _FakeExecuteResult(scalar_value=None, has_scalar=True)
                nxt = engine._responses.pop(0)
                if isinstance(nxt, BaseException):
                    raise nxt
                return _FakeExecuteResult(scalar_value=nxt, has_scalar=True)

        yield _Conn()


def _make_claimed_job(
    *,
    job_type: str = "PARSE_RAW",
    failed_attempts: int = 0,
    attempt_no: int = 1,
    adapter_version: Optional[str] = None,
) -> ClaimedJob:
    return ClaimedJob(
        job_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        source_id=uuid.uuid4(),
        integration_id=uuid.uuid4(),
        raw_event_id=uuid.uuid4(),
        job_type=job_type,  # type: ignore[arg-type]
        event_ordinal=None if job_type == "PARSE_RAW" else 0,
        attempt_no=attempt_no,
        failed_attempts=failed_attempts,
        replay_generation=0,
        release_count=0,
        attempt_token=uuid.uuid4(),
        locked_by="worker-offline-test",
        lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
        attempt_id=uuid.uuid4(),
        ordering_key=None if job_type == "PARSE_RAW" else "k",
        external_order_id=None if job_type == "PARSE_RAW" else "ORD-1",
        adapter_version=adapter_version,
    )


def _sample_partner_a_batch_bytes() -> bytes:
    payload = {
        "batch_id": "batch-s4-001",
        "events": [
            {
                "envelope": {
                    "event_id": "pa-ev-1",
                    "event_type": "ORDER_CREATED",
                    "occurred_at": "2026-12-10T10:00:05Z",
                    "channel": "delivery_app",
                    "locale": "ar-SA",
                },
                "merchant": {
                    "store_id": "STORE-A-01",
                    "brand_tag": "ALPHA_BRAND",
                },
                "order": {
                    "order_ref": "PA-ORD-1001",
                    "revision_seq": 1,
                    "placed_at": "2026-12-10T10:00:00Z",
                    "status": "ORDER_CREATED",
                    "currency": "SAR",
                    "totals": {"total": "45.000", "subtotal": "45.000"},
                    "lines": [
                        {
                            "line_no": 1,
                            "external_item_id": "SKU-CHICK-01",
                            "item_name": "Grilled Chicken",
                            "item_description": "Spicy half chicken",
                            "unit_price": "45.000",
                            "quantity": 1,
                            "line_total": "45.000",
                        }
                    ],
                    "platform_tags": ["FAST", "VIP"],
                },
            },
            {
                "envelope": {
                    "event_id": "pa-ev-2",
                    "event_type": "ORDER_STATUS_CHANGED",
                    "occurred_at": "2026-12-10T10:05:00Z",
                },
                "merchant": {
                    "store_id": "STORE-A-01",
                },
                "order": {
                    "order_ref": "PA-ORD-1001",
                    "status": "PREPARING",
                },
            },
        ],
    }
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _sample_partner_b_local_ts_bytes() -> bytes:
    payload = {
        "notice_kind": "TICKET_CREATE",
        "notice_id": "ntc-s4-2002",
        "vendor_outlet_code": "BR-B-09",
        "ticket_no": "PB-ORD-2002",
        "state_code": "10_NEW",
        "created_local_time": "2026-12-10T13:15:00",  # Local timestamp WITHOUT explicit offset!
        "last_modified_local_time": "2026-12-10T13:15:30",
        "currency_code": "SAR",
        "grand_total": "30.000",
        "items_subtotal": "30.000",
        "basket": [
            {
                "pos": 1,
                "sku": "SKU-9",
                "title": "Falafel Wrap",
                "desc": "Extra tahini sauce",
                "unit_cost": "15.000",
                "qty": 2,
                "line_total": "30.000",
            }
        ],
    }
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


# =============================================================================
# PART A — OFFLINE UNIT & ARCHITECTURAL TESTS (`@pytest.mark.structural`)
# =============================================================================


@pytest.mark.structural
def test_slice4_derive_raw_event_state_t26_and_s4_d1_complete_matrix():
    """T26 + S4-D1: Full priority matrix (`NEEDS_REVIEW -> RECEIVED -> REJECTED -> PARSED -> SETTLED`)."""
    # Priority 1: NEEDS_REVIEW dominates EVERY other combination
    d_nr_parse = derive_raw_event_state(
        [JobStateSnapshot("PARSE_RAW", "NEEDS_REVIEW", "PAYLOAD_INTEGRITY_ERROR")]
    )
    assert d_nr_parse == DerivedRawEventState("NEEDS_REVIEW", None, 0, 0, 0)

    d_nr_apply = derive_raw_event_state(
        [
            JobStateSnapshot("PARSE_RAW", "SUCCEEDED"),
            JobStateSnapshot("APPLY_EVENT", "SUCCEEDED", event_ordinal=0),
            JobStateSnapshot("APPLY_EVENT", "NEEDS_REVIEW", "UNMAPPED_STATUS", event_ordinal=1),
        ]
    )
    assert d_nr_apply == DerivedRawEventState("NEEDS_REVIEW", None, 1, 0, 0)

    # Priority 2: RECEIVED while PARSE_RAW is QUEUED / RUNNING / missing
    assert derive_raw_event_state([JobStateSnapshot("PARSE_RAW", "QUEUED")]) == DerivedRawEventState(
        "RECEIVED", None, 0, 0, 0
    )
    assert derive_raw_event_state([JobStateSnapshot("PARSE_RAW", "RUNNING")]) == DerivedRawEventState(
        "RECEIVED", None, 0, 0, 0
    )

    # Priority 3: REJECTED when PARSE_RAW is REJECTED (T1r / TPr)
    d_t1r = derive_raw_event_state([JobStateSnapshot("PARSE_RAW", "REJECTED", "MALFORMED_JSON")])
    assert d_t1r == DerivedRawEventState("REJECTED", "MALFORMED_JSON", 0, 1, 0)

    d_tpr = derive_raw_event_state([JobStateSnapshot("PARSE_RAW", "REJECTED", "MISSING_FIELD")])
    assert d_tpr == DerivedRawEventState("REJECTED", "MISSING_FIELD", 0, 1, 0)

    # Priority 4: PARSED while any APPLY_EVENT is non-terminal
    for non_term in ("QUEUED", "RUNNING", "WAITING_FOR_ORDER"):
        d_parsed = derive_raw_event_state(
            [
                JobStateSnapshot("PARSE_RAW", "SUCCEEDED"),
                JobStateSnapshot("APPLY_EVENT", "SUCCEEDED", event_ordinal=0),
                JobStateSnapshot("APPLY_EVENT", non_term, event_ordinal=1),  # type: ignore[arg-type]
            ]
        )
        assert d_parsed == DerivedRawEventState("PARSED", None, 1, 0, 0)

    # Fail-Closed TP Invariant: PARSE_RAW = SUCCEEDED with zero APPLY_EVENT jobs MUST fail closed
    with pytest.raises(ValueError, match="zero APPLY_EVENT jobs"):
        derive_raw_event_state([JobStateSnapshot("PARSE_RAW", "SUCCEEDED")])

    # Priority 3 (Pipeline §4.3 / S4-D1): PARSE_RAW = CANCELLED -> REJECTED / MANUALLY_CLOSED
    # with cancelled_jobs_count = 1 when no APPLY_EVENT jobs exist (regardless of job.reason_code)
    d_cancelled_parse = derive_raw_event_state(
        [JobStateSnapshot("PARSE_RAW", "CANCELLED", "MANUALLY_CANCELLED")]
    )
    assert d_cancelled_parse == DerivedRawEventState("REJECTED", "MANUALLY_CLOSED", 0, 0, 1)

    d_cancelled_parse_none = derive_raw_event_state(
        [JobStateSnapshot("PARSE_RAW", "CANCELLED", None)]
    )
    assert d_cancelled_parse_none == DerivedRawEventState("REJECTED", "MANUALLY_CLOSED", 0, 0, 1)

    # Priority 1 still dominates even if PARSE_RAW = CANCELLED alongside a NEEDS_REVIEW APPLY_EVENT
    d_cancelled_plus_nr = derive_raw_event_state(
        [
            JobStateSnapshot("PARSE_RAW", "CANCELLED", "MANUALLY_CANCELLED"),
            JobStateSnapshot("APPLY_EVENT", "NEEDS_REVIEW", "UNMAPPED_STATUS", event_ordinal=0),
        ]
    )
    assert d_cancelled_plus_nr == DerivedRawEventState("NEEDS_REVIEW", None, 0, 0, 0)

    # Priority 5 (S4-D1): ALL APPLY_EVENT jobs REJECTED -> SETTLED (NOT REJECTED!) with final_reason=None
    d_all_apply_rejected = derive_raw_event_state(
        [
            JobStateSnapshot("PARSE_RAW", "SUCCEEDED"),
            JobStateSnapshot("APPLY_EVENT", "REJECTED", "INVALID_CONTRACT", event_ordinal=0),
            JobStateSnapshot("APPLY_EVENT", "REJECTED", "FINAL_ORDER_MODIFIED", event_ordinal=1),
        ]
    )
    assert d_all_apply_rejected == DerivedRawEventState("SETTLED", None, 0, 2, 0)

    # Priority 5: ALL APPLY_EVENT jobs CANCELLED -> SETTLED with cancelled_jobs_count = 2
    d_all_apply_cancelled = derive_raw_event_state(
        [
            JobStateSnapshot("PARSE_RAW", "SUCCEEDED"),
            JobStateSnapshot("APPLY_EVENT", "CANCELLED", "MANUALLY_CANCELLED", event_ordinal=0),
            JobStateSnapshot("APPLY_EVENT", "CANCELLED", "MANUALLY_CANCELLED", event_ordinal=1),
        ]
    )
    assert d_all_apply_cancelled == DerivedRawEventState("SETTLED", None, 0, 0, 2)

    # Priority 5: Mixed terminal APPLY_EVENT jobs -> SETTLED with exact counters
    d_mixed = derive_raw_event_state(
        [
            JobStateSnapshot("PARSE_RAW", "SUCCEEDED"),
            JobStateSnapshot("APPLY_EVENT", "SUCCEEDED", event_ordinal=0),
            JobStateSnapshot("APPLY_EVENT", "REJECTED", "IMMUTABLE_FIELD_CONFLICT", event_ordinal=1),
            JobStateSnapshot("APPLY_EVENT", "CANCELLED", event_ordinal=2),
        ]
    )
    assert d_mixed == DerivedRawEventState("SETTLED", None, 1, 1, 1)

    # Fail-closed invariant rejections
    with pytest.raises(ValueError, match="empty job list"):
        derive_raw_event_state([])
    with pytest.raises(ValueError, match="at most 1 PARSE_RAW"):
        derive_raw_event_state(
            [JobStateSnapshot("PARSE_RAW", "QUEUED"), JobStateSnapshot("PARSE_RAW", "SUCCEEDED")]
        )
    with pytest.raises(ValueError, match="invalid PARSE_RAW state"):
        derive_raw_event_state(
            [
                JobStateSnapshot("PARSE_RAW", "WAITING_FOR_ORDER"),
                JobStateSnapshot("APPLY_EVENT", "SUCCEEDED", event_ordinal=0),
            ]
        )
    with pytest.raises(ValueError, match="Unsupported job_type"):
        derive_raw_event_state([JobStateSnapshot("BAD_TYPE", "QUEUED")])  # type: ignore[arg-type]


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_backoff_guard_s4_d4_and_forever_loop_protection():
    """S4-D4: Production backoff is immutable (60, 300, 1800, 7200); custom schedule is testing-only."""
    assert DEFAULT_TRANSIENT_BACKOFF_SECONDS == (60, 300, 1800, 7200)
    assert [resolve_backoff_seconds(i) for i in (1, 2, 3, 4)] == [60, 300, 1800, 7200]

    for bad_attempt in (0, 5, -1, True):
        with pytest.raises(ValueError):
            resolve_backoff_seconds(bad_attempt)  # type: ignore[arg-type]

    for bad_sched in ((1, 2, 3), (1, 2, -1, 4), (True, 1, 2, 3), "1234"):
        with pytest.raises(ConfigurationError) as exc_info:
            validate_backoff_schedule(bad_sched)  # type: ignore[arg-type]
        assert exc_info.value.reason_code == "INVALID_BACKOFF_SCHEDULE"

    # Production & development reject custom backoff fail-closed (even if explicitly passed)
    prod_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        SECRET_KEY="SyntheticProdAppKey!9f8e7d6c5b4a3210fedcba987654",
        JWT_SECRET_KEY="SyntheticProdJwtKey!1a2b3c4d5e6f7890abcdef123456",
        PARTNER_KEY_PEPPER_V1="SyntheticProdPepKey!0192837465abcfed0987654321ab",
        CORS_ORIGINS=["https://app.ordura.example"],
    )
    dev_cfg = Settings(ENVIRONMENT="development")
    test_cfg = Settings(ENVIRONMENT="testing")

    assert validate_backoff_schedule(None, settings_obj=prod_cfg) == (60, 300, 1800, 7200)
    assert validate_backoff_schedule((60, 300, 1800, 7200), settings_obj=prod_cfg) == (60, 300, 1800, 7200)

    for non_test_cfg in (prod_cfg, dev_cfg):
        with pytest.raises(ConfigurationError) as exc_info:
            validate_backoff_schedule((0, 0, 0, 0), settings_obj=non_test_cfg)
        assert exc_info.value.reason_code == "BACKOFF_OVERRIDE_FORBIDDEN_OUTSIDE_TESTING"

    # Allowed in testing
    assert validate_backoff_schedule((0, 0, 0, 0), settings_obj=test_cfg) == (0, 0, 0, 0)
    assert resolve_backoff_seconds(3, backoff_schedule_seconds=(1, 2, 3, 4), settings_obj=test_cfg) == 3

    # Production forever-loop & builder signatures MUST NOT expose any backoff override knob
    for fn in (WorkerRuntime.run_worker_forever, run_worker_forever, build_worker_runtime):
        assert "backoff_schedule_seconds" not in inspect.signature(fn).parameters

    # Invoking run_worker_forever on a testing runtime configured with custom backoff fails closed
    fake_sf = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(),
    )
    fake_hb = _FakeHeartbeatEngine([])
    rt = WorkerRuntime(
        worker_id="w-test-s4d4",
        queue_session_factory=fake_sf,  # type: ignore[arg-type]
        heartbeat_autocommit_engine=fake_hb,  # type: ignore[arg-type]
        parse_raw_session_factory=fake_sf,  # type: ignore[arg-type]
        settings_obj=test_cfg,
        backoff_schedule_seconds=(0, 0, 0, 0),
    )
    with pytest.raises(ConfigurationError) as exc_info:
        await rt.run_worker_forever()
    assert exc_info.value.reason_code == "BACKOFF_OVERRIDE_FORBIDDEN_IN_FOREVER_LOOP"


@pytest.mark.structural
def test_slice4_lk8_startup_validation_t15_and_f14_worker_runtime_guards(monkeypatch: pytest.MonkeyPatch):
    """T15 + F-14: Invalid LK-8 timing or missing worker DSNs abort startup before any engine exists."""
    fake_sf = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(),
    )
    fake_hb = _FakeHeartbeatEngine([])

    # Broken LK-8: T2_DEADLINE >= LEASE
    bad_deadline_cfg = Settings(
        ENVIRONMENT="testing",
        WORKER_LEASE_SECONDS=60,
        WORKER_T2_DEADLINE_SECONDS=60,
    )
    with pytest.raises(ConfigurationError) as exc_info:
        JobDispatcher(
            queue_session_factory=fake_sf,  # type: ignore[arg-type]
            heartbeat_autocommit_engine=fake_hb,  # type: ignore[arg-type]
            parse_raw_session_factory=fake_sf,  # type: ignore[arg-type]
            settings_obj=bad_deadline_cfg,
        )
    assert exc_info.value.reason_code == "LK8_T2_DEADLINE_VIOLATION"

    # Broken LK-8: 2 * HEARTBEAT >= LEASE
    bad_hb_cfg = Settings(
        ENVIRONMENT="testing",
        WORKER_LEASE_SECONDS=60,
        WORKER_HEARTBEAT_INTERVAL_SECONDS=30,
    )
    with pytest.raises(ConfigurationError) as exc_info:
        WorkerRuntime.from_settings(worker_id="w-bad-hb", settings_obj=bad_hb_cfg)
    assert exc_info.value.reason_code == "LK8_LEASE_HEARTBEAT_VIOLATION"

    # Valid LK-8, but missing worker DSNs -> F-14 fails closed (ZERO fallback to APP_DATABASE_URL)
    for var in (
        "WORKER_QUEUE_DATABASE_URL",
        "WORKER_PARSE_DATABASE_URL",
        "WORKER_APPLY_DATABASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("APP_DATABASE_URL", "postgresql+asyncpg://ordura_app:x@127.0.0.1:15432/ordura_test")

    missing_dsn_cfg = Settings(
        ENVIRONMENT="testing",
        WORKER_QUEUE_DATABASE_URL=None,
        WORKER_PARSE_DATABASE_URL=None,
        WORKER_APPLY_DATABASE_URL=None,
    )
    with pytest.raises(WorkerDatabaseGuardError, match="FAIL-CLOSED WORKER DB GUARD"):
        build_worker_runtime(worker_id="w-no-dsn", settings_obj=missing_dsn_cfg)


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_tc_claim_s4_d2_parse_raw_only_and_explicit_projection():
    """S4-D2 + LK-1: TC filters job_type IN ('PARSE_RAW') in SQL and omits canonical_event."""
    job_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    source_id = uuid.uuid4()
    integration_id = uuid.uuid4()
    raw_event_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    lease_exp = datetime.now(timezone.utc) + timedelta(seconds=60)
    sessions: list[_ScriptedFakeSession] = []

    def _handler(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "FOR UPDATE SKIP LOCKED" in sql:
            assert "canonical_event" not in sql
            assert "SELECT *" not in sql.upper()
            assert "job_type IN" in sql
            assert params.get("allowed_job_types") == ["PARSE_RAW"]
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_id,
                        "tenant_id": tenant_id,
                        "source_id": source_id,
                        "integration_id": integration_id,
                        "raw_event_id": raw_event_id,
                        "job_type": "PARSE_RAW",
                        "event_ordinal": None,
                        "attempt_no": 0,
                        "failed_attempts": 0,
                        "replay_generation": 0,
                        "release_count": 0,
                        "ordering_key": None,
                        "external_order_id": None,
                        "adapter_version": None,
                    }
                ]
            )
        if "UPDATE public.processing_jobs" in sql:
            assert params["job_id"] == job_id
            assert params["worker_id"] == "worker-s4-01"
            assert params["lease_seconds"] == 60
            return _FakeExecuteResult(rows=[{"attempt_no": 1, "lease_expires_at": lease_exp}])
        if "INSERT INTO public.job_attempt_history" in sql:
            assert params["job_id"] == job_id
            assert params["attempt_no"] == 1
            return _FakeExecuteResult(scalar_value=attempt_id, has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    sf = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME, handler=_handler, sessions_out=sessions
    )
    claimed = await claim_next_job(sf, worker_id="worker-s4-01")  # type: ignore[arg-type]
    assert claimed is not None
    assert claimed.job_id == job_id
    assert claimed.job_type == "PARSE_RAW"
    assert claimed.attempt_no == 1
    assert claimed.attempt_id == attempt_id
    assert sessions[0].committed is True

    # Empty queue -> None
    empty_sf = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(rows=[]),
    )
    assert await claim_next_job(empty_sf, worker_id="worker-s4-01") is None  # type: ignore[arg-type]

    # Invalid allowed_job_types rejected fail-closed
    with pytest.raises(ValueError):
        validate_allowed_job_types("PARSE_RAW")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        validate_allowed_job_types([])
    with pytest.raises(ValueError):
        validate_allowed_job_types(["INVALID"])  # type: ignore[list-item]


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_heartbeat_lk3_lk4_extension_lease_lost_and_clean_stop():
    """LK-3 / LK-4: Heartbeat extends active lease, detects 0-row expiry, and stops cleanly."""
    job_id = uuid.uuid4()
    token = uuid.uuid4()
    t1 = datetime.now(timezone.utc) + timedelta(seconds=60)
    t2 = datetime.now(timezone.utc) + timedelta(seconds=80)

    # Single beat success then 0 rows
    eng1 = _FakeHeartbeatEngine([t1, None])
    assert await send_heartbeat_once(eng1, job_id=job_id, attempt_token=token, lease_seconds=60) == t1  # type: ignore[arg-type]
    assert await send_heartbeat_once(eng1, job_id=job_id, attempt_token=token, lease_seconds=60) is None  # type: ignore[arg-type]
    assert "lease_expires_at > pg_catalog.clock_timestamp()" in eng1.calls[0][0]

    # Loop: 1st beat extends, 2nd beat returns None -> lease_lost_event set immediately
    eng2 = _FakeHeartbeatEngine([t2, None])
    hb = HeartbeatLoop(
        eng2,  # type: ignore[arg-type]
        job_id=job_id,
        attempt_token=token,
        lease_seconds=60,
        interval_seconds=0.01,
    )
    async with hb:
        await asyncio.wait_for(hb.lease_lost_event.wait(), timeout=1.0)
    assert hb.beats_succeeded == 1
    assert hb.last_confirmed_lease_expires_at == t2
    assert hb.lease_lost_event.is_set()

    # Loop: consecutive transport errors exceeding local lease budget set lease_lost_event
    fake_now = [100.0]

    def _clock() -> float:
        fake_now[0] += 5.0
        return fake_now[0]

    eng3 = _FakeHeartbeatEngine([RuntimeError("transient-net"), RuntimeError("transient-net")])
    hb_err = HeartbeatLoop(
        eng3,  # type: ignore[arg-type]
        job_id=job_id,
        attempt_token=token,
        lease_seconds=4,
        interval_seconds=0.01,
        monotonic_clock=_clock,
    )
    async with hb_err:
        await asyncio.wait_for(hb_err.lease_lost_event.wait(), timeout=1.0)
    assert hb_err.lease_lost_event.is_set()


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_tf_transient_failure_backoff_exhaustion_and_lease_lost():
    """LK-7 + S4-D4: TF applies 1m/5m/30m/2h backoff on failures 1..4, NEEDS_REVIEW on 5th, safe on lease lost."""
    # Failures 1..4
    for prev_failed, expected_delay in enumerate((60, 300, 1800, 7200)):
        job = _make_claimed_job(failed_attempts=prev_failed)
        seen_sqls: list[tuple[str, dict[str, Any]]] = []

        def _make_handler(pf: int, j: ClaimedJob, sink: list[tuple[str, dict[str, Any]]]):
            def _h(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
                sink.append((sql, params))
                if "FOR UPDATE" in sql and "public.processing_jobs" in sql:
                    return _FakeExecuteResult(
                        rows=[{"id": j.job_id, "raw_event_id": j.raw_event_id, "failed_attempts": pf}]
                    )
                if "UPDATE public.processing_jobs" in sql:
                    assert "terminal_at" not in sql
                    assert params["backoff_seconds"] == expected_delay
                    assert params["next_failed_attempts"] == pf + 1
                    assert params["reason_code"] == "DB_TRANSIENT_ERROR"
                    return _FakeExecuteResult(scalar_value=j.job_id, has_scalar=True)
                if "UPDATE public.job_attempt_history" in sql:
                    assert params["outcome"] == "TRANSIENT_ERROR"
                    return _FakeExecuteResult(scalar_value=j.attempt_id, has_scalar=True)
                if "FROM public.raw_events" in sql:
                    return _FakeExecuteResult(scalar_value=j.raw_event_id, has_scalar=True)
                if "SELECT job_type, state, reason_code, event_ordinal" in sql:
                    return _FakeExecuteResult(
                        rows=[{"job_type": "PARSE_RAW", "state": "QUEUED", "reason_code": "DB_TRANSIENT_ERROR", "event_ordinal": None}]
                    )
                if "UPDATE public.raw_events" in sql:
                    assert "adapter_version" not in sql
                    return _FakeExecuteResult(scalar_value=j.raw_event_id, has_scalar=True)
                raise AssertionError(f"Unexpected SQL: {sql}")

            return _h

        sf = _make_fake_session_factory(
            role_name=WORKER_QUEUE_ROLE_NAME,
            handler=_make_handler(prev_failed, job, seen_sqls),
        )
        res = await record_transient_failure(
            sf,  # type: ignore[arg-type]
            job=job,
            reason_code="DB_TRANSIENT_ERROR",
        )
        assert res.applied is True
        assert res.lease_lost is False
        assert res.new_state == "QUEUED"
        assert res.failed_attempts == prev_failed + 1
        assert res.backoff_seconds == expected_delay
        assert res.derived is not None and res.derived.derived_state == "RECEIVED"

    # 5th failure (failed_attempts = 4 -> 5) -> NEEDS_REVIEW / RETRIES_EXHAUSTED, attempt=TRANSIENT_ERROR
    job5 = _make_claimed_job(failed_attempts=4)
    closed_outcomes: list[str] = []

    def _h5(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "FOR UPDATE" in sql and "public.processing_jobs" in sql:
            return _FakeExecuteResult(
                rows=[{"id": job5.job_id, "raw_event_id": job5.raw_event_id, "failed_attempts": 4}]
            )
        if "UPDATE public.processing_jobs" in sql:
            assert "RETRIES_EXHAUSTED" in sql
            assert "failed_attempts = 5" in sql
            return _FakeExecuteResult(scalar_value=job5.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            closed_outcomes.append(params["outcome"])
            return _FakeExecuteResult(scalar_value=job5.attempt_id, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=job5.raw_event_id, has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            return _FakeExecuteResult(
                rows=[{"job_type": "PARSE_RAW", "state": "NEEDS_REVIEW", "reason_code": "RETRIES_EXHAUSTED", "event_ordinal": None}]
            )
        if "UPDATE public.raw_events" in sql:
            assert params["derived_state"] == "NEEDS_REVIEW"
            return _FakeExecuteResult(scalar_value=job5.raw_event_id, has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    sf5 = _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_h5)
    res5 = await record_transient_failure(sf5, job=job5, reason_code="LOCK_TIMEOUT")  # type: ignore[arg-type]
    assert res5.applied is True
    assert res5.new_state == "NEEDS_REVIEW"
    assert res5.reason_code == "RETRIES_EXHAUSTED"
    assert res5.failed_attempts == 5
    assert res5.backoff_seconds is None
    assert closed_outcomes == ["TRANSIENT_ERROR"]

    # Lost lease -> 0 updates, lease_lost=True
    job_lost = _make_claimed_job(failed_attempts=1)
    sf_lost = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(rows=[]),
    )
    res_lost = await record_transient_failure(sf_lost, job=job_lost)  # type: ignore[arg-type]
    assert res_lost.applied is False
    assert res_lost.lease_lost is True

    # S4-D4 fail-closed before opening session
    called = False

    def _never_open():
        nonlocal called
        called = True
        raise AssertionError("Should not open DB session on invalid backoff")

    with pytest.raises(ConfigurationError) as exc_info:
        await record_transient_failure(
            _never_open,  # type: ignore[arg-type]
            job=job_lost,
            backoff_schedule_seconds=(0, 0, 0, 0),
            settings_obj=Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEBUG=False,
                SECRET_KEY="SyntheticProdAppKey!9f8e7d6c5b4a3210fedcba987654",
                JWT_SECRET_KEY="SyntheticProdJwtKey!1a2b3c4d5e6f7890abcdef123456",
                PARTNER_KEY_PEPPER_V1="SyntheticProdPepKey!0192837465abcfed0987654321ab",
                CORS_ORIGINS=["https://app.ordura.example"],
            ),
        )
    assert exc_info.value.reason_code == "BACKOFF_OVERRIDE_FORBIDDEN_OUTSIDE_TESTING"
    assert called is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_parse_raw_in2_integrity_s4_d3_no_adapter_no_apply_no_tf():
    """S4-D3 + IN-2: NULL payload, length mismatch, SHA mismatch, missing row -> NEEDS_REVIEW / PAYLOAD_INTEGRITY_ERROR."""
    sid, iid = uuid.uuid4(), uuid.uuid4()
    good = b'{"ok":true}'
    good_sha = hashlib.sha256(good).hexdigest()
    assert (
        verify_raw_payload_integrity(
            raw_payload=good,
            expected_sha256=good_sha,
            expected_size_bytes=len(good),
            expected_source_id=sid,
            actual_source_id=sid,
            expected_integration_id=iid,
            actual_integration_id=iid,
        )
        is None
    )
    assert verify_raw_payload_integrity(
        raw_payload=None,
        expected_sha256=good_sha,
        expected_size_bytes=len(good),
        expected_source_id=sid,
        actual_source_id=sid,
        expected_integration_id=iid,
        actual_integration_id=iid,
    ) is not None
    assert verify_raw_payload_integrity(
        raw_payload=good,
        expected_sha256=good_sha,
        expected_size_bytes=len(good) + 1,
        expected_source_id=sid,
        actual_source_id=sid,
        expected_integration_id=iid,
        actual_integration_id=iid,
    ) is not None
    assert verify_raw_payload_integrity(
        raw_payload=good,
        expected_sha256="0" * 64,
        expected_size_bytes=len(good),
        expected_source_id=sid,
        actual_source_id=sid,
        expected_integration_id=iid,
        actual_integration_id=iid,
    ) is not None

    # Spy adapter that MUST NEVER be invoked on IN-2 failure
    adapter_calls = 0

    class _SpyAdapter(BasePartnerAdapter):
        adapter_name = "mock_partner_a"
        adapter_version = "spy_v1"

        def parse(self, raw_payload: bytes, context: AdapterParseContext) -> list[CanonicalEvent]:
            nonlocal adapter_calls
            adapter_calls += 1
            raise AssertionError("Adapter must NEVER be called on IN-2 integrity violation!")

    spy_registry = AdapterRegistry([_SpyAdapter()])

    for corrupt_case in ("null_payload", "bad_sha", "bad_len", "missing_row"):
        job = _make_claimed_job()
        apply_inserts = 0

        def _make_handler(case: str, j: ClaimedJob):
            def _h(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
                nonlocal apply_inserts
                if "JOIN public.delivery_partners" in sql:
                    if case == "missing_row":
                        return _FakeExecuteResult(rows=[])
                    return _FakeExecuteResult(
                        rows=[
                            {
                                "id": j.raw_event_id,
                                "tenant_id": j.tenant_id,
                                "source_id": j.source_id,
                                "integration_id": j.integration_id,
                                "raw_payload": None if case == "null_payload" else good,
                                "payload_sha256": ("f" * 64) if case == "bad_sha" else good_sha,
                                "payload_size_bytes": (len(good) + 5) if case == "bad_len" else len(good),
                                "recorded_adapter_version": None,
                                "source_code": "mock_partner_a",
                                "adapter_name": "mock_partner_a",
                                "partner_active": True,
                            }
                        ]
                    )
                if "INSERT INTO public.processing_jobs" in sql:
                    apply_inserts += 1
                    raise AssertionError("APPLY_EVENT must NEVER be inserted on IN-2 failure")
                if "UPDATE public.processing_jobs" in sql:
                    assert params["new_state"] == "NEEDS_REVIEW"
                    assert params["last_outcome"] == "NEEDS_REVIEW"
                    assert params["reason_code"] == PAYLOAD_INTEGRITY_ERROR_CODE
                    assert params["is_terminal"] is False
                    return _FakeExecuteResult(scalar_value=j.job_id, has_scalar=True)
                if "UPDATE public.job_attempt_history" in sql:
                    assert params["outcome"] == "NEEDS_REVIEW"
                    assert params["error_code"] == PAYLOAD_INTEGRITY_ERROR_CODE
                    return _FakeExecuteResult(scalar_value=j.attempt_id, has_scalar=True)
                if "FROM public.raw_events" in sql:
                    return _FakeExecuteResult(scalar_value=j.raw_event_id, has_scalar=True)
                if "SELECT job_type, state, reason_code, event_ordinal" in sql:
                    return _FakeExecuteResult(
                        rows=[
                            {
                                "job_type": "PARSE_RAW",
                                "state": "NEEDS_REVIEW",
                                "reason_code": PAYLOAD_INTEGRITY_ERROR_CODE,
                                "event_ordinal": None,
                            }
                        ]
                    )
                if "UPDATE public.raw_events" in sql:
                    assert params["derived_state"] == "NEEDS_REVIEW"
                    return _FakeExecuteResult(scalar_value=j.raw_event_id, has_scalar=True)
                raise AssertionError(f"Unexpected SQL: {sql}")

            return _h

        sf = _make_fake_session_factory(
            role_name=WORKER_PARSE_ROLE_NAME, handler=_make_handler(corrupt_case, job)
        )
        res = await execute_parse_raw(
            job,
            parse_raw_session_factory=sf,  # type: ignore[arg-type]
            adapter_registry=spy_registry,
        )
        assert res.final_job_state == "NEEDS_REVIEW"
        assert res.reason_code == PAYLOAD_INTEGRITY_ERROR_CODE
        assert res.created_apply_job_ids == ()
        assert res.derived.derived_state == "NEEDS_REVIEW"
        assert apply_inserts == 0

    assert adapter_calls == 0


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_parse_raw_tp_partner_a_and_b_local_timestamp_and_tpr():
    """TP (Partner A batch + Partner B local timestamp verbatim), TPr, mid-TP rollback, CAS==0."""
    # 1. Partner A batch (2 events)
    job_a = _make_claimed_job()
    payload_a = _sample_partner_a_batch_bytes()
    inserted_a: list[dict[str, Any]] = []

    def _h_a(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_a.raw_event_id,
                        "tenant_id": job_a.tenant_id,
                        "source_id": job_a.source_id,
                        "integration_id": job_a.integration_id,
                        "raw_payload": payload_a,
                        "payload_sha256": hashlib.sha256(payload_a).hexdigest(),
                        "payload_size_bytes": len(payload_a),
                        "recorded_adapter_version": None,
                        "source_code": "mock_partner_a",
                        "adapter_name": "mock_partner_a",
                        "partner_active": True,
                    }
                ]
            )
        if "SELECT id, event_ordinal, adapter_version" in sql:
            return _FakeExecuteResult(rows=[])
        if "INSERT INTO public.processing_jobs" in sql:
            inserted_a.append(params)
            return _FakeExecuteResult(scalar_value=uuid.uuid4(), has_scalar=True)
        if "UPDATE public.processing_jobs" in sql:
            assert params["new_state"] == "SUCCEEDED"
            assert params["last_outcome"] == "PARSE_SUCCEEDED"
            assert params["is_terminal"] is True
            assert params["adapter_version"] == "1.0.0"
            return _FakeExecuteResult(scalar_value=job_a.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            assert params["outcome"] == "SUCCEEDED"
            return _FakeExecuteResult(scalar_value=job_a.attempt_id, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=job_a.raw_event_id, has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            return _FakeExecuteResult(
                rows=[
                    {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                    {"job_type": "APPLY_EVENT", "state": "QUEUED", "reason_code": None, "event_ordinal": 0},
                    {"job_type": "APPLY_EVENT", "state": "QUEUED", "reason_code": None, "event_ordinal": 1},
                ]
            )
        if "UPDATE public.raw_events" in sql:
            assert params["derived_state"] == "PARSED"
            assert params["adapter_version"] == "1.0.0"
            return _FakeExecuteResult(scalar_value=job_a.raw_event_id, has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    res_a = await execute_parse_raw(
        job_a,
        parse_raw_session_factory=_make_fake_session_factory(role_name=WORKER_PARSE_ROLE_NAME, handler=_h_a),  # type: ignore[arg-type]
        adapter_registry=DEFAULT_ADAPTER_REGISTRY,
    )
    assert res_a.final_job_state == "SUCCEEDED"
    assert res_a.events_parsed_count == 2
    assert len(res_a.created_apply_job_ids) == 2
    assert res_a.derived.derived_state == "PARSED"
    assert [r["event_ordinal"] for r in inserted_a] == [0, 1]
    ce0 = json.loads(inserted_a[0]["canonical_event_json"])
    assert ce0["source_extras"]["platform_tags"] == ["FAST", "VIP"]

    # 2. Partner B flat payload: local timestamp WITHOUT offset & item_description preserved verbatim!
    job_b = _make_claimed_job()
    payload_b = _sample_partner_b_local_ts_bytes()
    inserted_b: list[dict[str, Any]] = []

    def _h_b(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_b.raw_event_id,
                        "tenant_id": job_b.tenant_id,
                        "source_id": job_b.source_id,
                        "integration_id": job_b.integration_id,
                        "raw_payload": payload_b,
                        "payload_sha256": hashlib.sha256(payload_b).hexdigest(),
                        "payload_size_bytes": len(payload_b),
                        "recorded_adapter_version": None,
                        "source_code": "mock_partner_b",
                        "adapter_name": "mock_partner_b",
                        "partner_active": True,
                    }
                ]
            )
        if "SELECT id, event_ordinal, adapter_version" in sql:
            return _FakeExecuteResult(rows=[])
        if "INSERT INTO public.processing_jobs" in sql:
            inserted_b.append(params)
            return _FakeExecuteResult(scalar_value=uuid.uuid4(), has_scalar=True)
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=job_b.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            return _FakeExecuteResult(scalar_value=job_b.attempt_id, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=job_b.raw_event_id, has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            return _FakeExecuteResult(
                rows=[
                    {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                    {"job_type": "APPLY_EVENT", "state": "QUEUED", "reason_code": None, "event_ordinal": 0},
                ]
            )
        if "UPDATE public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=job_b.raw_event_id, has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    res_b = await execute_parse_raw(
        job_b,
        parse_raw_session_factory=_make_fake_session_factory(role_name=WORKER_PARSE_ROLE_NAME, handler=_h_b),  # type: ignore[arg-type]
        adapter_registry=DEFAULT_ADAPTER_REGISTRY,
    )
    assert res_b.final_job_state == "SUCCEEDED"
    assert len(inserted_b) == 1
    ce_b = json.loads(inserted_b[0]["canonical_event_json"])
    assert ce_b["placed_at"] == {"raw_value": "2026-12-10T13:15:00", "has_explicit_offset": False}
    assert ce_b["items"][0]["item_description"] == "Extra tahini sauce"

    # 3. Permanent ParseError -> TPr (REJECTED, REJECTED_PARSE, L4 -> REJECTED)
    job_bad = _make_claimed_job()
    bad_payload = json.dumps({"envelope": {"event_type": "ORDER_CREATED"}}).encode("utf-8")

    def _h_tpr(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_bad.raw_event_id,
                        "tenant_id": job_bad.tenant_id,
                        "source_id": job_bad.source_id,
                        "integration_id": job_bad.integration_id,
                        "raw_payload": bad_payload,
                        "payload_sha256": hashlib.sha256(bad_payload).hexdigest(),
                        "payload_size_bytes": len(bad_payload),
                        "recorded_adapter_version": None,
                        "source_code": "mock_partner_a",
                        "adapter_name": "mock_partner_a",
                        "partner_active": True,
                    }
                ]
            )
        if "UPDATE public.processing_jobs" in sql:
            assert params["new_state"] == "REJECTED"
            assert params["last_outcome"] == "REJECTED_PARSE"
            assert params["is_terminal"] is True
            return _FakeExecuteResult(scalar_value=job_bad.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            assert params["outcome"] == "REJECTED"
            return _FakeExecuteResult(scalar_value=job_bad.attempt_id, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=job_bad.raw_event_id, has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            return _FakeExecuteResult(
                rows=[{"job_type": "PARSE_RAW", "state": "REJECTED", "reason_code": "MISSING_FIELD", "event_ordinal": None}]
            )
        if "UPDATE public.raw_events" in sql:
            assert params["derived_state"] == "REJECTED"
            assert params["final_reason"] == "MISSING_FIELD"
            return _FakeExecuteResult(scalar_value=job_bad.raw_event_id, has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    res_tpr = await execute_parse_raw(
        job_bad,
        parse_raw_session_factory=_make_fake_session_factory(role_name=WORKER_PARSE_ROLE_NAME, handler=_h_tpr),  # type: ignore[arg-type]
    )
    assert res_tpr.final_job_state == "REJECTED"
    assert res_tpr.reason_code == "MISSING_FIELD"
    assert res_tpr.derived.derived_state == "REJECTED"

    # 4. Mid-TP DB failure -> rollback + TransientProcessingError(LOCK_TIMEOUT)
    sessions_err: list[_ScriptedFakeSession] = []

    def _h_mid_fail(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _h_b(sql, params)
        if "SELECT id, event_ordinal, adapter_version" in sql:
            return _FakeExecuteResult(rows=[])
        if "INSERT INTO public.processing_jobs" in sql:
            raise OperationalError("INSERT", {}, Exception("canceling statement due to lock timeout (55P03)"))
        raise AssertionError(f"Unexpected SQL: {sql}")

    with pytest.raises(TransientProcessingError) as tp_exc:
        await execute_parse_raw(
            job_b,
            parse_raw_session_factory=_make_fake_session_factory(
                role_name=WORKER_PARSE_ROLE_NAME, handler=_h_mid_fail, sessions_out=sessions_err
            ),  # type: ignore[arg-type]
        )
    assert tp_exc.value.reason_code == "LOCK_TIMEOUT"
    assert sessions_err[-1].rolled_back is True

    # 5. L3 CAS == 0 rows -> LeaseLostRollbackSignal + rollback
    sessions_cas0: list[_ScriptedFakeSession] = []

    def _h_cas0(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)
        return _h_b(sql, params)

    with pytest.raises(LeaseLostRollbackSignal):
        await execute_parse_raw(
            job_b,
            parse_raw_session_factory=_make_fake_session_factory(
                role_name=WORKER_PARSE_ROLE_NAME, handler=_h_cas0, sessions_out=sessions_cas0
            ),  # type: ignore[arg-type]
        )
    assert sessions_cas0[-1].rolled_back is True


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_parse_raw_adapter_drift_t32_zero_apply_mutations():
    """T32: ADAPTER_DRIFT commits NEEDS_REVIEW / ADAPTER_DRIFT with 0 APPLY_EVENT writes."""
    # Pure unit matrix
    j1, j2 = uuid.uuid4(), uuid.uuid4()
    assert (
        detect_adapter_drift(
            [ExistingApplyJobSnapshot(j1, 0, "v1"), ExistingApplyJobSnapshot(j2, 1, "v1")],
            expected_event_count=2,
            current_adapter_version="v1",
            recorded_raw_adapter_version="v1",
            recorded_job_adapter_version="v1",
        )
        is None
    )
    assert detect_adapter_drift(
        [ExistingApplyJobSnapshot(j1, 0, "v1")],
        expected_event_count=2,
        current_adapter_version="v1",
        recorded_raw_adapter_version=None,
        recorded_job_adapter_version=None,
    ) is not None
    assert detect_adapter_drift(
        [ExistingApplyJobSnapshot(j1, 0, "v1"), ExistingApplyJobSnapshot(j2, 2, "v1")],
        expected_event_count=2,
        current_adapter_version="v1",
        recorded_raw_adapter_version=None,
        recorded_job_adapter_version=None,
    ) is not None
    assert detect_adapter_drift(
        [ExistingApplyJobSnapshot(j1, 0, "v0")],
        expected_event_count=1,
        current_adapter_version="v1",
        recorded_raw_adapter_version=None,
        recorded_job_adapter_version=None,
    ) is not None
    assert detect_adapter_drift(
        [],
        expected_event_count=1,
        current_adapter_version="v2",
        recorded_raw_adapter_version="v1",
        recorded_job_adapter_version=None,
    ) is not None

    # execute_parse_raw path with existing mismatched APPLY_EVENT count (1 existing vs 2 parsed)
    job = _make_claimed_job(adapter_version="1.0.0")
    payload = _sample_partner_a_batch_bytes()

    def _h_drift(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job.raw_event_id,
                        "tenant_id": job.tenant_id,
                        "source_id": job.source_id,
                        "integration_id": job.integration_id,
                        "raw_payload": payload,
                        "payload_sha256": hashlib.sha256(payload).hexdigest(),
                        "payload_size_bytes": len(payload),
                        "recorded_adapter_version": "1.0.0",
                        "source_code": "mock_partner_a",
                        "adapter_name": "mock_partner_a",
                        "partner_active": True,
                    }
                ]
            )
        if "SELECT id, event_ordinal, adapter_version" in sql:
            return _FakeExecuteResult(
                rows=[{"id": uuid.uuid4(), "event_ordinal": 0, "adapter_version": "1.0.0"}]
            )
        if "INSERT INTO public.processing_jobs" in sql:
            raise AssertionError("T32 violation: APPLY_EVENT inserted on ADAPTER_DRIFT!")
        if "UPDATE public.processing_jobs" in sql:
            assert params["new_state"] == "NEEDS_REVIEW"
            assert params["reason_code"] == ADAPTER_DRIFT_ERROR_CODE
            assert "adapter_version" not in sql
            return _FakeExecuteResult(scalar_value=job.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            assert params["outcome"] == "NEEDS_REVIEW"
            assert params["error_code"] == ADAPTER_DRIFT_ERROR_CODE
            return _FakeExecuteResult(scalar_value=job.attempt_id, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=job.raw_event_id, has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            return _FakeExecuteResult(
                rows=[
                    {"job_type": "PARSE_RAW", "state": "NEEDS_REVIEW", "reason_code": ADAPTER_DRIFT_ERROR_CODE, "event_ordinal": None},
                    {"job_type": "APPLY_EVENT", "state": "QUEUED", "reason_code": None, "event_ordinal": 0},
                ]
            )
        if "UPDATE public.raw_events" in sql:
            assert "adapter_version" not in sql
            assert params["derived_state"] == "NEEDS_REVIEW"
            return _FakeExecuteResult(scalar_value=job.raw_event_id, has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    res = await execute_parse_raw(
        job,
        parse_raw_session_factory=_make_fake_session_factory(role_name=WORKER_PARSE_ROLE_NAME, handler=_h_drift),  # type: ignore[arg-type]
    )
    assert res.final_job_state == "NEEDS_REVIEW"
    assert res.reason_code == ADAPTER_DRIFT_ERROR_CODE
    assert res.created_apply_job_ids == ()
    assert res.derived.derived_state == "NEEDS_REVIEW"


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_maintenance_reaper_releaser_sweeper_and_invariants_offline():
    """Reaper (advisory lock + requeue + exhaust + ascending L4), Releaser (4-key RPC), Sweeper (timeout + I5), Invariants."""
    # 1. Reaper advisory lock not acquired -> 0 work
    sf_nolock = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(scalar_value=False, has_scalar=True),
    )
    res_nl = await run_reaper_batch(sf_nolock)  # type: ignore[arg-type]
    assert res_nl.lock_acquired is False and res_nl.scanned == 0

    # 2. Reaper requeues job1 (failed 0->1), exhausts job2 (failed 4->5), reconciles L4 ascending!
    r_high = uuid.UUID("ffffffff-0000-0000-0000-000000000002")
    r_low = uuid.UUID("00000000-0000-0000-0000-000000000001")
    j_requeue, j_exhaust = uuid.uuid4(), uuid.uuid4()
    tok1, tok2 = uuid.uuid4(), uuid.uuid4()
    l4_order: list[uuid.UUID] = []

    def _h_reaper(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "pg_try_advisory_xact_lock" in sql:
            assert params["lock_key"] == REAPER_ADVISORY_LOCK_KEY
            return _FakeExecuteResult(scalar_value=True, has_scalar=True)
        if "FROM public.processing_jobs" in sql and "FOR UPDATE SKIP LOCKED" in sql:
            return _FakeExecuteResult(
                rows=[
                    {"id": j_requeue, "raw_event_id": r_high, "failed_attempts": 0, "attempt_no": 1, "attempt_token": tok1},
                    {"id": j_exhaust, "raw_event_id": r_low, "failed_attempts": 4, "attempt_no": 5, "attempt_token": tok2},
                ]
            )
        if "UPDATE public.processing_jobs" in sql and "LEASE_EXPIRED" in sql:
            assert "last_outcome = 'TRANSIENT_ERROR'" in sql
            assert params["backoff_seconds"] == 60
            return _FakeExecuteResult(scalar_value=j_requeue, has_scalar=True)
        if "UPDATE public.processing_jobs" in sql and "RETRIES_EXHAUSTED" in sql:
            assert "last_outcome = 'NEEDS_REVIEW'" in sql
            return _FakeExecuteResult(scalar_value=j_exhaust, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            assert "outcome = 'LEASE_EXPIRED'" in sql
            return _FakeExecuteResult(scalar_value=uuid.uuid4(), has_scalar=True)
        if "FROM public.raw_events" in sql and "FOR UPDATE" in sql:
            l4_order.append(params["raw_event_id"])
            return _FakeExecuteResult(scalar_value=params["raw_event_id"], has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            st = "QUEUED" if params["raw_event_id"] == r_high else "NEEDS_REVIEW"
            return _FakeExecuteResult(
                rows=[{"job_type": "PARSE_RAW", "state": st, "reason_code": None, "event_ordinal": None}]
            )
        if "UPDATE public.raw_events" in sql:
            assert "adapter_version" not in sql
            return _FakeExecuteResult(scalar_value=params["raw_event_id"], has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    res_rep = await run_reaper_batch(
        _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_h_reaper)  # type: ignore[arg-type]
    )
    assert res_rep.requeued == 1 and res_rep.exhausted == 1 and res_rep.attempts_closed == 2
    assert l4_order == [r_low, r_high]

    # 3. Releaser uses fn_filter_existing_order_keys ONLY and releases release_count 0 -> 1
    tid, sid, iid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    j_wait, r_wait = uuid.uuid4(), uuid.uuid4()

    def _h_releaser(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        assert "FROM public.orders" not in sql
        if "SELECT DISTINCT tenant_id, source_id, integration_id, external_order_id" in sql:
            return _FakeExecuteResult(
                rows=[{"tenant_id": tid, "source_id": sid, "integration_id": iid, "external_order_id": "ORD-W1"}]
            )
        if "fn_filter_existing_order_keys" in sql:
            keys = json.loads(params["keys_json"])
            assert len(keys) == 1 and set(keys[0].keys()) == {"tenant_id", "source_id", "integration_id", "external_order_id"}
            return _FakeExecuteResult(
                rows=[{"tenant_id": tid, "source_id": sid, "integration_id": iid, "external_order_id": "ORD-W1"}]
            )
        if "jsonb_to_recordset" in sql:
            return _FakeExecuteResult(rows=[{"id": j_wait, "raw_event_id": r_wait}])
        if "UPDATE public.processing_jobs" in sql:
            assert "release_count = 1" in sql
            return _FakeExecuteResult(scalar_value=j_wait, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=r_wait, has_scalar=True)
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            return _FakeExecuteResult(
                rows=[
                    {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                    {"job_type": "APPLY_EVENT", "state": "QUEUED", "reason_code": None, "event_ordinal": 0},
                ]
            )
        if "UPDATE public.raw_events" in sql:
            return _FakeExecuteResult(scalar_value=r_wait, has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    res_rel = await run_releaser_batch(
        _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_h_releaser)  # type: ignore[arg-type]
    )
    assert res_rel.candidate_keys == 1 and res_rel.matched_keys == 1 and res_rel.released == 1

    # 4. Sweeper expires WAITING_TIMEOUT and repairs I5 drift
    j_sw, r_sw, r_drift = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    repaired_params: list[dict[str, Any]] = []

    def _h_sweeper(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "expires_at < pg_catalog.clock_timestamp()" in sql and "SELECT id, raw_event_id" in sql:
            return _FakeExecuteResult(rows=[{"id": j_sw, "raw_event_id": r_sw}])
        if "reason_code = 'WAITING_TIMEOUT'" in sql:
            return _FakeExecuteResult(scalar_value=j_sw, has_scalar=True)
        if "FROM public.raw_events" in sql and "FOR UPDATE SKIP LOCKED" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": r_drift,
                        "derived_state": "PARSED",  # Stale! Actually SETTLED
                        "final_reason": None,
                        "succeeded_jobs_count": 0,
                        "rejected_jobs_count": 0,
                        "cancelled_jobs_count": 0,
                    }
                ]
            )
        if "FROM public.raw_events" in sql and "FOR UPDATE" in sql:
            return _FakeExecuteResult(scalar_value=r_sw, has_scalar=True)
        if "FROM public.raw_events" in sql and "LIMIT :i5_batch_size" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": r_drift,
                        "derived_state": "PARSED",
                        "final_reason": None,
                        "succeeded_jobs_count": 0,
                        "rejected_jobs_count": 0,
                        "cancelled_jobs_count": 0,
                    }
                ]
            )
        if "WHERE raw_event_id IN" in sql:
            return _FakeExecuteResult(
                rows=[
                    {"raw_event_id": r_drift, "job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                    {"raw_event_id": r_drift, "job_type": "APPLY_EVENT", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": 0},
                ]
            )
        if "SELECT job_type, state, reason_code, event_ordinal" in sql:
            if params["raw_event_id"] == r_sw:
                return _FakeExecuteResult(
                    rows=[
                        {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                        {"job_type": "APPLY_EVENT", "state": "NEEDS_REVIEW", "reason_code": "WAITING_TIMEOUT", "event_ordinal": 0},
                    ]
                )
            return _FakeExecuteResult(
                rows=[
                    {"job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                    {"job_type": "APPLY_EVENT", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": 0},
                ]
            )
        if "UPDATE public.raw_events" in sql:
            assert "adapter_version" not in sql
            if params["raw_event_id"] == r_drift:
                repaired_params.append(params)
            return _FakeExecuteResult(scalar_value=params["raw_event_id"], has_scalar=True)
        raise AssertionError(f"Unexpected SQL: {sql}")

    res_sw = await run_sweeper_batch(
        _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_h_sweeper)  # type: ignore[arg-type]
    )
    assert res_sw.timed_out_waiting == 1
    assert res_sw.i5_repaired_raw_events == 1
    assert res_sw.i5_last_scanned_raw_event_id == r_drift
    assert repaired_params[0]["derived_state"] == "SETTLED"
    assert repaired_params[0]["succeeded_jobs_count"] == 1

    # Verify I5 cursor pagination passes WHERE id > :after_id when i5_after_id is supplied
    seen_after_ids: list[uuid.UUID] = []

    def _h_sw_cursor(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "WHERE id > :after_id" in sql:
            seen_after_ids.append(params["after_id"])
            return _FakeExecuteResult(rows=[])
        return _FakeExecuteResult(rows=[])

    res_sw_next = await run_sweeper_batch(
        _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_h_sw_cursor),  # type: ignore[arg-type]
        i5_after_id=r_drift,
    )
    assert seen_after_ids == [r_drift]
    assert res_sw_next.i5_scanned_raw_events == 0
    assert res_sw_next.i5_last_scanned_raw_event_id is None

    # 5. Invariant checker detects both zero violations and I5 drift
    def _h_inv_clean(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "SELECT COUNT(*)" in sql or "AS violations" in sql:
            return _FakeExecuteResult(scalar_value=0, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(
                rows=[{"id": r_drift, "derived_state": "SETTLED", "final_reason": None, "succeeded_jobs_count": 1, "rejected_jobs_count": 0, "cancelled_jobs_count": 0}]
            )
        if "FROM public.processing_jobs" in sql:
            return _FakeExecuteResult(
                rows=[
                    {"raw_event_id": r_drift, "job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None},
                    {"raw_event_id": r_drift, "job_type": "APPLY_EVENT", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": 0},
                ]
            )
        raise AssertionError(f"Unexpected SQL: {sql}")

    inv_clean = await check_slice4_invariants(
        _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_h_inv_clean)  # type: ignore[arg-type]
    )
    assert inv_clean.all_zero is True

    # Corrupt PARSE_RAW=SUCCEEDED with 0 APPLY_EVENT jobs is detected as non-zero violation (fail-closed)
    def _h_inv_zero_apply(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "SELECT COUNT(*)" in sql or "AS violations" in sql:
            return _FakeExecuteResult(scalar_value=0, has_scalar=True)
        if "FROM public.raw_events" in sql:
            return _FakeExecuteResult(
                rows=[{"id": r_drift, "derived_state": "PARSED", "final_reason": None, "succeeded_jobs_count": 0, "rejected_jobs_count": 0, "cancelled_jobs_count": 0}]
            )
        if "FROM public.processing_jobs" in sql:
            return _FakeExecuteResult(
                rows=[{"raw_event_id": r_drift, "job_type": "PARSE_RAW", "state": "SUCCEEDED", "reason_code": None, "event_ordinal": None}]
            )
        raise AssertionError(f"Unexpected SQL: {sql}")

    inv_zero_apply = await check_slice4_invariants(
        _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_h_inv_zero_apply)  # type: ignore[arg-type]
    )
    assert inv_zero_apply.all_zero is False
    assert inv_zero_apply.i5_derived_state_drift_count == 1


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_attempt_close_failure_forces_full_rollback_all_paths():
    """I2 Fail-Closed: 0-row job_attempt_history close raises RuntimeError and rolls back TP, TPr, IN-2, ADAPTER_DRIFT, TF, and Reaper."""
    payload_a = _sample_partner_a_batch_bytes()
    payload_bad_parse = json.dumps({"envelope": {"event_type": "ORDER_CREATED"}}).encode("utf-8")

    # 1. TP (SUCCEEDED) -> attempt close returns 0 rows -> RuntimeError + full ROLLBACK (no L4)
    job_tp = _make_claimed_job()
    tp_sessions: list[_ScriptedFakeSession] = []

    def _h_tp_fail_close(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_tp.raw_event_id,
                        "tenant_id": job_tp.tenant_id,
                        "source_id": job_tp.source_id,
                        "integration_id": job_tp.integration_id,
                        "raw_payload": payload_a,
                        "payload_sha256": hashlib.sha256(payload_a).hexdigest(),
                        "payload_size_bytes": len(payload_a),
                        "recorded_adapter_version": None,
                        "source_code": "mock_partner_a",
                        "adapter_name": "mock_partner_a",
                        "partner_active": True,
                    }
                ]
            )
        if "SELECT id, event_ordinal, adapter_version" in sql:
            return _FakeExecuteResult(rows=[])
        if "INSERT INTO public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=uuid.uuid4(), has_scalar=True)
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=job_tp.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            assert params["job_id"] == job_tp.job_id
            assert params["attempt_token"] == job_tp.attempt_token
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)
        raise AssertionError(f"L4 or unexpected SQL must NOT run after attempt-close failure: {sql}")

    with pytest.raises(RuntimeError, match="FAIL-CLOSED ATTEMPT CLOSE"):
        await execute_parse_raw(
            job_tp,
            parse_raw_session_factory=_make_fake_session_factory(
                role_name=WORKER_PARSE_ROLE_NAME, handler=_h_tp_fail_close, sessions_out=tp_sessions
            ),  # type: ignore[arg-type]
        )
    assert tp_sessions[-1].rolled_back is True and tp_sessions[-1].committed is False

    # 2. TPr (REJECTED) -> attempt close returns 0 rows -> RuntimeError + full ROLLBACK
    job_tpr = _make_claimed_job()
    tpr_sessions: list[_ScriptedFakeSession] = []

    def _h_tpr_fail_close(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_tpr.raw_event_id,
                        "tenant_id": job_tpr.tenant_id,
                        "source_id": job_tpr.source_id,
                        "integration_id": job_tpr.integration_id,
                        "raw_payload": payload_bad_parse,
                        "payload_sha256": hashlib.sha256(payload_bad_parse).hexdigest(),
                        "payload_size_bytes": len(payload_bad_parse),
                        "recorded_adapter_version": None,
                        "source_code": "mock_partner_a",
                        "adapter_name": "mock_partner_a",
                        "partner_active": True,
                    }
                ]
            )
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=job_tpr.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)
        raise AssertionError(f"L4 must NOT run after TPr attempt-close failure: {sql}")

    with pytest.raises(RuntimeError, match="FAIL-CLOSED ATTEMPT CLOSE"):
        await execute_parse_raw(
            job_tpr,
            parse_raw_session_factory=_make_fake_session_factory(
                role_name=WORKER_PARSE_ROLE_NAME, handler=_h_tpr_fail_close, sessions_out=tpr_sessions
            ),  # type: ignore[arg-type]
        )
    assert tpr_sessions[-1].rolled_back is True and tpr_sessions[-1].committed is False

    # 3. IN-2 (PAYLOAD_INTEGRITY_ERROR) -> attempt close returns 0 rows -> RuntimeError + full ROLLBACK
    job_in2 = _make_claimed_job()
    in2_sessions: list[_ScriptedFakeSession] = []

    def _h_in2_fail_close(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_in2.raw_event_id,
                        "tenant_id": job_in2.tenant_id,
                        "source_id": job_in2.source_id,
                        "integration_id": job_in2.integration_id,
                        "raw_payload": None,
                        "payload_sha256": "0" * 64,
                        "payload_size_bytes": 10,
                        "recorded_adapter_version": None,
                        "source_code": "mock_partner_a",
                        "adapter_name": "mock_partner_a",
                        "partner_active": True,
                    }
                ]
            )
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=job_in2.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)
        raise AssertionError(f"L4 must NOT run after IN-2 attempt-close failure: {sql}")

    with pytest.raises(RuntimeError, match="FAIL-CLOSED ATTEMPT CLOSE"):
        await execute_parse_raw(
            job_in2,
            parse_raw_session_factory=_make_fake_session_factory(
                role_name=WORKER_PARSE_ROLE_NAME, handler=_h_in2_fail_close, sessions_out=in2_sessions
            ),  # type: ignore[arg-type]
        )
    assert in2_sessions[-1].rolled_back is True and in2_sessions[-1].committed is False

    # 4. ADAPTER_DRIFT -> attempt close returns 0 rows -> RuntimeError + full ROLLBACK
    job_drift = _make_claimed_job(adapter_version="1.0.0")
    drift_sessions: list[_ScriptedFakeSession] = []

    def _h_drift_fail_close(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
        if "JOIN public.delivery_partners" in sql:
            return _FakeExecuteResult(
                rows=[
                    {
                        "id": job_drift.raw_event_id,
                        "tenant_id": job_drift.tenant_id,
                        "source_id": job_drift.source_id,
                        "integration_id": job_drift.integration_id,
                        "raw_payload": payload_a,
                        "payload_sha256": hashlib.sha256(payload_a).hexdigest(),
                        "payload_size_bytes": len(payload_a),
                        "recorded_adapter_version": "1.0.0",
                        "source_code": "mock_partner_a",
                        "adapter_name": "mock_partner_a",
                        "partner_active": True,
                    }
                ]
            )
        if "SELECT id, event_ordinal, adapter_version" in sql:
            return _FakeExecuteResult(
                rows=[{"id": uuid.uuid4(), "event_ordinal": 0, "adapter_version": "1.0.0"}]
            )
        if "UPDATE public.processing_jobs" in sql:
            return _FakeExecuteResult(scalar_value=job_drift.job_id, has_scalar=True)
        if "UPDATE public.job_attempt_history" in sql:
            return _FakeExecuteResult(scalar_value=None, has_scalar=True)
        raise AssertionError(f"L4 must NOT run after ADAPTER_DRIFT attempt-close failure: {sql}")

    with pytest.raises(RuntimeError, match="FAIL-CLOSED ATTEMPT CLOSE"):
        await execute_parse_raw(
            job_drift,
            parse_raw_session_factory=_make_fake_session_factory(
                role_name=WORKER_PARSE_ROLE_NAME, handler=_h_drift_fail_close, sessions_out=drift_sessions
            ),  # type: ignore[arg-type]
        )
    assert drift_sessions[-1].rolled_back is True and drift_sessions[-1].committed is False

    # 5. TF (both requeue failed_attempts=1 and exhaust failed_attempts=4) -> RuntimeError + full ROLLBACK
    for prev_failed in (1, 4):
        job_tf = _make_claimed_job(failed_attempts=prev_failed)
        tf_sessions: list[_ScriptedFakeSession] = []

        def _make_tf_fail_close(pf: int, j: ClaimedJob):
            def _h(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
                if "FOR UPDATE" in sql and "public.processing_jobs" in sql:
                    return _FakeExecuteResult(
                        rows=[{"id": j.job_id, "raw_event_id": j.raw_event_id, "failed_attempts": pf}]
                    )
                if "UPDATE public.processing_jobs" in sql:
                    return _FakeExecuteResult(scalar_value=j.job_id, has_scalar=True)
                if "UPDATE public.job_attempt_history" in sql:
                    return _FakeExecuteResult(scalar_value=None, has_scalar=True)
                raise AssertionError(f"L4 must NOT run after TF attempt-close failure: {sql}")

            return _h

        with pytest.raises(RuntimeError, match="FAIL-CLOSED ATTEMPT CLOSE"):
            await record_transient_failure(
                _make_fake_session_factory(
                    role_name=WORKER_QUEUE_ROLE_NAME,
                    handler=_make_tf_fail_close(prev_failed, job_tf),
                    sessions_out=tf_sessions,
                ),  # type: ignore[arg-type]
                job=job_tf,
                reason_code="LOCK_TIMEOUT",
            )
        assert tf_sessions[-1].rolled_back is True and tf_sessions[-1].committed is False

    # 6. Reaper (both requeue failed_attempts=0 and exhaust failed_attempts=4) -> RuntimeError + full ROLLBACK
    for prev_failed in (0, 4):
        reap_job_id, reap_raw_id, reap_tok = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        reap_sessions: list[_ScriptedFakeSession] = []

        def _make_reap_fail_close(pf: int, jid: uuid.UUID, rid: uuid.UUID, tok: uuid.UUID):
            def _h(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
                if "pg_try_advisory_xact_lock" in sql:
                    return _FakeExecuteResult(scalar_value=True, has_scalar=True)
                if "FROM public.processing_jobs" in sql and "FOR UPDATE SKIP LOCKED" in sql:
                    return _FakeExecuteResult(
                        rows=[
                            {
                                "id": jid,
                                "raw_event_id": rid,
                                "failed_attempts": pf,
                                "attempt_no": pf + 1,
                                "attempt_token": tok,
                            }
                        ]
                    )
                if "UPDATE public.processing_jobs" in sql:
                    return _FakeExecuteResult(scalar_value=jid, has_scalar=True)
                if "UPDATE public.job_attempt_history" in sql:
                    assert params["job_id"] == jid
                    assert params["attempt_no"] == pf + 1
                    assert params["attempt_token"] == tok
                    return _FakeExecuteResult(scalar_value=None, has_scalar=True)
                raise AssertionError(f"L4 must NOT run after Reaper attempt-close failure: {sql}")

            return _h

        with pytest.raises(RuntimeError, match="FAIL-CLOSED ATTEMPT CLOSE"):
            await run_reaper_batch(
                _make_fake_session_factory(
                    role_name=WORKER_QUEUE_ROLE_NAME,
                    handler=_make_reap_fail_close(prev_failed, reap_job_id, reap_raw_id, reap_tok),
                    sessions_out=reap_sessions,
                )  # type: ignore[arg-type]
            )
        assert reap_sessions[-1].rolled_back is True and reap_sessions[-1].committed is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_dispatcher_and_runtime_deadline_lease_lost_and_s4_d2_scope():
    """Dispatcher & WorkerRuntime: S4-D2 PARSE_RAW-only, T2_DEADLINE -> TF, LeaseLost skips TF, clean stop."""
    test_cfg = Settings(
        ENVIRONMENT="testing",
        WORKER_LEASE_SECONDS=60,
        WORKER_HEARTBEAT_INTERVAL_SECONDS=20,
        WORKER_T2_DEADLINE_SECONDS=1,
    )
    fake_hb = _FakeHeartbeatEngine([datetime.now(timezone.utc) + timedelta(seconds=60)])
    tf_reasons: list[str] = []

    def _make_queue_tf_sf(job: ClaimedJob):
        def _h(sql: str, params: dict[str, Any]) -> _FakeExecuteResult:
            if "FOR UPDATE" in sql and "public.processing_jobs" in sql:
                return _FakeExecuteResult(
                    rows=[{"id": job.job_id, "raw_event_id": job.raw_event_id, "failed_attempts": 0}]
                )
            if "UPDATE public.processing_jobs" in sql:
                tf_reasons.append(params["reason_code"])
                return _FakeExecuteResult(scalar_value=job.job_id, has_scalar=True)
            if "UPDATE public.job_attempt_history" in sql:
                return _FakeExecuteResult(scalar_value=job.attempt_id, has_scalar=True)
            if "FROM public.raw_events" in sql:
                return _FakeExecuteResult(scalar_value=job.raw_event_id, has_scalar=True)
            if "SELECT job_type, state, reason_code, event_ordinal" in sql:
                return _FakeExecuteResult(
                    rows=[{"job_type": "PARSE_RAW", "state": "QUEUED", "reason_code": "T2_DEADLINE", "event_ordinal": None}]
                )
            if "UPDATE public.raw_events" in sql:
                return _FakeExecuteResult(scalar_value=job.raw_event_id, has_scalar=True)
            raise AssertionError(f"Unexpected SQL: {sql}")

        return _make_fake_session_factory(role_name=WORKER_QUEUE_ROLE_NAME, handler=_h)

    # 1. S4-D2: supported_job_types == ("PARSE_RAW",) without apply handler, APPLY_EVENT raises NotImplementedError
    job_apply = _make_claimed_job(job_type="APPLY_EVENT")
    disp_s4 = JobDispatcher(
        queue_session_factory=_make_queue_tf_sf(job_apply),  # type: ignore[arg-type]
        heartbeat_autocommit_engine=fake_hb,  # type: ignore[arg-type]
        parse_raw_session_factory=_make_queue_tf_sf(job_apply),  # type: ignore[arg-type]
        settings_obj=test_cfg,
    )
    assert disp_s4.supported_job_types == ("PARSE_RAW",)
    with pytest.raises(NotImplementedError):
        await disp_s4.dispatch_claimed_job(job_apply)
    assert tf_reasons == []

    # 2. Handler exceeding WORKER_T2_DEADLINE_SECONDS -> TF(reason_code="T2_DEADLINE")
    job_slow = _make_claimed_job()

    async def _slow_handler(j: ClaimedJob, ev: Optional[asyncio.Event]):
        await asyncio.sleep(5.0)
        raise AssertionError("Should have timed out")

    disp_slow = JobDispatcher(
        queue_session_factory=_make_queue_tf_sf(job_slow),  # type: ignore[arg-type]
        heartbeat_autocommit_engine=fake_hb,  # type: ignore[arg-type]
        parse_raw_session_factory=_make_queue_tf_sf(job_slow),  # type: ignore[arg-type]
        settings_obj=test_cfg,
        parse_raw_handler=_slow_handler,  # type: ignore[arg-type]
    )
    res_slow = await disp_slow.dispatch_claimed_job(job_slow)
    assert res_slow.outcome == "TRANSIENT_FAILURE"
    assert res_slow.reason_code == "T2_DEADLINE"
    assert tf_reasons == ["T2_DEADLINE"]

    # 3. Handler raising LeaseLostRollbackSignal -> LEASE_LOST and ZERO TF calls
    tf_reasons.clear()
    job_lost = _make_claimed_job()

    async def _lost_handler(j: ClaimedJob, ev: Optional[asyncio.Event]):
        raise LeaseLostRollbackSignal("CAS 0 rows", reason_code="LEASE_LOST")

    disp_lost = JobDispatcher(
        queue_session_factory=_make_queue_tf_sf(job_lost),  # type: ignore[arg-type]
        heartbeat_autocommit_engine=fake_hb,  # type: ignore[arg-type]
        parse_raw_session_factory=_make_queue_tf_sf(job_lost),  # type: ignore[arg-type]
        settings_obj=test_cfg,
        parse_raw_handler=_lost_handler,  # type: ignore[arg-type]
    )
    res_lost = await disp_lost.dispatch_claimed_job(job_lost)
    assert res_lost.outcome == "LEASE_LOST"
    assert tf_reasons == []

    # 4. WorkerRuntime.run_worker_once() & run_worker_forever() clean shutdown
    empty_sf = _make_fake_session_factory(
        role_name=WORKER_QUEUE_ROLE_NAME,
        handler=lambda sql, p: _FakeExecuteResult(rows=[]),
    )
    rt = WorkerRuntime(
        worker_id="worker-rt-01",
        queue_session_factory=empty_sf,  # type: ignore[arg-type]
        heartbeat_autocommit_engine=fake_hb,  # type: ignore[arg-type]
        parse_raw_session_factory=empty_sf,  # type: ignore[arg-type]
        settings_obj=test_cfg,
    )
    assert await run_worker_once(rt) is None

    stop_ev = asyncio.Event()

    async def _stop_soon():
        await asyncio.sleep(0.05)
        stop_ev.set()

    stopper = asyncio.create_task(_stop_soon())
    await run_worker_forever(rt, stop_event=stop_ev, poll_interval_seconds=0.01, enable_maintenance_loops=True)
    await stopper


@pytest.mark.structural
def test_slice4_ast_security_isolation_and_no_forbidden_patterns():
    """Static AST & source audit across all `backend/app/workers/*.py` modules (reconciled for Slice 5 `S5-D1`)."""
    expected_files = {
        "__init__.py",
        "__main__.py",
        "lifecycle.py",
        "parse_raw_processor.py",
        "apply_event_processor.py",
        "maintenance.py",
        "dispatcher.py",
        "runtime.py",
        "outbound_sync_worker.py",
    }
    actual_files = {p.name for p in WORKERS_DIR.glob("*.py")}
    assert actual_files == expected_files

    global_forbidden_imports = {
        "fastapi",
        "starlette",
        "backend.app.api.v1.ingest",
        "backend.app.services.intake_service",
    }
    order_mgmt_import = "backend.app.services.order_management_service"
    apply_proc_import = "backend.app.workers.apply_event_processor"

    def _non_docstring_str_literals(tree: ast.AST) -> list[str]:
        doc_nodes: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    doc_nodes.add(id(node.body[0].value))
        return [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in doc_nodes
        ]

    for fname in sorted(expected_files):
        path = WORKERS_DIR / fname
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))

        # No Python `assert` statements in runtime worker modules (`F-16` / `python -O`)
        assert not any(isinstance(node, ast.Assert) for node in ast.walk(tree)), (
            f"Runtime assert statement found in {fname}."
        )

        # No forbidden imports (per-file boundaries preserve Slice 4 & Slice 5 role isolation)
        file_forbidden = set(global_forbidden_imports)
        if fname != "apply_event_processor.py":
            file_forbidden.add(order_mgmt_import)
        if fname != "dispatcher.py":
            file_forbidden.add(apply_proc_import)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in file_forbidden, f"Forbidden import {alias.name} in {fname}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                for bad in file_forbidden:
                    assert node.module != bad and not node.module.startswith(bad + "."), (
                        f"Forbidden import-from {node.module} in {fname}"
                    )

        # No executable SQL SET ROLE / SET LOCAL ROLE or SELECT * in any non-docstring literal
        for literal in _non_docstring_str_literals(tree):
            upper = literal.upper()
            assert "SET ROLE" not in upper and "SET LOCAL ROLE" not in upper, (
                f"Forbidden SET ROLE SQL literal in {fname}"
            )
            assert "SELECT *" not in upper, f"Forbidden SELECT * in {fname}"

    # Specific isolation checks for parse_raw_processor.py (ZERO source_configs / Order Core)
    parse_tree = ast.parse((WORKERS_DIR / "parse_raw_processor.py").read_text(encoding="utf-8"))
    for sql_lit in _non_docstring_str_literals(parse_tree):
        low = sql_lit.lower()
        for forbidden_table in (
            "source_configs",
            "source_status_mapping_versions",
            "source_status_mapping_entries",
            "public.integrations",
            "public.branches",
            "branch_partner_mappings",
            "public.orders",
            "order_items",
            "order_status_history",
            "order_content_revisions",
            "order_content_revision_items",
        ):
            assert forbidden_table not in low, (
                f"parse_raw_processor.py literal references forbidden table {forbidden_table!r}"
            )

    # Specific isolation checks for lifecycle.py & maintenance.py (ZERO raw_payload / canonical_event / direct Order Core)
    for mod_name in ("lifecycle.py", "maintenance.py"):
        mod_tree = ast.parse((WORKERS_DIR / mod_name).read_text(encoding="utf-8"))
        for sql_lit in _non_docstring_str_literals(mod_tree):
            low = sql_lit.lower()
            for forbidden_ident in (
                "raw_payload",
                "canonical_event",
                "public.orders",
                "order_items",
                "order_status_history",
                "order_content_revisions",
                "order_content_revision_items",
                "source_configs",
            ):
                assert forbidden_ident not in low, (
                    f"{mod_name} literal references forbidden identifier {forbidden_ident!r}"
                )


# =============================================================================
# PART B — LIVE POSTGRESQL 18.4 VERIFICATION TESTS (STAGE 4-B ONLY)
# Registered individually in `tests/conftest.py::PER_TEST_REQUIRED_DSNS`
# NEVER executed in Stage 4-A Offline Verification!
# =============================================================================


def _to_asyncpg_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _live_seed_tenant_and_partners(app_conn: asyncpg.Connection) -> dict[str, Any]:
    """Seeds an isolated tenant, branch, both partners, source_configs, and integrations via `ordura_app`."""
    tag = uuid.uuid4().hex[:10]
    async with app_conn.transaction():
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
        )
        tid = await app_conn.fetchval(
            "INSERT INTO public.tenants (name, slug, is_active) VALUES ($1, $2, true) RETURNING id",
            f"Slice4 Tenant {tag}",
            f"slice4-tenant-{tag}",
        )
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
        )
        bid = await app_conn.fetchval(
            "INSERT INTO public.branches (tenant_id, name, code, city, is_active) "
            "VALUES ($1, $2, $3, 'Riyadh', true) RETURNING id",
            tid,
            f"Slice4 Branch {tag}",
            f"S4-BR-{tag}",
        )
        pid_a = await app_conn.fetchval(
            "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
            "VALUES ($1, $2, 'mock_partner_a', true) RETURNING id",
            f"S4 Partner A {tag}",
            f"s4_pa_{tag}",
        )
        pid_b = await app_conn.fetchval(
            "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
            "VALUES ($1, $2, 'mock_partner_b', true) RETURNING id",
            f"S4 Partner B {tag}",
            f"s4_pb_{tag}",
        )
        await app_conn.execute(
            "INSERT INTO public.source_configs (source_id, freshness_mode, require_freshness_token, "
            "latest_snapshot_guaranteed, declared_timezone) VALUES ($1, 'VERSION', false, false, NULL)",
            pid_a,
        )
        await app_conn.execute(
            "INSERT INTO public.source_configs (source_id, freshness_mode, require_freshness_token, "
            "latest_snapshot_guaranteed, declared_timezone) VALUES ($1, 'UPDATED_AT', false, true, 'Asia/Riyadh')",
            pid_b,
        )
        iid_a = await app_conn.fetchval(
            "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
            tid,
            pid_a,
        )
        iid_b = await app_conn.fetchval(
            "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
            tid,
            pid_b,
        )
        await app_conn.execute(
            "INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, "
            "integration_id, external_store_id, is_active) VALUES ($1, $2, $3, $4, true)",
            tid,
            bid,
            iid_a,
            f"STORE-A-{tag}",
        )
        await app_conn.execute(
            "INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, "
            "integration_id, external_store_id, is_active) VALUES ($1, $2, $3, $4, true)",
            tid,
            bid,
            iid_b,
            f"STORE-B-{tag}",
        )
    return {
        "tag": tag,
        "tenant_id": tid,
        "branch_id": bid,
        "partner_a_id": pid_a,
        "partner_b_id": pid_b,
        "integration_a_id": iid_a,
        "integration_b_id": iid_b,
    }


async def _live_insert_t1_raw_and_parse_job(
    app_conn: asyncpg.Connection,
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    integration_id: uuid.UUID,
    payload_bytes: bytes,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Inserts a clean T1 `raw_events` + `PARSE_RAW (QUEUED)` pair via `ordura_app`."""
    sha = hashlib.sha256(payload_bytes).hexdigest()
    sig = hashlib.sha256(f"{integration_id}:{uuid.uuid4().hex}".encode("utf-8")).hexdigest()
    async with app_conn.transaction():
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tenant_id)
        )
        raw_id = await app_conn.fetchval(
            """
            INSERT INTO public.raw_events (
                tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
            ) VALUES ($1, $2, $3, $4, $5, $6, '{}'::jsonb, $7, 'RECEIVED')
            RETURNING id
            """,
            tenant_id,
            source_id,
            integration_id,
            payload_bytes,
            sha,
            len(payload_bytes),
            sig,
        )
        job_id = await app_conn.fetchval(
            """
            INSERT INTO public.processing_jobs (
                tenant_id, source_id, integration_id, raw_event_id, job_type, state
            ) VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED')
            RETURNING id
            """,
            tenant_id,
            source_id,
            integration_id,
            raw_id,
        )
    return raw_id, job_id


async def _live_claim_apply_job_for_fixture(
    queue_conn: asyncpg.Connection,
    *,
    job_id: uuid.UUID,
    worker_id: str,
    lease_seconds: int = 60,
) -> ClaimedJob:
    """
    Fixture helper for live `APPLY_EVENT` tests (`T27` / `WR-2`) respecting `S4-D2`:
    transitions a specific `QUEUED` `APPLY_EVENT` job to `RUNNING` via real `ordura_worker_queue`
    SQL (with active lease, `attempt_token`, and open `job_attempt_history` row — ZERO trigger
    or RLS bypasses) without calling `claim_next_job()` on `APPLY_EVENT`.
    """
    token = uuid.uuid4()
    async with queue_conn.transaction():
        row = await queue_conn.fetchrow(
            """
            UPDATE public.processing_jobs
            SET state = 'RUNNING',
                attempt_no = attempt_no + 1,
                attempt_token = $2,
                locked_by = $3,
                lease_expires_at = pg_catalog.clock_timestamp() + make_interval(secs => $4)
            WHERE id = $1
              AND job_type = 'APPLY_EVENT'
              AND state = 'QUEUED'
              AND run_at <= pg_catalog.clock_timestamp()
            RETURNING id, tenant_id, source_id, integration_id, raw_event_id, job_type,
                      event_ordinal, attempt_no, failed_attempts, replay_generation,
                      release_count, lease_expires_at, ordering_key, external_order_id, adapter_version
            """,
            job_id,
            token,
            worker_id,
            lease_seconds,
        )
        assert row is not None, f"Failed to transition APPLY_EVENT job {job_id} to RUNNING"
        attempt_id = await queue_conn.fetchval(
            """
            INSERT INTO public.job_attempt_history (
                tenant_id, job_id, attempt_no, attempt_token, worker_id
            ) VALUES ($1, $2, $3, $4, $5)
            RETURNING id
            """,
            row["tenant_id"],
            row["id"],
            row["attempt_no"],
            token,
            worker_id,
        )
    return ClaimedJob(
        job_id=row["id"],
        tenant_id=row["tenant_id"],
        source_id=row["source_id"],
        integration_id=row["integration_id"],
        raw_event_id=row["raw_event_id"],
        job_type=row["job_type"],
        event_ordinal=row["event_ordinal"],
        attempt_no=int(row["attempt_no"]),
        failed_attempts=int(row["failed_attempts"]),
        replay_generation=int(row["replay_generation"]),
        release_count=int(row["release_count"]),
        attempt_token=token,
        locked_by=worker_id,
        lease_expires_at=row["lease_expires_at"],
        attempt_id=attempt_id,
        ordering_key=row["ordering_key"],
        external_order_id=row["external_order_id"],
        adapter_version=row["adapter_version"],
    )


@pytest.mark.asyncio
async def test_live_slice4_role_privilege_denials_parse_and_queue_t45():
    """Live T45: PostgreSQL denies forbidden tables/columns and enforces cross-tenant RLS for worker roles."""
    app_dsn = _to_asyncpg_dsn(require_test_app_database_url())
    queue_dsn = _to_asyncpg_dsn(require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME))
    parse_dsn = _to_asyncpg_dsn(require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME))

    # Seed two isolated tenants strictly via `ordura_app` (seeding ONLY), then close `app_conn`
    app_conn = await asyncpg.connect(app_dsn)
    try:
        seed_a = await _live_seed_tenant_and_partners(app_conn)
        seed_b = await _live_seed_tenant_and_partners(app_conn)
        raw_a, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed_a["tenant_id"],
            source_id=seed_a["partner_a_id"],
            integration_id=seed_a["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )
        raw_b, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed_b["tenant_id"],
            source_id=seed_b["partner_a_id"],
            integration_id=seed_b["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )
    finally:
        await app_conn.close()

    q_conn = await asyncpg.connect(queue_dsn)
    p_conn = await asyncpg.connect(parse_dsn)
    try:
        # 1. `ordura_worker_parse` denied `42501` on all 11 forbidden tables
        for forbidden_tbl in (
            "public.source_configs",
            "public.source_status_mapping_versions",
            "public.source_status_mapping_entries",
            "public.integrations",
            "public.branches",
            "public.branch_partner_mappings",
            "public.orders",
            "public.order_items",
            "public.order_status_history",
            "public.order_content_revisions",
            "public.order_content_revision_items",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await p_conn.fetch(f"SELECT 1 FROM {forbidden_tbl} LIMIT 1")

        # 2. `ordura_worker_parse` cross-tenant & fail-closed RLS isolation on `public.raw_events`
        # 2a. Empty / absent tenant context -> 0 rows visible (Fail-Closed)
        async with p_conn.transaction(readonly=True):
            empty_ctx_rows = await p_conn.fetch(
                "SELECT id FROM public.raw_events WHERE id = ANY($1::uuid[])",
                [raw_a, raw_b],
            )
            assert empty_ctx_rows == []

        async with p_conn.transaction(readonly=True):
            await p_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', '', true)")
            blank_ctx_rows = await p_conn.fetch(
                "SELECT id FROM public.raw_events WHERE id = ANY($1::uuid[])",
                [raw_a, raw_b],
            )
            assert blank_ctx_rows == []

        # 2b. Tenant B context -> 0 rows of Tenant A visible; ONLY Tenant B visible
        async with p_conn.transaction(readonly=True):
            await p_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_b["tenant_id"]),
            )
            cross_a_under_b = await p_conn.fetch(
                "SELECT id FROM public.raw_events WHERE id = $1",
                raw_a,
            )
            assert cross_a_under_b == []
            vis_under_b = await p_conn.fetch(
                "SELECT id FROM public.raw_events WHERE id = ANY($1::uuid[])",
                [raw_a, raw_b],
            )
            assert [r["id"] for r in vis_under_b] == [raw_b]

        # 2c. Tenant A context -> ONLY Tenant A visible
        async with p_conn.transaction(readonly=True):
            await p_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_a["tenant_id"]),
            )
            vis_under_a = await p_conn.fetch(
                "SELECT id FROM public.raw_events WHERE id = ANY($1::uuid[])",
                [raw_a, raw_b],
            )
            assert [r["id"] for r in vis_under_a] == [raw_a]

        # 3. `ordura_worker_queue` denied `42501` on forbidden columns, source_configs, and ALL 5 Order Core tables
        for forbidden_q_sql in (
            "SELECT raw_payload FROM public.raw_events LIMIT 1",
            "SELECT canonical_event FROM public.processing_jobs LIMIT 1",
            "SELECT 1 FROM public.source_configs LIMIT 1",
            "SELECT 1 FROM public.orders LIMIT 1",
            "SELECT 1 FROM public.order_items LIMIT 1",
            "SELECT 1 FROM public.order_status_history LIMIT 1",
            "SELECT 1 FROM public.order_content_revisions LIMIT 1",
            "SELECT 1 FROM public.order_content_revision_items LIMIT 1",
            "UPDATE public.raw_events SET adapter_version = 'x' WHERE false",
            "UPDATE public.processing_jobs SET adapter_version = 'x' WHERE false",
            "UPDATE public.processing_jobs SET terminal_at = clock_timestamp() WHERE false",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await q_conn.execute(forbidden_q_sql)
    finally:
        await q_conn.close()
        await p_conn.close()


@pytest.mark.asyncio
async def test_live_slice4_parse_raw_e2e_partners_a_b_tpr_in2_and_adapter_drift_t32():
    """Live E2E: Partner A batch, Partner B local TS, S4-D2 claim isolation, TPr, IN-2 (S4-D3), ADAPTER_DRIFT (T32)."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    admin_url = require_test_bootstrap_admin_database_url()

    q_eng, q_sf = create_worker_session_factory(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    hb_eng = create_heartbeat_autocommit_engine(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    p_eng, p_sf = create_worker_session_factory(p_url, expected_role=WORKER_PARSE_ROLE_NAME, testing=True)
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))
    admin_conn = await asyncpg.connect(_to_asyncpg_dsn(admin_url))

    try:
        seed = await _live_seed_tenant_and_partners(app_conn)
        rt = WorkerRuntime(
            worker_id="live-s4-e2e",
            queue_session_factory=q_sf,
            heartbeat_autocommit_engine=hb_eng,
            parse_raw_session_factory=p_sf,
            settings_obj=Settings(ENVIRONMENT="testing"),
        )

        # 1. Partner A batch (2 events)
        raw_a, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )
        res_a = await rt.run_worker_once()
        assert res_a is not None and res_a.outcome == "COMPLETED"
        assert res_a.parse_result is not None and res_a.parse_result.final_job_state == "SUCCEEDED"
        assert len(res_a.parse_result.created_apply_job_ids) == 2

        # S4-D2: APPLY_EVENT jobs exist in QUEUED state, yet run_worker_once() MUST return None!
        assert await rt.run_worker_once() is None

        # 2. Partner B local timestamp preserved verbatim
        raw_b, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_b_id"],
            integration_id=seed["integration_b_id"],
            payload_bytes=_sample_partner_b_local_ts_bytes(),
        )
        res_b = await rt.run_worker_once()
        assert res_b is not None and res_b.outcome == "COMPLETED"
        ce_raw = await admin_conn.fetchval(
            "SELECT canonical_event::text FROM public.processing_jobs "
            "WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT' AND event_ordinal = 0",
            raw_b,
        )
        ce_obj = json.loads(ce_raw)
        assert ce_obj["placed_at"] == {"raw_value": "2026-12-10T13:15:00", "has_explicit_offset": False}
        assert ce_obj["items"][0]["item_description"] == "Extra tahini sauce"

        # 3. TPr permanent parse error
        raw_tpr, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=b'{"envelope":{"event_type":"ORDER_CREATED"}}',
        )
        res_tpr = await rt.run_worker_once()
        assert res_tpr is not None and res_tpr.parse_result is not None
        assert res_tpr.parse_result.final_job_state == "REJECTED"
        assert res_tpr.parse_result.derived.derived_state == "REJECTED"

        # 4. IN-2 integrity failure (corrupt payload_sha256 in DB via admin -> NEEDS_REVIEW / PAYLOAD_INTEGRITY_ERROR)
        raw_in2, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )
        async with admin_conn.transaction():
            await admin_conn.execute("ALTER TABLE public.raw_events DISABLE TRIGGER USER")
            await admin_conn.execute(
                "UPDATE public.raw_events SET payload_sha256 = $2 WHERE id = $1",
                raw_in2,
                "0" * 64,
            )
            await admin_conn.execute("ALTER TABLE public.raw_events ENABLE TRIGGER USER")
        res_in2 = await rt.run_worker_once()
        assert res_in2 is not None and res_in2.parse_result is not None
        assert res_in2.parse_result.final_job_state == "NEEDS_REVIEW"
        assert res_in2.parse_result.reason_code == PAYLOAD_INTEGRITY_ERROR_CODE

        # 5. ADAPTER_DRIFT (T32): pre-existing single APPLY_EVENT with mismatched version for 2-event batch
        raw_drift, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )
        await admin_conn.execute(
            """
            INSERT INTO public.processing_jobs (
                tenant_id, source_id, integration_id, raw_event_id, job_type, event_ordinal,
                state, ordering_key, external_order_id, canonical_event, adapter_version
            ) VALUES ($1, $2, $3, $4, 'APPLY_EVENT', 0, 'QUEUED', 'k-drift', 'PA-ORD-1001', '{}'::jsonb, '0.9.0')
            """,
            seed["tenant_id"],
            seed["partner_a_id"],
            seed["integration_a_id"],
            raw_drift,
        )
        res_drift = await rt.run_worker_once()
        assert res_drift is not None and res_drift.parse_result is not None
        assert res_drift.parse_result.final_job_state == "NEEDS_REVIEW"
        assert res_drift.parse_result.reason_code == ADAPTER_DRIFT_ERROR_CODE
        assert (
            await admin_conn.fetchval(
                "SELECT COUNT(*) FROM public.processing_jobs WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                raw_drift,
            )
            == 1
        )

        # Invariants I1 = I2 = I3 = I5 = 0
        inv = await check_slice4_invariants(q_sf)
        assert inv.all_zero is True, f"Invariant violation: {inv}"
    finally:
        await app_conn.close()
        await admin_conn.close()
        await q_eng.dispose()
        await hb_eng.dispose()
        await p_eng.dispose()


@pytest.mark.asyncio
async def test_live_slice4_concurrent_claim_50_jobs_4_workers_t05_and_l4_concurrency_t27():
    """Live T05 + T27: 50 PARSE_RAW jobs claimed by 4 concurrent workers with 0 double-claims and 0 deadlocks."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)

    q_eng, q_sf = create_worker_session_factory(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    hb_eng = create_heartbeat_autocommit_engine(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    p_eng, p_sf = create_worker_session_factory(p_url, expected_role=WORKER_PARSE_ROLE_NAME, testing=True)
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))

    try:
        seed = await _live_seed_tenant_and_partners(app_conn)
        payload_bytes = _sample_partner_b_local_ts_bytes()
        expected_job_ids: set[uuid.UUID] = set()
        for _ in range(50):
            _, jid = await _live_insert_t1_raw_and_parse_job(
                app_conn,
                tenant_id=seed["tenant_id"],
                source_id=seed["partner_b_id"],
                integration_id=seed["integration_b_id"],
                payload_bytes=payload_bytes,
            )
            expected_job_ids.add(jid)

        async def _worker_loop(idx: int) -> list[uuid.UUID]:
            rt = WorkerRuntime(
                worker_id=f"live-t05-worker-{idx}",
                queue_session_factory=q_sf,
                heartbeat_autocommit_engine=hb_eng,
                parse_raw_session_factory=p_sf,
                settings_obj=Settings(ENVIRONMENT="testing"),
            )
            done: list[uuid.UUID] = []
            while True:
                res = await rt.run_worker_once()
                if res is None:
                    break
                assert res.outcome == "COMPLETED"
                done.append(res.job_id)
            return done

        per_worker = await asyncio.gather(*[_worker_loop(i) for i in range(4)])
        all_claimed = [jid for batch in per_worker for jid in batch]
        assert len(all_claimed) == 50
        assert len(set(all_claimed)) == 50
        assert set(all_claimed) == expected_job_ids

        # T27: Real 6-connection concurrent L4 contention on a SINGLE shared raw_event_id!
        six_event_batch = {
            "batch_id": "t27-shared-l4-batch",
            "events": [
                {
                    "envelope": {
                        "event_id": f"t27-ev-{idx}",
                        "event_type": "ORDER_STATUS_CHANGED",
                        "occurred_at": f"2026-12-10T10:0{idx}:00Z",
                    },
                    "merchant": {"store_id": "STORE-A-01"},
                    "order": {"order_ref": f"T27-ORD-{idx}", "status": "PREPARING"},
                }
                for idx in range(6)
            ],
        }
        raw_t27, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=json.dumps(six_event_batch, separators=(",", ":")).encode("utf-8"),
        )
        rt_t27_parse = WorkerRuntime(
            worker_id="live-t27-parse",
            queue_session_factory=q_sf,
            heartbeat_autocommit_engine=hb_eng,
            parse_raw_session_factory=p_sf,
            settings_obj=Settings(ENVIRONMENT="testing"),
        )
        parsed_t27 = await rt_t27_parse.run_worker_once()
        assert parsed_t27 is not None and parsed_t27.parse_result is not None
        shared_apply_ids = parsed_t27.parse_result.created_apply_job_ids
        assert len(shared_apply_ids) == 6

        # Prepare all 6 APPLY_EVENT jobs under `ordura_worker_queue` WITHOUT calling claim_next_job() (respecting S4-D2):
        # Jobs 0..1 undergo 4 prior TF cycles so their 5th concurrent TF exhausts to NEEDS_REVIEW,
        # while Jobs 2..5 requeue on their 1st concurrent TF — all 6 slam L4 on `raw_t27` simultaneously!
        q_setup_conn = await asyncpg.connect(_to_asyncpg_dsn(q_url))
        try:
            for exhaust_jid in shared_apply_ids[:2]:
                for _ in range(4):
                    c_pre = await _live_claim_apply_job_for_fixture(
                        q_setup_conn, job_id=exhaust_jid, worker_id="live-t27-pre"
                    )
                    tf_pre = await record_transient_failure(
                        q_sf,
                        job=c_pre,
                        reason_code="LOCK_TIMEOUT",
                        backoff_schedule_seconds=(0, 0, 0, 0),
                        settings_obj=Settings(ENVIRONMENT="testing"),
                    )
                    assert tf_pre.applied is True and tf_pre.new_state == "QUEUED"

            claimed_six: list[ClaimedJob] = []
            for idx, jid in enumerate(shared_apply_ids):
                claimed_six.append(
                    await _live_claim_apply_job_for_fixture(
                        q_setup_conn, job_id=jid, worker_id=f"live-t27-l4-w{idx}"
                    )
                )
        finally:
            await q_setup_conn.close()

        barrier = asyncio.Barrier(6)

        async def _concurrent_l4_tf(cj: ClaimedJob):
            await barrier.wait()
            return await record_transient_failure(
                q_sf,
                job=cj,
                reason_code="LOCK_TIMEOUT",
                backoff_schedule_seconds=(0, 0, 0, 0),
                settings_obj=Settings(ENVIRONMENT="testing"),
            )

        t27_outcomes = await asyncio.gather(*[_concurrent_l4_tf(cj) for cj in claimed_six])
        assert all(o.applied is True and o.lease_lost is False for o in t27_outcomes)
        assert sum(1 for o in t27_outcomes if o.new_state == "NEEDS_REVIEW") == 2
        assert sum(1 for o in t27_outcomes if o.new_state == "QUEUED") == 4

        # Verify authoritative L4 state and counters on `raw_t27` from a fresh connection
        q_verify_conn = await asyncpg.connect(_to_asyncpg_dsn(q_url))
        try:
            raw_t27_row = await q_verify_conn.fetchrow(
                "SELECT derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count "
                "FROM public.raw_events WHERE id = $1",
                raw_t27,
            )
            assert raw_t27_row["derived_state"] == "NEEDS_REVIEW"
            assert raw_t27_row["final_reason"] is None
            assert int(raw_t27_row["succeeded_jobs_count"]) == 0
            assert int(raw_t27_row["rejected_jobs_count"]) == 0
            assert int(raw_t27_row["cancelled_jobs_count"]) == 0
        finally:
            await q_verify_conn.close()

        inv = await check_slice4_invariants(q_sf)
        assert inv.all_zero is True, f"Invariant violation after T05 + T27: {inv}"
    finally:
        await app_conn.close()
        await q_eng.dispose()
        await hb_eng.dispose()
        await p_eng.dispose()


@pytest.mark.asyncio
async def test_live_slice4_mid_parse_rollback_t06_t07_and_tf_5_attempts_exhaustion_t17():
    """Live T06/T07 + T17: 5 transient failures exhaust to NEEDS_REVIEW / RETRIES_EXHAUSTED with 5 closed attempts."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)

    q_eng, q_sf = create_worker_session_factory(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    hb_eng = create_heartbeat_autocommit_engine(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    p_eng, p_sf = create_worker_session_factory(p_url, expected_role=WORKER_PARSE_ROLE_NAME, testing=True)
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))

    try:
        seed = await _live_seed_tenant_and_partners(app_conn)

        # ---------------------------------------------------------------------
        # 1. T06: Real mid-parse adapter failure BEFORE TP writes -> 0 APPLY_EVENT -> TF requeue -> clean retry
        # ---------------------------------------------------------------------
        raw_t06, job_t06 = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )

        class _FailingMidParseAdapter(BasePartnerAdapter):
            @property
            def adapter_name(self) -> str:
                return "mock_partner_a"

            @property
            def adapter_version(self) -> str:
                return "1.0.0"

            def parse(self, raw_bytes: bytes, context: AdapterParseContext) -> list[CanonicalEvent]:
                raise TransientProcessingError(
                    "Simulated T06 mid-parse abort before TP",
                    reason_code="TRANSIENT_ERROR",
                )

        rt_t06_fail = WorkerRuntime(
            worker_id="live-t06-fail",
            queue_session_factory=q_sf,
            heartbeat_autocommit_engine=hb_eng,
            parse_raw_session_factory=p_sf,
            adapter_registry=AdapterRegistry([_FailingMidParseAdapter()]),
            settings_obj=Settings(ENVIRONMENT="testing"),
            backoff_schedule_seconds=(0, 0, 0, 0),
        )
        res_t06 = await rt_t06_fail.run_worker_once()
        assert res_t06 is not None and res_t06.job_id == job_t06
        assert res_t06.outcome == "TRANSIENT_FAILURE"
        assert res_t06.transient_outcome is not None
        assert res_t06.transient_outcome.new_state == "QUEUED"
        assert res_t06.transient_outcome.failed_attempts == 1

        q_chk_t06 = await asyncpg.connect(_to_asyncpg_dsn(q_url))
        try:
            assert (
                await q_chk_t06.fetchval(
                    "SELECT COUNT(*) FROM public.processing_jobs WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                    raw_t06,
                )
                == 0
            )
            assert (
                await q_chk_t06.fetchval("SELECT derived_state FROM public.raw_events WHERE id = $1", raw_t06)
                == "RECEIVED"
            )
        finally:
            await q_chk_t06.close()

        # Re-process T06 job cleanly with normal adapter so queue is drained before T07
        rt_clean = WorkerRuntime(
            worker_id="live-t06-t07-clean",
            queue_session_factory=q_sf,
            heartbeat_autocommit_engine=hb_eng,
            parse_raw_session_factory=p_sf,
            settings_obj=Settings(ENVIRONMENT="testing"),
            backoff_schedule_seconds=(0, 0, 0, 0),
        )
        res_t06_ok = await rt_clean.run_worker_once()
        assert res_t06_ok is not None and res_t06_ok.job_id == job_t06 and res_t06_ok.outcome == "COMPLETED"

        # ---------------------------------------------------------------------
        # 2. T07: Real PostgreSQL INSERT of APPLY_EVENT inside live TP -> verify COUNT == 1 inside tx ->
        #    trigger REAL PostgreSQL SQLSTATE 57014 (statement_timeout) -> ROLLBACK -> fresh conn proves
        #    0 APPLY_EVENT rows -> separate TF -> clean re-run succeeds!
        # ---------------------------------------------------------------------
        raw_t07, job_t07 = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )
        claimed_t07 = await claim_next_job(q_sf, worker_id="live-t07-fault", lease_seconds=60)
        assert claimed_t07 is not None and claimed_t07.job_id == job_t07

        t07_in_tx_apply_count: list[int] = []

        class _MidTpRealSql57014SessionProxy:
            """Proxies a real AsyncSession to inject a real PostgreSQL 57014 timeout AFTER 1st APPLY_EVENT INSERT."""

            def __init__(self, real_session: Any) -> None:
                self._real = real_session
                self._apply_inserts = 0

            def begin(self):
                return self._real.begin()

            async def execute(self, statement: Any, params: Optional[dict[str, Any]] = None):
                res = await self._real.execute(statement, params)
                if "INSERT INTO public.processing_jobs" in str(statement):
                    self._apply_inserts += 1
                    if self._apply_inserts == 1:
                        cnt_res = await self._real.execute(
                            text(
                                "SELECT COUNT(*) FROM public.processing_jobs "
                                "WHERE raw_event_id = :rid AND job_type = 'APPLY_EVENT'"
                            ),
                            {"rid": raw_t07},
                        )
                        t07_in_tx_apply_count.append(int(cnt_res.scalar_one()))
                        # Trigger REAL PostgreSQL SQLSTATE 57014 (QueryCanceledError: statement timeout)
                        await self._real.execute(text("SET LOCAL statement_timeout = '5ms'"))
                        await self._real.execute(text("SELECT pg_catalog.pg_sleep(0.05)"))
                return res

            def __getattr__(self, name: str) -> Any:
                return getattr(self._real, name)

        @asynccontextmanager
        async def _faulty_tp_session_factory():
            async with p_sf() as real_sess:
                yield _MidTpRealSql57014SessionProxy(real_sess)

        with pytest.raises(TransientProcessingError) as t07_exc_info:
            await execute_parse_raw(
                claimed_t07,
                parse_raw_session_factory=_faulty_tp_session_factory,  # type: ignore[arg-type]
            )

        assert t07_in_tx_apply_count == [1], "Expected 1 genuinely inserted APPLY_EVENT row inside TP before 57014 fault"
        assert t07_exc_info.value.reason_code == "STATEMENT_TIMEOUT"
        dbapi_cause = t07_exc_info.value.__cause__
        orig_pg_exc = getattr(dbapi_cause, "orig", None)
        assert getattr(orig_pg_exc, "sqlstate", None) == "57014" or "57014" in str(orig_pg_exc) or "statement timeout" in str(dbapi_cause).lower()

        # Verify from a BRAND NEW independent connection that PostgreSQL rolled back ALL partial writes!
        q_fresh_t07 = await asyncpg.connect(_to_asyncpg_dsn(q_url))
        try:
            assert (
                await q_fresh_t07.fetchval(
                    "SELECT COUNT(*) FROM public.processing_jobs WHERE raw_event_id = $1 AND job_type = 'APPLY_EVENT'",
                    raw_t07,
                )
                == 0
            )
            job_t07_row = await q_fresh_t07.fetchrow(
                "SELECT state, attempt_token, terminal_at, adapter_version FROM public.processing_jobs WHERE id = $1",
                job_t07,
            )
            assert job_t07_row["state"] == "RUNNING"
            assert job_t07_row["attempt_token"] == claimed_t07.attempt_token
            assert job_t07_row["terminal_at"] is None
            assert job_t07_row["adapter_version"] is None
            att_t07_row = await q_fresh_t07.fetchrow(
                "SELECT outcome, finished_at FROM public.job_attempt_history WHERE id = $1",
                claimed_t07.attempt_id,
            )
            assert att_t07_row["outcome"] is None and att_t07_row["finished_at"] is None
            raw_t07_row = await q_fresh_t07.fetchrow(
                "SELECT derived_state, adapter_version FROM public.raw_events WHERE id = $1",
                raw_t07,
            )
            assert raw_t07_row["derived_state"] == "RECEIVED" and raw_t07_row["adapter_version"] is None
        finally:
            await q_fresh_t07.close()

        # Run TF in a SEPARATE transaction after rollback, then prove clean re-processing succeeds!
        tf_t07 = await record_transient_failure(
            q_sf,
            job=claimed_t07,
            reason_code=t07_exc_info.value.reason_code,
            backoff_schedule_seconds=(0, 0, 0, 0),
            settings_obj=Settings(ENVIRONMENT="testing"),
        )
        assert tf_t07.applied is True and tf_t07.new_state == "QUEUED" and tf_t07.failed_attempts == 1

        res_t07_ok = await rt_clean.run_worker_once()
        assert res_t07_ok is not None and res_t07_ok.job_id == job_t07 and res_t07_ok.outcome == "COMPLETED"
        assert res_t07_ok.parse_result is not None and len(res_t07_ok.parse_result.created_apply_job_ids) == 2

        # ---------------------------------------------------------------------
        # 3. T17 (LK-7): 5 consecutive transient failures exhaust to NEEDS_REVIEW / RETRIES_EXHAUSTED
        # ---------------------------------------------------------------------
        raw_id, job_id = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )

        async def _always_transient_fail(job: ClaimedJob, ev: Optional[asyncio.Event]):
            raise TransientProcessingError("Simulated transient failure", reason_code="LOCK_TIMEOUT")

        rt = WorkerRuntime(
            worker_id="live-t17-worker",
            queue_session_factory=q_sf,
            heartbeat_autocommit_engine=hb_eng,
            parse_raw_session_factory=p_sf,
            settings_obj=Settings(ENVIRONMENT="testing"),
            parse_raw_handler=_always_transient_fail,  # type: ignore[arg-type]
            backoff_schedule_seconds=(0, 0, 0, 0),
        )

        for attempt_idx in range(1, 6):
            res = await rt.run_worker_once()
            assert res is not None and res.outcome == "TRANSIENT_FAILURE"
            assert res.transient_outcome is not None
            assert res.transient_outcome.failed_attempts == attempt_idx
            if attempt_idx < 5:
                assert res.transient_outcome.new_state == "QUEUED"
            else:
                assert res.transient_outcome.new_state == "NEEDS_REVIEW"
                assert res.transient_outcome.reason_code == "RETRIES_EXHAUSTED"

        # 6th poll finds nothing claimable
        assert await rt.run_worker_once() is None

        async with q_sf() as sess:
            att_cnt = (
                await sess.execute(
                    text("SELECT COUNT(*) FROM public.job_attempt_history WHERE job_id = :jid AND outcome = 'TRANSIENT_ERROR'"),
                    {"jid": job_id},
                )
            ).scalar_one()
            assert int(att_cnt) == 5

        inv = await check_slice4_invariants(q_sf)
        assert inv.all_zero is True, f"Invariant violation after T06/T07/T17: {inv}"
    finally:
        await app_conn.close()
        await q_eng.dispose()
        await hb_eng.dispose()
        await p_eng.dispose()


@pytest.mark.asyncio
async def test_live_slice4_heartbeat_reaper_expired_lease_and_late_worker_cas_rollback_t10_t12():
    """Live HB + LK-4 + Reaper + T10/T12: Heartbeat extends, expiry blocks HB, Reaper recovers, late CAS rolls back."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)

    q_eng, q_sf = create_worker_session_factory(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    hb_eng = create_heartbeat_autocommit_engine(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    p_eng, p_sf = create_worker_session_factory(p_url, expected_role=WORKER_PARSE_ROLE_NAME, testing=True)
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))

    try:
        seed = await _live_seed_tenant_and_partners(app_conn)
        raw_id, job_id = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )

        # Claim with short 1s lease, extend once via HB, then let expire
        claimed = await claim_next_job(q_sf, worker_id="live-t10-late", lease_seconds=1)
        assert claimed is not None and claimed.job_id == job_id

        extended = await send_heartbeat_once(
            hb_eng, job_id=claimed.job_id, attempt_token=claimed.attempt_token, lease_seconds=1
        )
        assert extended is not None and extended > claimed.lease_expires_at

        await asyncio.sleep(1.25)

        # LK-4: heartbeat on expired lease returns None
        assert (
            await send_heartbeat_once(
                hb_eng, job_id=claimed.job_id, attempt_token=claimed.attempt_token, lease_seconds=1
            )
            is None
        )

        # Reaper recovers expired lease
        reaped = await run_reaper_batch(
            q_sf,
            backoff_schedule_seconds=(0, 0, 0, 0),
            settings_obj=Settings(ENVIRONMENT="testing"),
        )
        assert reaped.requeued >= 1 and job_id in reaped.job_ids

        # T10/T12: late worker with stale attempt_token MUST fail L3 CAS and rollback all APPLY_EVENT inserts!
        with pytest.raises(LeaseLostRollbackSignal):
            await execute_parse_raw(claimed, parse_raw_session_factory=p_sf)

        async with q_sf() as sess:
            apply_cnt = (
                await sess.execute(
                    text("SELECT COUNT(*) FROM public.processing_jobs WHERE raw_event_id = :rid AND job_type = 'APPLY_EVENT'"),
                    {"rid": raw_id},
                )
            ).scalar_one()
            assert int(apply_cnt) == 0

        inv = await check_slice4_invariants(q_sf)
        assert inv.all_zero is True, f"Invariant violation after T10/T12: {inv}"
    finally:
        await app_conn.close()
        await q_eng.dispose()
        await hb_eng.dispose()
        await p_eng.dispose()


@pytest.mark.asyncio
async def test_live_slice4_releaser_sweeper_i5_repair_and_invariants_zero():
    """Live Releaser (fn_filter_existing_order_keys, WR-2), Sweeper (WAITING_TIMEOUT + I5 repair) & invariants."""
    app_url = require_test_app_database_url()
    q_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    p_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    a_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)
    admin_url = require_test_bootstrap_admin_database_url()

    q_eng, q_sf = create_worker_session_factory(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    hb_eng = create_heartbeat_autocommit_engine(q_url, expected_role=WORKER_QUEUE_ROLE_NAME, testing=True)
    p_eng, p_sf = create_worker_session_factory(p_url, expected_role=WORKER_PARSE_ROLE_NAME, testing=True)
    app_conn = await asyncpg.connect(_to_asyncpg_dsn(app_url))
    apply_conn = await asyncpg.connect(_to_asyncpg_dsn(a_url))
    admin_conn = await asyncpg.connect(_to_asyncpg_dsn(admin_url))

    try:
        seed = await _live_seed_tenant_and_partners(app_conn)
        raw_id, _ = await _live_insert_t1_raw_and_parse_job(
            app_conn,
            tenant_id=seed["tenant_id"],
            source_id=seed["partner_a_id"],
            integration_id=seed["integration_a_id"],
            payload_bytes=_sample_partner_a_batch_bytes(),
        )
        rt = WorkerRuntime(
            worker_id="live-maint-parse",
            queue_session_factory=q_sf,
            heartbeat_autocommit_engine=hb_eng,
            parse_raw_session_factory=p_sf,
            settings_obj=Settings(ENVIRONMENT="testing"),
        )
        parsed = await rt.run_worker_once()
        assert parsed is not None and parsed.parse_result is not None
        j_rel_id, j_sweep_id = parsed.parse_result.created_apply_job_ids

        # Transition both APPLY_EVENT jobs to RUNNING via real `ordura_worker_queue` SQL (respecting S4-D2)
        # and then into WAITING_FOR_ORDER via real `ordura_worker_apply` (ZERO trigger/RLS bypasses)
        q_fix_conn = await asyncpg.connect(_to_asyncpg_dsn(q_url))
        try:
            c_rel = await _live_claim_apply_job_for_fixture(
                q_fix_conn, job_id=j_rel_id, worker_id="live-maint-a1"
            )
            c_sw = await _live_claim_apply_job_for_fixture(
                q_fix_conn, job_id=j_sweep_id, worker_id="live-maint-a2"
            )
        finally:
            await q_fix_conn.close()

        async with apply_conn.transaction():
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(seed["tenant_id"])
            )
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(c_rel.attempt_token)
            )
            await apply_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'WAITING_FOR_ORDER', expires_at = pg_catalog.clock_timestamp() + interval '1 hour',
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'ORDER_NOT_FOUND', reason_code = 'ORDER_NOT_FOUND'
                WHERE id = $1
                """,
                c_rel.job_id,
            )
            await apply_conn.execute(
                "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'WAITING' WHERE id = $1",
                c_rel.attempt_id,
            )

        async with apply_conn.transaction():
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(seed["tenant_id"])
            )
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(c_sw.attempt_token)
            )
            await apply_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'WAITING_FOR_ORDER', expires_at = pg_catalog.clock_timestamp() + interval '100 milliseconds',
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'ORDER_NOT_FOUND', reason_code = 'ORDER_NOT_FOUND'
                WHERE id = $1
                """,
                c_sw.job_id,
            )
            await apply_conn.execute(
                "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'WAITING' WHERE id = $1",
                c_sw.attempt_id,
            )

        # Before order exists -> Releaser releases 0
        rel_before = await run_releaser_batch(q_sf)
        assert rel_before.released == 0

        # Wait past j_sweep_id expires_at -> Sweeper marks it NEEDS_REVIEW / WAITING_TIMEOUT
        await asyncio.sleep(0.2)
        sw1 = await run_sweeper_batch(q_sf)
        assert sw1.timed_out_waiting >= 1 and j_sweep_id in sw1.timed_out_job_ids

        # Insert order PA-ORD-1001 via T2 gateway -> Releaser releases j_rel_id once (release_count=1)
        now_utc = datetime.now(timezone.utc)
        async with apply_conn.transaction():
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(seed["tenant_id"])
            )
            await apply_conn.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, 'PA-ORD-1001', $5, 'NEW', 'placed', $5, $5, 'SAR', 45.000,
                    $6, false, $7::jsonb, $8, 'EXTERNAL_EVENT_ID', $8, 1, NULL, NULL
                )
                """,
                seed["tenant_id"],
                seed["branch_id"],
                seed["partner_a_id"],
                seed["integration_a_id"],
                now_utc,
                hashlib.sha256(f"live-rel-{seed['tag']}".encode()).hexdigest(),
                json.dumps([{"line_no": 1, "item_name": "Item", "unit_price": "45.000", "quantity": 1, "line_total": "45.000"}]),
                f"ev-live-rel-{seed['tag']}",
            )

        rel_after = await run_releaser_batch(q_sf)
        assert rel_after.released >= 1 and j_rel_id in rel_after.job_ids

        # WR-2 Verification Part A: explicit DB check of release_count = 1 & 2nd Releaser call releases 0
        q_wr2_conn = await asyncpg.connect(_to_asyncpg_dsn(q_url))
        try:
            rel_row = await q_wr2_conn.fetchrow(
                "SELECT state, release_count, released_at, expires_at FROM public.processing_jobs WHERE id = $1",
                j_rel_id,
            )
            assert rel_row["state"] == "QUEUED"
            assert int(rel_row["release_count"]) == 1
            assert rel_row["released_at"] is not None
            assert rel_row["expires_at"] is None

            rel_second_noop = await run_releaser_batch(q_sf)
            assert rel_second_noop.released == 0 and j_rel_id not in rel_second_noop.job_ids

            # WR-2 Verification Part B: legally transition j_rel_id (with release_count = 1) back to
            # WAITING_FOR_ORDER (ZERO trigger/RLS bypasses!) while order PA-ORD-1001 exists ->
            # Releaser MUST NOT release it a second time!
            c_rel_again = await _live_claim_apply_job_for_fixture(
                q_wr2_conn, job_id=j_rel_id, worker_id="live-maint-wr2"
            )
            async with apply_conn.transaction():
                await apply_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(seed["tenant_id"]),
                )
                await apply_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)",
                    str(c_rel_again.attempt_token),
                )
                await apply_conn.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'WAITING_FOR_ORDER',
                        expires_at = pg_catalog.clock_timestamp() + interval '1 hour',
                        attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                        last_outcome = 'ORDER_NOT_FOUND', reason_code = 'ORDER_NOT_FOUND'
                    WHERE id = $1 AND attempt_token = $2
                    """,
                    c_rel_again.job_id,
                    c_rel_again.attempt_token,
                )
                await apply_conn.execute(
                    "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'WAITING' WHERE id = $1",
                    c_rel_again.attempt_id,
                )

            rel_blocked_wr2 = await run_releaser_batch(q_sf)
            assert rel_blocked_wr2.released == 0 and j_rel_id not in rel_blocked_wr2.job_ids
            wr2_row = await q_wr2_conn.fetchrow(
                "SELECT state, release_count FROM public.processing_jobs WHERE id = $1",
                j_rel_id,
            )
            assert wr2_row["state"] == "WAITING_FOR_ORDER"
            assert int(wr2_row["release_count"]) == 1
        finally:
            await q_wr2_conn.close()

        # Introduce deliberate I5 drift on raw_id -> verify check_slice4_invariants detects it & Sweeper repairs it!
        await admin_conn.execute(
            "UPDATE public.raw_events SET derived_state = 'RECEIVED' WHERE id = $1",
            raw_id,
        )
        inv_drifted = await check_slice4_invariants(q_sf)
        assert inv_drifted.i5_derived_state_drift_count >= 1

        sw2 = await run_sweeper_batch(q_sf)
        assert sw2.i5_repaired_raw_events >= 1 and raw_id in sw2.i5_repaired_raw_event_ids

        inv_final = await check_slice4_invariants(q_sf)
        assert inv_final.all_zero is True, f"Final invariant violation: {inv_final}"
    finally:
        await app_conn.close()
        await apply_conn.close()
        await admin_conn.close()
        await q_eng.dispose()
        await hb_eng.dispose()
        await p_eng.dispose()
