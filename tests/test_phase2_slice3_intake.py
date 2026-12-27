"""
ORDURA Phase 2 — Slice 3 Tests: Intake API, Pre-Auth, Readiness Gate, Rate Limiter,
T1 / T1r, IDM-5, Scoped Receipts, Mock Senders & Seed Guards.

Structure:
- Part A (15 `@pytest.mark.structural` Offline Unit & AST Tests):
  100% Offline, ZERO database connections, ZERO DSN env vars required.
  Uses explicit in-memory test doubles for DB sessions where service-layer transaction
  orchestration is unit-tested; these Offline tests explicitly do NOT claim to prove
  live PostgreSQL RLS, triggers, or concurrent transaction locking (which belong to Part B).
- Part B (7 Live Integration Tests `test_live_slice3_*`):
  Registered in `PER_TEST_REQUIRED_DSNS` (`tests/conftest.py`) requiring `APP_DATABASE_URL`
  (`ordura_app` on isolated `127.0.0.1:15432 / ordura_test`). NEVER executed during Stage 3-A.
"""

from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any, Callable, Optional
import uuid

import httpx
from httpx import ASGITransport
from pydantic import ValidationError
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.api.v1.ingest import _extract_raw_request_target, get_intake_service
from backend.app.core.config import Settings
from backend.app.core.database import create_role_async_engine
from backend.app.core.exceptions import (
    ConfigurationError,
    IntakeAuthError,
    RateLimitExceededError,
    SourceConfigNotReadyError,
    TransientProcessingError,
)
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    set_config_param,
    set_platform_admin_context,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.main import app
from backend.app.services.intake_service import (
    ALLOWED_FILTERED_HEADERS,
    DEV_AUTH_PROTOCOL_VERSION,
    HEADER_DELIVERY_ID,
    HEADER_DEV_SENDER,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    DevMockSenderBinding,
    IntakeService,
    NonEmptyGetBodyError,
    PayloadTooLargeError,
    ProcessLocalRateLimiter,
    ReceiptResponse,
    UnsupportedMediaTypeError,
    build_dev_auth_signing_input,
    check_json_nesting_depth,
    compute_dev_auth_signature,
    compute_signature_fingerprint,
    encode_length_prefixed_parts,
    load_dev_mock_credentials,
    parse_and_filter_request_headers,
    validate_json_content_type,
    validate_raw_json_payload,
    verify_dev_mock_request,
    verify_production_request,
)
from scripts import mock_partner_a_sender as sender_a
from scripts import mock_partner_b_sender as sender_b
from scripts import seed_phase2_mvp_fixtures as seed_mod

REPO_ROOT = Path(__file__).resolve().parent.parent
INTAKE_SERVICE_PATH = REPO_ROOT / "backend" / "app" / "services" / "intake_service.py"
INGEST_API_PATH = REPO_ROOT / "backend" / "app" / "api" / "v1" / "ingest.py"

FIXED_NOW_EPOCH: int = 1765110000
TENANT_ALPHA_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
TENANT_BETA_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
SOURCE_A_ID = uuid.UUID("33333333-3333-4333-8333-333333333333")
SOURCE_B_ID = uuid.UUID("44444444-4444-4444-8444-444444444444")
INT_ALPHA_A_ID = uuid.UUID("55555555-5555-4555-8555-555555555555")
INT_ALPHA_B_ID = uuid.UUID("66666666-6666-4666-8666-666666666666")
INT_BETA_A_ID = uuid.UUID("77777777-7777-4777-8777-777777777777")

SECRET_ALPHA_A = "synthetic-test-secret-alpha-a-not-real-001"
SECRET_ALPHA_B = "synthetic-test-secret-alpha-b-not-real-002"
SECRET_BETA_A = "synthetic-test-secret-beta-a-not-real-003"


def _make_test_settings(
    *,
    environment: str = "testing",
    allow_mock_auth: bool = True,
    creds_json: Optional[str] = None,
    rate_limit_enabled: bool = True,
    rate_limit_max: int = 120,
    rate_limit_window: int = 60,
    max_payload_bytes: int = 262144,
    max_json_depth: int = 64,
    skew_window: int = 300,
) -> Settings:
    if creds_json is None:
        creds_json = json.dumps(
            {
                "dev-sender-alpha-a": {
                    "tenant_id": str(TENANT_ALPHA_ID),
                    "integration_id": str(INT_ALPHA_A_ID),
                    "source_code": "mock_partner_a",
                    "dev_secret": SECRET_ALPHA_A,
                },
                "dev-sender-alpha-b": {
                    "tenant_id": str(TENANT_ALPHA_ID),
                    "integration_id": str(INT_ALPHA_B_ID),
                    "source_code": "mock_partner_b",
                    "dev_secret": SECRET_ALPHA_B,
                },
                "dev-sender-beta-a": {
                    "tenant_id": str(TENANT_BETA_ID),
                    "integration_id": str(INT_BETA_A_ID),
                    "source_code": "mock_partner_a",
                    "dev_secret": SECRET_BETA_A,
                },
            }
        )
    prod_overrides: dict[str, Any] = {}
    if environment == "production":
        prod_overrides = {
            "DEBUG": False,
            "SECRET_KEY": "SyntheticProdAppKey!9f8e7d6c5b4a3210fedcba987654",
            "JWT_SECRET_KEY": "SyntheticProdJwtKey!1a2b3c4d5e6f7890abcdef123456",
            "PARTNER_KEY_PEPPER_V1": "SyntheticProdPepKey!0192837465abcfed0987654321ab",
            "CORS_ORIGINS": ["https://app.ordura.example"],
        }
    return Settings(
        _env_file=None,
        ENVIRONMENT=environment,
        ALLOW_DEV_MOCK_PARTNER_AUTH=allow_mock_auth,
        DEV_MOCK_PARTNER_CREDENTIALS_JSON=creds_json,
        INTAKE_RATE_LIMIT_ENABLED=rate_limit_enabled,
        INTAKE_RATE_LIMIT_MAX_REQUESTS=rate_limit_max,
        INTAKE_RATE_LIMIT_WINDOW_SECONDS=rate_limit_window,
        INTAKE_MAX_PAYLOAD_BYTES=max_payload_bytes,
        INTAKE_MAX_JSON_DEPTH=max_json_depth,
        INTAKE_TIMESTAMP_SKEW_WINDOW_SECONDS=skew_window,
        **prod_overrides,
    )


def _signed_headers_list(
    *,
    sender_id: str = "dev-sender-alpha-a",
    dev_secret: str = SECRET_ALPHA_A,
    method: str = "POST",
    request_target: str = "/api/v1/ingest/mock_partner_a",
    timestamp: int = FIXED_NOW_EPOCH,
    delivery_id: str = "deliv-0001",
    raw_body: bytes = b'{"ok":true}',
    content_type: Optional[str] = "application/json",
    extra: Optional[list[tuple[bytes, bytes]]] = None,
) -> list[tuple[bytes, bytes]]:
    sig = compute_dev_auth_signature(
        dev_secret=dev_secret,
        sender_id=sender_id,
        method=method,
        request_target=request_target,
        timestamp=timestamp,
        delivery_id=delivery_id,
        raw_body=raw_body,
    )
    headers: list[tuple[bytes, bytes]] = [
        (HEADER_DEV_SENDER.encode(), sender_id.encode()),
        (HEADER_TIMESTAMP.encode(), str(timestamp).encode()),
        (HEADER_DELIVERY_ID.encode(), delivery_id.encode()),
        (HEADER_SIGNATURE.encode(), sig.encode()),
    ]
    if content_type is not None:
        headers.append((b"content-type", content_type.encode()))
    if extra:
        headers.extend(extra)
    return headers


# -----------------------------------------------------------------------------
# Offline Fake Async Session Infrastructure (Strictly Unit Test Doubles — NO DB)
# -----------------------------------------------------------------------------


class _FakeResult:
    def __init__(self, row: Optional[dict[str, Any]] = None) -> None:
        self._row = row

    def mappings(self) -> "_FakeResult":
        return self

    def one(self) -> dict[str, Any]:
        if self._row is None:
            raise AssertionError("Expected one row, got None.")
        return self._row

    def one_or_none(self) -> Optional[dict[str, Any]]:
        return self._row


class _FakeTransactionCtx:
    def __init__(self, session: "_FakeAsyncSession") -> None:
        self._session = session

    async def __aenter__(self) -> "_FakeTransactionCtx":
        self._session.in_tx = True
        self._session.events.append("BEGIN")
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self._session.in_tx = False
        if exc_type is not None:
            self._session.rolled_back = True
            self._session.events.append("ROLLBACK")
        else:
            self._session.committed = True
            self._session.events.append("COMMIT")
        return False


class _FakeAsyncSession:
    def __init__(
        self,
        *,
        session_id: int,
        handler: Callable[[str, dict[str, Any], "_FakeAsyncSession"], _FakeResult],
    ) -> None:
        self.session_id = session_id
        self._handler = handler
        self.in_tx = False
        self.closed = False
        self.committed = False
        self.rolled_back = False
        self.read_only = False
        self.tenant_ctx: Optional[str] = None
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.events: list[str] = []

    async def __aenter__(self) -> "_FakeAsyncSession":
        self.events.append("OPEN")
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.closed = True
        self.events.append("CLOSE")
        return False

    def begin(self) -> _FakeTransactionCtx:
        return _FakeTransactionCtx(self)

    async def execute(self, stmt: Any, params: Optional[dict[str, Any]] = None) -> _FakeResult:
        sql = str(stmt)
        bound = dict(params) if params is not None else {}
        self.executed.append((sql, bound))

        if "SET TRANSACTION READ ONLY" in sql:
            self.read_only = True
            return _FakeResult()
        if "FROM pg_catalog.pg_roles" in sql:
            return _FakeResult(
                {
                    "session_role": "ordura_app",
                    "current_role": "ordura_app",
                    "session_rolsuper": False,
                    "session_rolbypassrls": False,
                    "current_rolsuper": False,
                    "current_rolbypassrls": False,
                }
            )
        if "pg_catalog.set_config" in sql:
            if bound.get("name") == "ordura.current_tenant_id":
                self.tenant_ctx = str(bound.get("val"))
            return _FakeResult({"set_config": bound.get("val")})

        return self._handler(sql, bound, self)


class _FakeSessionFactory:
    def __init__(
        self,
        handler: Callable[[str, dict[str, Any], _FakeAsyncSession], _FakeResult],
    ) -> None:
        self._handler = handler
        self.sessions: list[_FakeAsyncSession] = []

    def __call__(self) -> _FakeAsyncSession:
        sess = _FakeAsyncSession(session_id=len(self.sessions) + 1, handler=self._handler)
        self.sessions.append(sess)
        return sess


# =============================================================================
# PART A — OFFLINE UNIT, SECURITY & AST TESTS (15 Tests covering all 27 §12 items)
# =============================================================================


@pytest.mark.structural
def test_slice3_hmac_canonicalization_length_prefix_and_signature_verification():
    """
    Covers §12 items #1, #2, #3, #4, #5, #9:
    - Length-prefixed encoding prevents boundary collisions.
    - Protocol version `ORDURA-DEV-AUTH-v1`, lowercase 64-hex HMAC-SHA256.
    - Binds sender_id, HTTP method, exact request target, timestamp (±300s),
      delivery_id, source_code path parameter, and exact raw body bytes.
    - Body-supplied `tenant_id`/`integration_id`/`source_id`/`branch_id` are ignored.
    """
    # Length-prefixed encoding unambiguously separates embedded newlines/colons
    enc_1 = encode_length_prefixed_parts((b"a\nb", b"c"))
    enc_2 = encode_length_prefixed_parts((b"a", b"b\nc"))
    assert enc_1 != enc_2
    assert enc_1 == b"3:a\nb\n1:c\n"

    signing_input = build_dev_auth_signing_input(
        sender_id="dev-sender-alpha-a",
        method="post",
        request_target="/api/v1/ingest/mock_partner_a",
        timestamp=FIXED_NOW_EPOCH,
        delivery_id="deliv-101",
        raw_body=b'{"x":1}',
    )
    assert signing_input.startswith(f"{len(DEV_AUTH_PROTOCOL_VERSION)}:{DEV_AUTH_PROTOCOL_VERSION}\n".encode())

    cfg = _make_test_settings()
    spoofed_body = json.dumps(
        {
            "tenant_id": str(TENANT_BETA_ID),
            "integration_id": str(INT_BETA_A_ID),
            "source_id": str(SOURCE_B_ID),
            "branch_id": str(uuid.uuid4()),
            "order_ref": "ORD-1",
        }
    ).encode("utf-8")

    hdrs = _signed_headers_list(raw_body=spoofed_body, delivery_id="deliv-101")
    binding, deliv_id, _ = verify_dev_mock_request(
        settings_obj=cfg,
        method="POST",
        request_target="/api/v1/ingest/mock_partner_a",
        raw_headers=hdrs,
        raw_body=spoofed_body,
        expected_source_code="mock_partner_a",
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    # Trusted identity comes ONLY from credential binding, NEVER from request body
    assert binding.tenant_id == TENANT_ALPHA_ID
    assert binding.integration_id == INT_ALPHA_A_ID
    assert binding.source_code == "mock_partner_a"
    assert deliv_id == "deliv-101"

    # Method binding: POST signature rejected if replayed as GET
    with pytest.raises(IntakeAuthError):
        verify_dev_mock_request(
            settings_obj=cfg,
            method="GET",
            request_target="/api/v1/ingest/mock_partner_a",
            raw_headers=hdrs,
            raw_body=spoofed_body,
            now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
        )

    # Path binding: signature for /mock_partner_a rejected on different target
    with pytest.raises(IntakeAuthError):
        verify_dev_mock_request(
            settings_obj=cfg,
            method="POST",
            request_target="/api/v1/ingest/mock_partner_a?extra=1",
            raw_headers=hdrs,
            raw_body=spoofed_body,
            expected_source_code="mock_partner_a",
            now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
        )

    # Source code binding: sender bound to mock_partner_a rejected on mock_partner_b
    hdrs_wrong_source = _signed_headers_list(
        request_target="/api/v1/ingest/mock_partner_b",
        raw_body=spoofed_body,
    )
    with pytest.raises(IntakeAuthError):
        verify_dev_mock_request(
            settings_obj=cfg,
            method="POST",
            request_target="/api/v1/ingest/mock_partner_b",
            raw_headers=hdrs_wrong_source,
            raw_body=spoofed_body,
            expected_source_code="mock_partner_b",
            now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
        )

    # Timestamp window: ±300 accepted, ±301 rejected
    for delta, should_pass in ((300, True), (-300, True), (301, False), (-301, False)):
        ts_hdrs = _signed_headers_list(timestamp=FIXED_NOW_EPOCH + delta, raw_body=b"{}")
        if should_pass:
            verify_dev_mock_request(
                settings_obj=cfg,
                method="POST",
                request_target="/api/v1/ingest/mock_partner_a",
                raw_headers=ts_hdrs,
                raw_body=b"{}",
                expected_source_code="mock_partner_a",
                now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
            )
        else:
            with pytest.raises(IntakeAuthError):
                verify_dev_mock_request(
                    settings_obj=cfg,
                    method="POST",
                    request_target="/api/v1/ingest/mock_partner_a",
                    raw_headers=ts_hdrs,
                    raw_body=b"{}",
                    expected_source_code="mock_partner_a",
                    now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
                )

    # Uppercase signature rejected (strict lowercase 64-hex required)
    upper_hdrs = [
        (k, v.upper() if k == HEADER_SIGNATURE.encode() else v) for k, v in hdrs
    ]
    with pytest.raises(IntakeAuthError):
        verify_dev_mock_request(
            settings_obj=cfg,
            method="POST",
            request_target="/api/v1/ingest/mock_partner_a",
            raw_headers=upper_hdrs,
            raw_body=spoofed_body,
            expected_source_code="mock_partner_a",
            now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
        )

    # Missing delivery_id or unknown sender_id rejected
    no_deliv = [(k, v) for k, v in hdrs if k != HEADER_DELIVERY_ID.encode()]
    with pytest.raises(IntakeAuthError):
        verify_dev_mock_request(
            settings_obj=cfg,
            method="POST",
            request_target="/api/v1/ingest/mock_partner_a",
            raw_headers=no_deliv,
            raw_body=spoofed_body,
            expected_source_code="mock_partner_a",
            now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
        )

    unknown_sender_hdrs = _signed_headers_list(sender_id="unknown-sender", raw_body=b"{}")
    with pytest.raises(IntakeAuthError):
        verify_dev_mock_request(
            settings_obj=cfg,
            method="POST",
            request_target="/api/v1/ingest/mock_partner_a",
            raw_headers=unknown_sender_hdrs,
            raw_body=b"{}",
            expected_source_code="mock_partner_a",
            now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
        )


@pytest.mark.structural
def test_slice3_idm5_fingerprint_separation_from_hmac_and_timestamp():
    """
    Covers §12 items #6 and #7:
    - Same `(tenant_id, integration_id, source_id, delivery_id, raw_body)` yields the
      exact same 64-char lowercase hex `signature_fingerprint` even when retried later
      with a brand new timestamp and newly computed valid HMAC signature.
    - Changing raw bytes (or delivery_id / integration_id) changes the fingerprint.
    - HMAC signature NEVER equals `signature_fingerprint`.
    """
    body_1 = b'{"event":"order","amount":"42.500"}'
    body_2 = b'{"event":"order","amount":"42.501"}'

    hmac_t1 = compute_dev_auth_signature(
        dev_secret=SECRET_ALPHA_A,
        sender_id="dev-sender-alpha-a",
        method="POST",
        request_target="/api/v1/ingest/mock_partner_a",
        timestamp=FIXED_NOW_EPOCH,
        delivery_id="deliv-retry-001",
        raw_body=body_1,
    )
    hmac_t2 = compute_dev_auth_signature(
        dev_secret=SECRET_ALPHA_A,
        sender_id="dev-sender-alpha-a",
        method="POST",
        request_target="/api/v1/ingest/mock_partner_a",
        timestamp=FIXED_NOW_EPOCH + 120,
        delivery_id="deliv-retry-001",
        raw_body=body_1,
    )
    assert hmac_t1 != hmac_t2

    fp_1 = compute_signature_fingerprint(
        tenant_id=TENANT_ALPHA_ID,
        integration_id=INT_ALPHA_A_ID,
        source_id=SOURCE_A_ID,
        delivery_id="deliv-retry-001",
        raw_body=body_1,
    )
    fp_1_again = compute_signature_fingerprint(
        tenant_id=TENANT_ALPHA_ID,
        integration_id=INT_ALPHA_A_ID,
        source_id=SOURCE_A_ID,
        delivery_id="deliv-retry-001",
        raw_body=body_1,
    )
    assert fp_1 == fp_1_again
    assert len(fp_1) == 64
    assert fp_1 == fp_1.lower()
    assert fp_1 != hmac_t1
    assert fp_1 != hmac_t2

    # Different raw bytes -> distinct fingerprint
    fp_diff_body = compute_signature_fingerprint(
        tenant_id=TENANT_ALPHA_ID,
        integration_id=INT_ALPHA_A_ID,
        source_id=SOURCE_A_ID,
        delivery_id="deliv-retry-001",
        raw_body=body_2,
    )
    assert fp_diff_body != fp_1

    # Different delivery_id -> distinct fingerprint
    fp_diff_deliv = compute_signature_fingerprint(
        tenant_id=TENANT_ALPHA_ID,
        integration_id=INT_ALPHA_A_ID,
        source_id=SOURCE_A_ID,
        delivery_id="deliv-retry-002",
        raw_body=body_1,
    )
    assert fp_diff_deliv != fp_1

    # Different integration_id -> distinct fingerprint
    fp_diff_int = compute_signature_fingerprint(
        tenant_id=TENANT_BETA_ID,
        integration_id=INT_BETA_A_ID,
        source_id=SOURCE_A_ID,
        delivery_id="deliv-retry-001",
        raw_body=body_1,
    )
    assert fp_diff_int != fp_1


@pytest.mark.structural
def test_slice3_dev_auth_production_fail_closed_and_disabled_guard():
    """
    Covers §12 item #8:
    - Production rejects enabling or configuring dev mock credentials at Settings startup.
    - Even a valid `production` Settings object (with mock auth disabled) fails closed in
      `load_dev_mock_credentials()` without fallback.
    - Disabled mock auth in `testing` fails closed.
    - Secrets never appear in `repr(DevMockSenderBinding)` or raised exception text.
    """
    # Production with ALLOW_DEV_MOCK_PARTNER_AUTH=True fails at Settings construction
    with pytest.raises(ConfigurationError):
        _make_test_settings(environment="production", allow_mock_auth=True, creds_json="")

    # Production with clean disabled config still fails closed in credential loader
    prod_cfg = _make_test_settings(environment="production", allow_mock_auth=False, creds_json="")
    with pytest.raises(IntakeAuthError):
        load_dev_mock_credentials(prod_cfg)

    # Testing with mock auth disabled fails closed
    disabled_cfg = _make_test_settings(environment="testing", allow_mock_auth=False)
    with pytest.raises(IntakeAuthError) as exc_info:
        load_dev_mock_credentials(disabled_cfg)
    assert SECRET_ALPHA_A not in str(exc_info.value)

    # Malformed credentials JSON fails closed without leaking secret
    bad_cfg = _make_test_settings(creds_json=f'{{"broken": "{SECRET_ALPHA_A}"')
    with pytest.raises(IntakeAuthError) as bad_exc:
        load_dev_mock_credentials(bad_cfg)
    assert SECRET_ALPHA_A not in str(bad_exc.value)

    # Binding repr redacts secret
    binding = DevMockSenderBinding(
        sender_id="dev-sender-alpha-a",
        tenant_id=TENANT_ALPHA_ID,
        integration_id=INT_ALPHA_A_ID,
        source_code="mock_partner_a",
        dev_secret=SECRET_ALPHA_A,
    )
    assert SECRET_ALPHA_A not in repr(binding)
    assert "***REDACTED***" in repr(binding)

    # OD-07 signs scoped receipt reads with the empty body and GET in the frame.
    receipt_path = "/api/v1/ingest/events/11111111-1111-1111-1111-111111111111"
    timestamp = b"1766570000"
    key = b"\xa5" * 32
    key_id = b"example-wassali"
    delivery = b"receipt-check"
    frame = encode_length_prefixed_parts((
        b"ORDURA-WEBHOOK-v1", key_id, b"GET", receipt_path.encode(), timestamp, delivery, b"",
    ))
    cfg = prod_cfg.model_copy(update={
        "INTAKE_PRODUCTION_KEYS_JSON": json.dumps({key_id.decode(): {
            "secret": key.hex(), "tenant_id": str(TENANT_ALPHA_ID),
            "integration_id": str(INT_ALPHA_A_ID), "source_code": "mock_partner_a",
        }}),
    })
    arguments = {
        "settings_obj": cfg, "method": "GET", "request_target": receipt_path, "raw_body": b"",
        "expected_source_code": None, "now_epoch_fn": lambda: int(timestamp),
        "raw_headers": [
            (b"x-ordura-key-id", key_id), (b"x-ordura-timestamp", timestamp),
            (b"x-ordura-delivery-id", delivery),
            (b"x-ordura-signature", hmac.new(key, frame, hashlib.sha256).hexdigest().encode()),
        ],
    }
    verified, _, stored = verify_production_request(**arguments)
    assert verified.tenant_id == TENANT_ALPHA_ID
    assert verified.integration_id == INT_ALPHA_A_ID
    assert "x-ordura-key-id" not in stored
    with pytest.raises(IntakeAuthError):
        verify_production_request(**(arguments | {"request_target": receipt_path + "?other=true"}))
    with pytest.raises(IntakeAuthError):
        verify_production_request(**(arguments | {"raw_body": b"{}"}))


@pytest.mark.structural
def test_slice3_header_allowlist_filtering_and_duplicate_security_headers():
    """
    Covers §12 items #10 and #11:
    - Exact 6-key `ALLOWED_FILTERED_HEADERS` Allowlist with lowercase normalization.
    - Sensitive & unapproved headers (`x-ordura-signature`, `x-ordura-dev-sender`,
      `authorization`, `cookie`, `set-cookie`, `x-api-key`, `x-custom-pii`) NEVER persisted.
    - Duplicate security-critical headers fail closed with `IntakeAuthError`.
    """
    assert ALLOWED_FILTERED_HEADERS == frozenset(
        {
            "content-type",
            "content-length",
            "user-agent",
            "x-request-id",
            "x-ordura-delivery-id",
            "x-ordura-timestamp",
        }
    )

    raw_hdrs = [
        (b"Content-Type", b"application/json; charset=utf-8"),
        (b"Content-Length", b"12"),
        (b"User-Agent", b"synthetic-sender/1.0"),
        (b"X-Request-Id", b"req-999"),
        (b"X-Ordura-Delivery-Id", b"deliv-999"),
        (b"X-Ordura-Timestamp", str(FIXED_NOW_EPOCH).encode()),
        (b"X-Ordura-Dev-Sender", b"dev-sender-alpha-a"),
        (b"X-Ordura-Signature", b"a" * 64),
        (b"Authorization", b"Bearer super-secret-jwt"),
        (b"Cookie", b"session=secret-cookie-val"),
        (b"Set-Cookie", b"sid=secret-set-cookie"),
        (b"X-Api-Key", b"partner-api-key-secret"),
        (b"X-Customer-Phone", b"+966500000000"),
    ]
    auth_hdrs, filtered = parse_and_filter_request_headers(raw_hdrs)

    assert set(auth_hdrs.keys()) == {
        HEADER_DEV_SENDER,
        HEADER_TIMESTAMP,
        HEADER_DELIVERY_ID,
        HEADER_SIGNATURE,
    }
    assert set(filtered.keys()) == ALLOWED_FILTERED_HEADERS
    assert filtered["content-type"] == "application/json; charset=utf-8"
    assert filtered["x-request-id"] == "req-999"

    serialized = json.dumps(filtered)
    for forbidden_marker in (
        "x-ordura-signature",
        "x-ordura-dev-sender",
        "authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-customer-phone",
        "super-secret-jwt",
        "secret-cookie-val",
        "partner-api-key-secret",
        "dev-sender-alpha-a",
        "a" * 64,
    ):
        assert forbidden_marker not in serialized.lower()

    # Duplicate security-critical headers MUST fail closed
    for dup_name in (
        b"X-Ordura-Signature",
        b"X-Ordura-Dev-Sender",
        b"X-Ordura-Timestamp",
        b"X-Ordura-Delivery-Id",
        b"Content-Type",
        b"Content-Length",
        b"Authorization",
        b"Cookie",
    ):
        with pytest.raises(IntakeAuthError):
            parse_and_filter_request_headers(raw_hdrs + [(dup_name, b"duplicate-val")])

    # Control characters / oversized security header values fail closed
    with pytest.raises(IntakeAuthError):
        parse_and_filter_request_headers([(b"X-Ordura-Delivery-Id", b"bad\r\ninjection")])
    with pytest.raises(IntakeAuthError):
        parse_and_filter_request_headers([(b"X-Ordura-Signature", b"a" * 2000)])


@pytest.mark.structural
def test_slice3_payload_size_content_type_utf8_json_and_depth_64_vs_65():
    """
    Covers §12 items #12, #13, #14, #15:
    - Content-Type `application/json` (with/without charset) accepted; others rejected (415).
    - Strict UTF-8 validation.
    - JSON syntax + non-finite constant (`NaN`, `Infinity`) rejection.
    - Incremental depth scanner accepts exact depth 64 and rejects depth 65 (and depth 5000
      without RecursionError), ignoring brackets inside quoted strings.
    """
    # Content-Type checks
    validate_json_content_type("application/json")
    validate_json_content_type("application/json; charset=utf-8")
    validate_json_content_type("APPLICATION/JSON ; charset=UTF-8")
    for bad_ct in (None, "", "text/plain", "application/xml", "multipart/form-data"):
        with pytest.raises(UnsupportedMediaTypeError):
            validate_json_content_type(bad_ct)

    # Strict UTF-8 & malformed JSON
    assert validate_raw_json_payload(b'{"a": 1}') == (True, None)
    assert validate_raw_json_payload(b"") == (False, "MALFORMED_JSON")
    assert validate_raw_json_payload(b"\xff\xfe\x00") == (False, "MALFORMED_JSON")
    assert validate_raw_json_payload(b'{"unclosed": [1, 2') == (False, "MALFORMED_JSON")
    assert validate_raw_json_payload(b'{"x": NaN}') == (False, "MALFORMED_JSON")
    assert validate_raw_json_payload(b'{"x": Infinity}') == (False, "MALFORMED_JSON")

    # Depth 64 accepted, Depth 65 rejected (both arrays and objects)
    depth_64_arr = (b"[" * 64) + b"1" + (b"]" * 64)
    depth_65_arr = (b"[" * 65) + b"1" + (b"]" * 65)
    assert validate_raw_json_payload(depth_64_arr, max_depth=64) == (True, None)
    assert validate_raw_json_payload(depth_65_arr, max_depth=64) == (False, "MALFORMED_JSON")

    depth_64_obj = (b'{"a":' * 64) + b"1" + (b"}" * 64)
    depth_65_obj = (b'{"a":' * 65) + b"1" + (b"}" * 65)
    assert validate_raw_json_payload(depth_64_obj, max_depth=64) == (True, None)
    assert validate_raw_json_payload(depth_65_obj, max_depth=64) == (False, "MALFORMED_JSON")

    # Brackets inside strings do NOT count toward nesting depth
    string_brackets = json.dumps({"note": "[" * 100 + '"{{\\"' + "]" * 100}).encode("utf-8")
    assert check_json_nesting_depth(string_brackets.decode("utf-8"), max_depth=64) is True
    assert validate_raw_json_payload(string_brackets, max_depth=64) == (True, None)

    # Hostile 5,000-deep payload rejected cleanly without RecursionError
    hostile_deep = (b"[" * 5000) + b"1" + (b"]" * 5000)
    assert validate_raw_json_payload(hostile_deep, max_depth=64) == (False, "MALFORMED_JSON")


@pytest.mark.structural
def test_slice3_process_local_rate_limiter_sliding_window_and_retry_after():
    """
    Covers §12 item #16:
    - Process-local sliding-window limiter keyed by authenticated `integration_id`.
    - Returns `RateLimitExceededError` with positive `retry_after_seconds` when exhausted.
    - Isolated per integration and recovers cleanly once window slides.
    """
    now = [1000.0]
    limiter = ProcessLocalRateLimiter(clock=lambda: now[0])

    # 3 requests within 60s window succeed
    for i in range(3):
        now[0] = 1000.0 + i * 5.0
        limiter.check_and_record(
            INT_ALPHA_A_ID, enabled=True, max_requests=3, window_seconds=60
        )

    # 4th request at t=1015 rejected with retry_after == 45s (1000 + 60 - 1015)
    now[0] = 1015.0
    with pytest.raises(RateLimitExceededError) as exc_info:
        limiter.check_and_record(
            INT_ALPHA_A_ID, enabled=True, max_requests=3, window_seconds=60
        )
    assert exc_info.value.retry_after_seconds == 45

    # Distinct integration_id is completely unaffected
    limiter.check_and_record(
        INT_ALPHA_B_ID, enabled=True, max_requests=3, window_seconds=60
    )

    # After oldest entry expires (t = 1060.1), request succeeds again
    now[0] = 1060.1
    limiter.check_and_record(
        INT_ALPHA_A_ID, enabled=True, max_requests=3, window_seconds=60
    )


@pytest.mark.structural
async def test_slice3_pre_auth_readonly_closure_and_source_config_readiness_gate():
    """
    Covers §12 item #17 (Offline unit verification with fake async sessions):
    - Pre-Auth runs `SET TRANSACTION READ ONLY` + `SET LOCAL ordura.current_tenant_id`.
    - Pre-Auth session closes COMPLETELY before raising or opening T1/T1r.
    - Missing `source_config_id` raises `SourceConfigNotReadyError` (`503`) with 0 write sessions.
    - Inactive integration / partner raises `IntakeAuthError` (`401`) with 0 write sessions.
    """
    body = b'{"event":"ping"}'
    hdrs = _signed_headers_list(raw_body=body, delivery_id="deliv-readiness-1")

    # 1. Missing SourceConfig -> SourceConfigNotReadyError, Pre-Auth closed, 0 write sessions
    def _missing_sc_handler(sql: str, params: dict[str, Any], sess: _FakeAsyncSession) -> _FakeResult:
        if "FROM public.integrations" in sql:
            return _FakeResult(
                {
                    "integration_id": INT_ALPHA_A_ID,
                    "tenant_id": TENANT_ALPHA_ID,
                    "source_id": SOURCE_A_ID,
                    "integration_active": True,
                    "source_code": "mock_partner_a",
                    "partner_active": True,
                    "source_config_id": None,
                }
            )
        raise AssertionError(f"Write SQL must NEVER execute when SourceConfig missing: {sql}")

    factory_missing = _FakeSessionFactory(_missing_sc_handler)
    service_missing = IntakeService(
        session_factory=factory_missing,
        settings_provider=_make_test_settings,
        rate_limiter=ProcessLocalRateLimiter(),
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    with pytest.raises(SourceConfigNotReadyError) as sc_exc:
        await service_missing.ingest_webhook(
            source_code="mock_partner_a",
            request_target="/api/v1/ingest/mock_partner_a",
            content_type="application/json",
            raw_headers=hdrs,
            raw_bytes=body,
        )
    assert sc_exc.value.reason_code == "SOURCE_CONFIG_NOT_READY"
    assert len(factory_missing.sessions) == 1
    pre_sess = factory_missing.sessions[0]
    assert pre_sess.read_only is True
    assert pre_sess.tenant_ctx == str(TENANT_ALPHA_ID)
    assert pre_sess.closed is True

    # 2. Inactive integration -> IntakeAuthError (401), Pre-Auth closed, 0 write sessions
    def _inactive_int_handler(sql: str, params: dict[str, Any], sess: _FakeAsyncSession) -> _FakeResult:
        if "FROM public.integrations" in sql:
            return _FakeResult(
                {
                    "integration_id": INT_ALPHA_A_ID,
                    "tenant_id": TENANT_ALPHA_ID,
                    "source_id": SOURCE_A_ID,
                    "integration_active": False,
                    "source_code": "mock_partner_a",
                    "partner_active": True,
                    "source_config_id": uuid.uuid4(),
                }
            )
        raise AssertionError(f"Write SQL must NEVER execute on inactive integration: {sql}")

    factory_inactive = _FakeSessionFactory(_inactive_int_handler)
    service_inactive = IntakeService(
        session_factory=factory_inactive,
        settings_provider=_make_test_settings,
        rate_limiter=ProcessLocalRateLimiter(),
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    with pytest.raises(IntakeAuthError):
        await service_inactive.ingest_webhook(
            source_code="mock_partner_a",
            request_target="/api/v1/ingest/mock_partner_a",
            content_type="application/json",
            raw_headers=hdrs,
            raw_bytes=body,
        )
    assert len(factory_inactive.sessions) == 1
    assert factory_inactive.sessions[0].closed is True


@pytest.mark.structural
async def test_slice3_t1_and_t1r_service_transactions_and_rejected_counter_once():
    """
    Covers §12 items #18 and #19 (Offline unit verification with fake async sessions):
    - Pre-Auth session closes BEFORE write session opens.
    - T1 inserts `raw_events(RECEIVED, final_reason=None, rejected_jobs_count=0)` +
      1 `PARSE_RAW(QUEUED)` job -> HTTP 202.
    - T1r inserts `raw_events(REJECTED, MALFORMED_JSON, rejected_jobs_count=1)` ONCE +
      1 `PARSE_RAW(REJECTED, MALFORMED_JSON, REJECTED_PARSE, clock_timestamp())` job -> HTTP 400.
    - DB error during write rolls back and raises `TransientProcessingError` (HTTP 503).
    """
    new_raw_id = uuid.uuid4()
    captured_inserts: list[tuple[str, dict[str, Any]]] = []

    def _ok_handler(sql: str, params: dict[str, Any], sess: _FakeAsyncSession) -> _FakeResult:
        if "FROM public.integrations" in sql:
            return _FakeResult(
                {
                    "integration_id": INT_ALPHA_A_ID,
                    "tenant_id": TENANT_ALPHA_ID,
                    "source_id": SOURCE_A_ID,
                    "integration_active": True,
                    "source_code": "mock_partner_a",
                    "partner_active": True,
                    "source_config_id": uuid.uuid4(),
                }
            )
        if "INSERT INTO public.raw_events" in sql:
            captured_inserts.append(("raw_events", params))
            return _FakeResult({"id": new_raw_id})
        if "INSERT INTO public.processing_jobs" in sql:
            captured_inserts.append(("processing_jobs", {"sql": sql, **params}))
            return _FakeResult()
        raise AssertionError(f"Unexpected SQL: {sql}")

    # --- T1 (Valid JSON) ---
    factory_t1 = _FakeSessionFactory(_ok_handler)
    service_t1 = IntakeService(
        session_factory=factory_t1,
        settings_provider=_make_test_settings,
        rate_limiter=ProcessLocalRateLimiter(),
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    valid_body = b'{"envelope":{"event_id":"e1"}}'
    hdrs_t1 = _signed_headers_list(
        raw_body=valid_body,
        delivery_id="deliv-t1",
        extra=[(b"Authorization", b"Bearer secret-must-not-persist")],
    )
    res_t1 = await service_t1.ingest_webhook(
        source_code="mock_partner_a",
        request_target="/api/v1/ingest/mock_partner_a",
        content_type="application/json",
        raw_headers=hdrs_t1,
        raw_bytes=valid_body,
    )
    assert res_t1.http_status == 202
    assert res_t1.status == "ACCEPTED"
    assert res_t1.reason_code is None
    assert res_t1.raw_event_id == new_raw_id
    assert len(factory_t1.sessions) == 2
    assert factory_t1.sessions[0].read_only is True and factory_t1.sessions[0].closed is True
    assert factory_t1.sessions[1].read_only is False and factory_t1.sessions[1].committed is True

    raw_params = captured_inserts[0][1]
    assert raw_params["derived_state"] == "RECEIVED"
    assert raw_params["final_reason"] is None
    assert raw_params["rejected_jobs_count"] == 0
    assert raw_params["payload_sha256"] == hashlib.sha256(valid_body).hexdigest()
    assert raw_params["payload_size_bytes"] == len(valid_body)
    assert "secret-must-not-persist" not in raw_params["filtered_headers"]
    assert "x-ordura-signature" not in raw_params["filtered_headers"]
    assert "'QUEUED'" in captured_inserts[1][1]["sql"]

    # --- T1r (Malformed JSON) ---
    captured_inserts.clear()
    factory_t1r = _FakeSessionFactory(_ok_handler)
    service_t1r = IntakeService(
        session_factory=factory_t1r,
        settings_provider=_make_test_settings,
        rate_limiter=ProcessLocalRateLimiter(),
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    bad_body = b'{"broken_json": '
    hdrs_t1r = _signed_headers_list(raw_body=bad_body, delivery_id="deliv-t1r")
    res_t1r = await service_t1r.ingest_webhook(
        source_code="mock_partner_a",
        request_target="/api/v1/ingest/mock_partner_a",
        content_type="application/json",
        raw_headers=hdrs_t1r,
        raw_bytes=bad_body,
    )
    assert res_t1r.http_status == 400
    assert res_t1r.status == "REJECTED"
    assert res_t1r.reason_code == "MALFORMED_JSON"
    assert res_t1r.raw_event_id == new_raw_id

    # Counter rule: rejected_jobs_count=1 set strictly ONCE on initial raw_events INSERT
    assert len(captured_inserts) == 2
    t1r_raw = captured_inserts[0][1]
    t1r_job = captured_inserts[1][1]
    assert t1r_raw["derived_state"] == "REJECTED"
    assert t1r_raw["final_reason"] == "MALFORMED_JSON"
    assert t1r_raw["rejected_jobs_count"] == 1
    assert "'REJECTED'" in t1r_job["sql"]
    assert "'MALFORMED_JSON'" in t1r_job["sql"]
    assert "'REJECTED_PARSE'" in t1r_job["sql"]
    assert "clock_timestamp()" in t1r_job["sql"]
    assert "'QUEUED'" not in t1r_job["sql"]
    # Zero UPDATE on raw_events incrementing rejected_jobs_count a second time
    assert not any("UPDATE public.raw_events" in s for s, _ in factory_t1r.sessions[1].executed)

    # --- DB failure during T1 write -> ROLLBACK + TransientProcessingError (503) ---
    def _fail_write_handler(sql: str, params: dict[str, Any], sess: _FakeAsyncSession) -> _FakeResult:
        if "FROM public.integrations" in sql:
            return _FakeResult(
                {
                    "integration_id": INT_ALPHA_A_ID,
                    "tenant_id": TENANT_ALPHA_ID,
                    "source_id": SOURCE_A_ID,
                    "integration_active": True,
                    "source_code": "mock_partner_a",
                    "partner_active": True,
                    "source_config_id": uuid.uuid4(),
                }
            )
        if "INSERT INTO public.raw_events" in sql:
            return _FakeResult({"id": new_raw_id})
        if "INSERT INTO public.processing_jobs" in sql:
            raise OperationalError("INSERT", params, RuntimeError("simulated DB drop"))
        raise AssertionError(sql)

    factory_fail = _FakeSessionFactory(_fail_write_handler)
    service_fail = IntakeService(
        session_factory=factory_fail,
        settings_provider=_make_test_settings,
        rate_limiter=ProcessLocalRateLimiter(),
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    with pytest.raises(TransientProcessingError):
        await service_fail.ingest_webhook(
            source_code="mock_partner_a",
            request_target="/api/v1/ingest/mock_partner_a",
            content_type="application/json",
            raw_headers=hdrs_t1,
            raw_bytes=valid_body,
        )
    assert factory_fail.sessions[1].rolled_back is True
    assert factory_fail.sessions[1].committed is False


@pytest.mark.structural
async def test_slice3_idm5_duplicate_outcome_handling_t1_and_t1r():
    """
    Covers §12 item #20:
    - On IDM-5 conflict (`ON CONFLICT DO NOTHING RETURNING id` -> None), inserts ZERO jobs,
      looks up original receipt scoped to `(tenant_id, integration_id, signature_fingerprint)`,
      and returns 202 for original accepted event and 400 for original MALFORMED_JSON event.
    """
    orig_t1_id = uuid.uuid4()
    orig_t1r_id = uuid.uuid4()

    for body, existing_row, expected_status, expected_reason in (
        (
            b'{"ok":1}',
            {"id": orig_t1_id, "derived_state": "RECEIVED", "final_reason": None},
            202,
            None,
        ),
        (
            b"{broken",
            {"id": orig_t1r_id, "derived_state": "REJECTED", "final_reason": "MALFORMED_JSON"},
            400,
            "MALFORMED_JSON",
        ),
    ):
        def _dup_handler(
            sql: str,
            params: dict[str, Any],
            sess: _FakeAsyncSession,
            _row: dict[str, Any] = existing_row,
        ) -> _FakeResult:
            if "FROM public.integrations" in sql:
                return _FakeResult(
                    {
                        "integration_id": INT_ALPHA_A_ID,
                        "tenant_id": TENANT_ALPHA_ID,
                        "source_id": SOURCE_A_ID,
                        "integration_active": True,
                        "source_code": "mock_partner_a",
                        "partner_active": True,
                        "source_config_id": uuid.uuid4(),
                    }
                )
            if "INSERT INTO public.raw_events" in sql:
                return _FakeResult(None)  # Conflict -> DO NOTHING
            if "INSERT INTO public.processing_jobs" in sql:
                raise AssertionError("Duplicate IDM-5 conflict must NEVER insert a processing job!")
            if "FROM public.raw_events" in sql:
                assert params["tenant_id"] == TENANT_ALPHA_ID
                assert params["integration_id"] == INT_ALPHA_A_ID
                return _FakeResult(_row)
            raise AssertionError(sql)

        factory = _FakeSessionFactory(_dup_handler)
        service = IntakeService(
            session_factory=factory,
            settings_provider=_make_test_settings,
            rate_limiter=ProcessLocalRateLimiter(),
            now_epoch_fn=lambda: float(FIXED_NOW_EPOCH + 90),
        )
        # Retry arrives with a NEW timestamp (+90s) and new valid HMAC
        hdrs = _signed_headers_list(
            raw_body=body,
            timestamp=FIXED_NOW_EPOCH + 90,
            delivery_id="deliv-dup-1",
        )
        result = await service.ingest_webhook(
            source_code="mock_partner_a",
            request_target="/api/v1/ingest/mock_partner_a",
            content_type="application/json",
            raw_headers=hdrs,
            raw_bytes=body,
        )
        assert result.is_duplicate is True
        assert result.http_status == expected_status
        assert result.reason_code == expected_reason
        assert result.raw_event_id == existing_row["id"]


@pytest.mark.structural
async def test_slice3_receipt_response_field_filtering_and_scoped_query_predicates():
    """
    Covers §12 items #21 and #22:
    - `ReceiptResponse` permits ONLY the exact 8 approved fields (`extra='forbid'`).
    - `get_receipt()` signs `GET /api/v1/ingest/events/{id}` with empty body, NEVER computes
      a raw-event fingerprint, opens a `READ ONLY` transaction with `SET LOCAL`, and passes
      ALL THREE predicates (`id`, `tenant_id`, `integration_id`).
    - Returns `None` (mapped to 404) when Cross-Tenant or Cross-Integration row is absent.
    """
    assert set(ReceiptResponse.model_fields.keys()) == {
        "raw_event_id",
        "derived_state",
        "final_reason",
        "succeeded_jobs_count",
        "rejected_jobs_count",
        "cancelled_jobs_count",
        "received_at",
        "updated_at",
    }

    now_dt = datetime(2026, 12, 10, 1, 0, 0, tzinfo=timezone.utc)
    event_id = uuid.uuid4()

    # Forbidden extra field rejected by ReceiptResponse schema
    with pytest.raises(ValidationError):
        ReceiptResponse(
            raw_event_id=event_id,
            derived_state="RECEIVED",
            final_reason=None,
            succeeded_jobs_count=0,
            rejected_jobs_count=0,
            cancelled_jobs_count=0,
            received_at=now_dt,
            updated_at=now_dt,
            raw_payload=b"secret",  # type: ignore[call-arg]
        )

    captured_lookup: list[tuple[str, dict[str, Any]]] = []

    def _receipt_handler(sql: str, params: dict[str, Any], sess: _FakeAsyncSession) -> _FakeResult:
        if "FROM public.integrations" in sql:
            return _FakeResult(
                {
                    "integration_id": INT_ALPHA_A_ID,
                    "tenant_id": TENANT_ALPHA_ID,
                    "source_id": SOURCE_A_ID,
                    "integration_active": True,
                    "source_code": "mock_partner_a",
                    "partner_active": True,
                    "source_config_id": uuid.uuid4(),
                }
            )
        if "FROM public.raw_events" in sql:
            captured_lookup.append((sql, params))
            assert "raw_payload" not in sql
            assert "filtered_headers" not in sql
            if (
                params["raw_event_id"] == event_id
                and params["tenant_id"] == TENANT_ALPHA_ID
                and params["integration_id"] == INT_ALPHA_A_ID
            ):
                return _FakeResult(
                    {
                        "raw_event_id": event_id,
                        "derived_state": "RECEIVED",
                        "final_reason": None,
                        "succeeded_jobs_count": 0,
                        "rejected_jobs_count": 0,
                        "cancelled_jobs_count": 0,
                        "received_at": now_dt,
                        "updated_at": now_dt,
                    }
                )
            return _FakeResult(None)
        raise AssertionError(sql)

    factory = _FakeSessionFactory(_receipt_handler)
    service = IntakeService(
        session_factory=factory,
        settings_provider=_make_test_settings,
        rate_limiter=ProcessLocalRateLimiter(),
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )

    target = f"/api/v1/ingest/events/{event_id}"
    get_hdrs = _signed_headers_list(
        method="GET",
        request_target=target,
        raw_body=b"",
        delivery_id="receipt-req-1",
        content_type=None,
    )
    receipt = await service.get_receipt(
        raw_event_id=event_id,
        request_target=target,
        raw_headers=get_hdrs,
    )
    assert receipt is not None
    assert receipt.raw_event_id == event_id
    assert receipt.derived_state == "RECEIVED"
    assert factory.sessions[-1].read_only is True
    assert factory.sessions[-1].tenant_ctx == str(TENANT_ALPHA_ID)
    assert len(captured_lookup) == 1
    assert captured_lookup[0][1] == {
        "raw_event_id": event_id,
        "tenant_id": TENANT_ALPHA_ID,
        "integration_id": INT_ALPHA_A_ID,
    }

    # Cross-Integration (Alpha-B) trying to read Alpha-A's receipt -> None (404)
    def _alpha_b_handler(sql: str, params: dict[str, Any], sess: _FakeAsyncSession) -> _FakeResult:
        if "FROM public.integrations" in sql:
            return _FakeResult(
                {
                    "integration_id": INT_ALPHA_B_ID,
                    "tenant_id": TENANT_ALPHA_ID,
                    "source_id": SOURCE_B_ID,
                    "integration_active": True,
                    "source_code": "mock_partner_b",
                    "partner_active": True,
                    "source_config_id": uuid.uuid4(),
                }
            )
        if "FROM public.raw_events" in sql:
            assert params["integration_id"] == INT_ALPHA_B_ID
            return _FakeResult(None)
        raise AssertionError(sql)

    service_b = IntakeService(
        session_factory=_FakeSessionFactory(_alpha_b_handler),
        settings_provider=_make_test_settings,
        rate_limiter=ProcessLocalRateLimiter(),
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    get_hdrs_b = _signed_headers_list(
        sender_id="dev-sender-alpha-b",
        dev_secret=SECRET_ALPHA_B,
        method="GET",
        request_target=target,
        raw_body=b"",
        delivery_id="receipt-req-cross-int",
        content_type=None,
    )
    assert (
        await service_b.get_receipt(
            raw_event_id=event_id,
            request_target=target,
            raw_headers=get_hdrs_b,
        )
        is None
    )

    # Finding 1 (service-layer defense-in-depth): non-empty raw_body on GET fails BEFORE DB
    empty_factory = _FakeSessionFactory(_receipt_handler)
    service_guard = IntakeService(
        session_factory=empty_factory,
        settings_provider=_make_test_settings,
        rate_limiter=ProcessLocalRateLimiter(),
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    with pytest.raises(NonEmptyGetBodyError) as get_body_exc:
        await service_guard.get_receipt(
            raw_event_id=event_id,
            request_target=target,
            raw_headers=get_hdrs,
            raw_body=b"forbidden-body",
        )
    assert get_body_exc.value.reason_code == "GET_BODY_NOT_ALLOWED"
    assert len(empty_factory.sessions) == 0

    # Finding 2 (unit tests for `_extract_raw_request_target`): strict raw_path + query_string,
    # NEVER falling back to decoded `scope["path"]` when `raw_path` is absent or None.
    assert (
        _extract_raw_request_target(
            {
                "path": "/api/v1/ingest/mock_partner_a",
                "raw_path": b"/api/v1/ingest/mock_partner_%61",
                "query_string": b"tag=a%20b&x=1",
            }
        )
        == "/api/v1/ingest/mock_partner_%61?tag=a%20b&x=1"
    )
    assert (
        _extract_raw_request_target(
            {
                "path": "/api/v1/ingest/mock_partner_a",
                "raw_path": b"/api/v1/ingest/mock_partner_a",
                "query_string": b"",
            }
        )
        == "/api/v1/ingest/mock_partner_a"
    )
    for bad_scope in (
        {"path": "/api/v1/ingest/mock_partner_a", "query_string": b""},
        {"path": "/api/v1/ingest/mock_partner_a", "raw_path": None, "query_string": b""},
        {"path": "/api/v1/ingest/mock_partner_a", "raw_path": b"", "query_string": b""},
        {"path": "/api/v1/ingest/mock_partner_a", "raw_path": b"/bad\xff", "query_string": b""},
        {"path": "/api/v1/ingest/mock_partner_a", "raw_path": b"/bad\r\n", "query_string": b""},
        {"path": "/api/v1/ingest/mock_partner_a", "raw_path": b"/a?b=1", "query_string": b""},
        {"path": "/api/v1/ingest/mock_partner_a", "raw_path": b"no-leading-slash", "query_string": b""},
        {"path": "/api/v1/ingest/mock_partner_a", "raw_path": b"/ok", "query_string": b"x=\xff"},
    ):
        with pytest.raises(IntakeAuthError):
            _extract_raw_request_target(bad_scope)


@pytest.mark.structural
async def test_slice3_fastapi_http_endpoints_status_codes_and_fake_service_offline():
    """
    Exercises the real FastAPI ASGI HTTP layer strictly Offline via dependency override
    (ZERO PostgreSQL connections):
    - 415 Unsupported Media Type
    - 413 Content Too Large (including spoofed small Content-Length with >262,144 streamed bytes)
    - 401 Unauthorized (POST & GET)
    - 503 SOURCE_CONFIG_NOT_READY
    - 429 Too Many Requests + Retry-After header
    - 202 Accepted (T1) & 400 MALFORMED_JSON (T1r)
    - 200 OK & 404 Not Found on `GET /api/v1/ingest/events/{raw_event_id}`
    """
    created_id = uuid.UUID("aaaaaaaa-1111-4111-8111-111111111111")
    now_dt = datetime(2026, 12, 10, 1, 5, 0, tzinfo=timezone.utc)
    state: dict[str, Any] = {"source_config_ready": True}

    def _http_fake_handler(sql: str, params: dict[str, Any], sess: _FakeAsyncSession) -> _FakeResult:
        if "FROM public.integrations" in sql:
            return _FakeResult(
                {
                    "integration_id": INT_ALPHA_A_ID,
                    "tenant_id": TENANT_ALPHA_ID,
                    "source_id": SOURCE_A_ID,
                    "integration_active": True,
                    "source_code": "mock_partner_a",
                    "partner_active": True,
                    "source_config_id": uuid.uuid4() if state["source_config_ready"] else None,
                }
            )
        if "INSERT INTO public.raw_events" in sql:
            return _FakeResult({"id": created_id})
        if "INSERT INTO public.processing_jobs" in sql:
            return _FakeResult()
        if "FROM public.raw_events" in sql:
            if params.get("raw_event_id") == created_id:
                return _FakeResult(
                    {
                        "raw_event_id": created_id,
                        "derived_state": "RECEIVED",
                        "final_reason": None,
                        "succeeded_jobs_count": 0,
                        "rejected_jobs_count": 0,
                        "cancelled_jobs_count": 0,
                        "received_at": now_dt,
                        "updated_at": now_dt,
                    }
                )
            return _FakeResult(None)
        raise AssertionError(sql)

    http_factory = _FakeSessionFactory(_http_fake_handler)
    limiter = ProcessLocalRateLimiter(clock=lambda: 5000.0)
    fake_service = IntakeService(
        session_factory=http_factory,
        settings_provider=lambda: _make_test_settings(rate_limit_max=2, rate_limit_window=60),
        rate_limiter=limiter,
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )

    app.dependency_overrides[get_intake_service] = lambda: fake_service
    try:
        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. 415 Unsupported Media Type
            r415 = await client.post(
                "/api/v1/ingest/mock_partner_a",
                content=b"{}",
                headers={"Content-Type": "text/plain"},
            )
            assert r415.status_code == 415

            # 2. 413 Content Too Large (actual bytes = 262,145, even with spoofed small Content-Length)
            oversized = b"{" + (b" " * 262143) + b"}"
            assert len(oversized) == 262145
            r413 = await client.post(
                "/api/v1/ingest/mock_partner_a",
                content=oversized,
                headers={"Content-Type": "application/json", "Content-Length": "10"},
            )
            assert r413.status_code == 413

            # 3. 401 Missing Auth
            r401 = await client.post(
                "/api/v1/ingest/mock_partner_a",
                content=b'{"a":1}',
                headers={"Content-Type": "application/json"},
            )
            assert r401.status_code == 401

            # 4. 503 SOURCE_CONFIG_NOT_READY
            state["source_config_ready"] = False
            path_a, hdrs_a, body_a = sender_a.build_signed_ingest_request(
                sender_id="dev-sender-alpha-a",
                dev_secret=SECRET_ALPHA_A,
                payload={"ok": True},
                delivery_id="http-deliv-1",
                timestamp=FIXED_NOW_EPOCH,
            )
            r503 = await client.post(path_a, content=body_a, headers=hdrs_a)
            assert r503.status_code == 503
            assert r503.json() == {
                "status": "UNAVAILABLE",
                "reason_code": "SOURCE_CONFIG_NOT_READY",
            }

            # 5. 202 Accepted (T1) — consumes rate limit slot 1/2
            state["source_config_ready"] = True
            r202 = await client.post(path_a, content=body_a, headers=hdrs_a)
            assert r202.status_code == 202
            assert r202.json() == {"raw_event_id": str(created_id), "status": "ACCEPTED"}

            # 6. 400 MALFORMED_JSON (T1r) — consumes rate limit slot 2/2
            _, hdrs_bad, body_bad = sender_a.build_signed_ingest_request(
                sender_id="dev-sender-alpha-a",
                dev_secret=SECRET_ALPHA_A,
                payload=None,
                raw_bytes_override=b"{bad-json",
                delivery_id="http-deliv-2",
                timestamp=FIXED_NOW_EPOCH,
            )
            r400 = await client.post(path_a, content=body_bad, headers=hdrs_bad)
            assert r400.status_code == 400
            assert r400.json() == {
                "raw_event_id": str(created_id),
                "status": "REJECTED",
                "reason_code": "MALFORMED_JSON",
            }

            # 7. 429 Too Many Requests + Retry-After (slot 3 > max 2)
            r429 = await client.post(path_a, content=body_a, headers=hdrs_a)
            assert r429.status_code == 429
            assert int(r429.headers["Retry-After"]) >= 1

            # 8. GET receipt: 401 unauthenticated, 200 authorized (exact 8 keys), 404 unknown
            r_get_401 = await client.get(f"/api/v1/ingest/events/{created_id}")
            assert r_get_401.status_code == 401

            get_path, get_hdrs = sender_a.build_signed_receipt_request(
                sender_id="dev-sender-alpha-a",
                dev_secret=SECRET_ALPHA_A,
                raw_event_id=created_id,
                delivery_id="http-get-1",
                timestamp=FIXED_NOW_EPOCH,
            )
            r_get_200 = await client.get(get_path, headers=get_hdrs)
            assert r_get_200.status_code == 200
            body_200 = r_get_200.json()
            assert set(body_200.keys()) == set(ReceiptResponse.model_fields.keys())
            assert "raw_payload" not in body_200
            assert "filtered_headers" not in body_200

            unknown_id = uuid.uuid4()
            unk_path, unk_hdrs = sender_a.build_signed_receipt_request(
                sender_id="dev-sender-alpha-a",
                dev_secret=SECRET_ALPHA_A,
                raw_event_id=unknown_id,
                delivery_id="http-get-404",
                timestamp=FIXED_NOW_EPOCH,
            )
            r_get_404 = await client.get(unk_path, headers=unk_hdrs)
            assert r_get_404.status_code == 404

            # 9. Finding 1 (HTTP/ASGI): GET with non-empty body MUST be rejected BEFORE any DB query,
            #    even when carrying valid empty-body HMAC headers or spoofed Content-Length: 0.
            sessions_before_get_body = len(http_factory.sessions)
            r_get_body = await client.request(
                "GET",
                get_path,
                headers=get_hdrs,
                content=b"unexpected-get-payload",
            )
            assert r_get_body.status_code == 400
            assert r_get_body.json() == {
                "status": "REJECTED",
                "reason_code": "GET_BODY_NOT_ALLOWED",
            }
            assert len(http_factory.sessions) == sessions_before_get_body

            # Spoofed Content-Length: 0 with actual streamed body bytes MUST still be rejected
            spoofed_cl_hdrs = {**get_hdrs, "Content-Length": "0"}
            r_get_spoof_cl = await client.request(
                "GET",
                get_path,
                headers=spoofed_cl_hdrs,
                content=b"x",
            )
            assert r_get_spoof_cl.status_code == 400
            assert r_get_spoof_cl.json() == {
                "status": "REJECTED",
                "reason_code": "GET_BODY_NOT_ALLOWED",
            }
            assert len(http_factory.sessions) == sessions_before_get_body

            # 10. Finding 2 (HTTP/ASGI): Exact raw_path + raw query_string binding.
            #     Equivalent decoded paths (`/mock_partner_a` vs `/mock_partner_%61`) MUST NOT
            #     accept each other's HMAC signatures; rejected BEFORE any DB session opens.
            limiter.reset()
            encoded_post_path = "/api/v1/ingest/mock_partner_%61"
            plain_post_path = "/api/v1/ingest/mock_partner_a"
            raw_probe_body = b'{"raw_path_check":true}'

            sig_plain = compute_dev_auth_signature(
                dev_secret=SECRET_ALPHA_A,
                sender_id="dev-sender-alpha-a",
                method="POST",
                request_target=plain_post_path,
                timestamp=FIXED_NOW_EPOCH,
                delivery_id="rawpath-post-1",
                raw_body=raw_probe_body,
            )
            hdrs_sig_plain = {
                "Content-Type": "application/json",
                HEADER_DEV_SENDER: "dev-sender-alpha-a",
                HEADER_TIMESTAMP: str(FIXED_NOW_EPOCH),
                HEADER_DELIVERY_ID: "rawpath-post-1",
                HEADER_SIGNATURE: sig_plain,
            }
            sessions_before_raw = len(http_factory.sessions)
            r_mismatch_1 = await client.post(
                encoded_post_path, content=raw_probe_body, headers=hdrs_sig_plain
            )
            assert r_mismatch_1.status_code == 401
            assert len(http_factory.sessions) == sessions_before_raw

            # Reverse direction: signature for `/mock_partner_%61` rejected on `/mock_partner_a`
            sig_encoded = compute_dev_auth_signature(
                dev_secret=SECRET_ALPHA_A,
                sender_id="dev-sender-alpha-a",
                method="POST",
                request_target=encoded_post_path,
                timestamp=FIXED_NOW_EPOCH,
                delivery_id="rawpath-post-2",
                raw_body=raw_probe_body,
            )
            hdrs_sig_encoded = {
                "Content-Type": "application/json",
                HEADER_DEV_SENDER: "dev-sender-alpha-a",
                HEADER_TIMESTAMP: str(FIXED_NOW_EPOCH),
                HEADER_DELIVERY_ID: "rawpath-post-2",
                HEADER_SIGNATURE: sig_encoded,
            }
            r_mismatch_2 = await client.post(
                plain_post_path, content=raw_probe_body, headers=hdrs_sig_encoded
            )
            assert r_mismatch_2.status_code == 401
            assert len(http_factory.sessions) == sessions_before_raw

            # Matching signature sent to exact `/mock_partner_%61` succeeds (202)
            r_match_encoded = await client.post(
                encoded_post_path, content=raw_probe_body, headers=hdrs_sig_encoded
            )
            assert r_match_encoded.status_code == 202

            # Raw query_string mismatch (`?tag=a%20b` signed vs `?tag=a+b` sent) -> 401, 0 DB
            sessions_before_qs = len(http_factory.sessions)
            sig_qs = compute_dev_auth_signature(
                dev_secret=SECRET_ALPHA_A,
                sender_id="dev-sender-alpha-a",
                method="POST",
                request_target="/api/v1/ingest/mock_partner_a?tag=a%20b",
                timestamp=FIXED_NOW_EPOCH,
                delivery_id="rawqs-post-1",
                raw_body=raw_probe_body,
            )
            r_qs_mismatch = await client.post(
                "/api/v1/ingest/mock_partner_a?tag=a+b",
                content=raw_probe_body,
                headers={
                    "Content-Type": "application/json",
                    HEADER_DEV_SENDER: "dev-sender-alpha-a",
                    HEADER_TIMESTAMP: str(FIXED_NOW_EPOCH),
                    HEADER_DELIVERY_ID: "rawqs-post-1",
                    HEADER_SIGNATURE: sig_qs,
                },
            )
            assert r_qs_mismatch.status_code == 401
            assert len(http_factory.sessions) == sessions_before_qs

            # GET raw_path mismatch (`/events/aaaaaaaa-...` vs `/events/%61aaaaaaa-...`)
            encoded_get_path = "/api/v1/ingest/events/%61aaaaaaa-1111-4111-8111-111111111111"
            sessions_before_get_raw = len(http_factory.sessions)
            r_get_mismatch_1 = await client.get(encoded_get_path, headers=get_hdrs)
            assert r_get_mismatch_1.status_code == 401
            assert len(http_factory.sessions) == sessions_before_get_raw

            sig_get_encoded = compute_dev_auth_signature(
                dev_secret=SECRET_ALPHA_A,
                sender_id="dev-sender-alpha-a",
                method="GET",
                request_target=encoded_get_path,
                timestamp=FIXED_NOW_EPOCH,
                delivery_id="rawpath-get-enc",
                raw_body=b"",
            )
            hdrs_get_encoded = {
                HEADER_DEV_SENDER: "dev-sender-alpha-a",
                HEADER_TIMESTAMP: str(FIXED_NOW_EPOCH),
                HEADER_DELIVERY_ID: "rawpath-get-enc",
                HEADER_SIGNATURE: sig_get_encoded,
            }
            r_get_mismatch_2 = await client.get(get_path, headers=hdrs_get_encoded)
            assert r_get_mismatch_2.status_code == 401
            assert len(http_factory.sessions) == sessions_before_get_raw

            # Matching GET signature on exact `/events/%61aaaaaaa-...` succeeds (200)
            r_get_match_encoded = await client.get(encoded_get_path, headers=hdrs_get_encoded)
            assert r_get_match_encoded.status_code == 200
            assert r_get_match_encoded.json()["raw_event_id"] == str(created_id)

        # 11. Direct ASGI invocation with `raw_path=None` MUST fail closed with 401 and 0 DB sessions
        #     on BOTH POST and GET (never silently falling back to decoded `scope["path"]`).
        async def _invoke_raw_asgi(
            *,
            method: str,
            path: str,
            headers_dict: dict[str, str],
            body: bytes,
            raw_path: Optional[bytes],
        ) -> int:
            sent_messages: list[dict[str, Any]] = []
            body_delivered = False

            async def _receive() -> dict[str, Any]:
                nonlocal body_delivered
                if not body_delivered:
                    body_delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            async def _send(message: dict[str, Any]) -> None:
                sent_messages.append(message)

            scope: dict[str, Any] = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": method,
                "scheme": "http",
                "path": path,
                "raw_path": raw_path,
                "query_string": b"",
                "headers": [
                    (k.lower().encode("latin-1"), v.encode("latin-1"))
                    for k, v in headers_dict.items()
                ],
                "server": ("testserver", 80),
                "client": ("127.0.0.1", 50000),
            }
            await app(scope, _receive, _send)
            start_msg = next(m for m in sent_messages if m["type"] == "http.response.start")
            return int(start_msg["status"])

        sessions_before_none_rp = len(http_factory.sessions)
        status_post_none_rp = await _invoke_raw_asgi(
            method="POST",
            path=plain_post_path,
            headers_dict=hdrs_sig_plain,
            body=raw_probe_body,
            raw_path=None,
        )
        assert status_post_none_rp == 401
        assert len(http_factory.sessions) == sessions_before_none_rp

        status_get_none_rp = await _invoke_raw_asgi(
            method="GET",
            path=get_path,
            headers_dict=get_hdrs,
            body=b"",
            raw_path=None,
        )
        assert status_get_none_rp == 401
        assert len(http_factory.sessions) == sessions_before_none_rp
    finally:
        app.dependency_overrides.pop(get_intake_service, None)


@pytest.mark.structural
def test_slice3_exact_api_route_registration_and_no_forbidden_subroutes():
    """
    Covers §12 item #24:
    Verifies `/api/v1/ingest` registers EXACTLY two routes:
    - `POST /api/v1/ingest/{source_code}`
    - `GET /api/v1/ingest/events/{raw_event_id}`
    both in `backend.app.api.v1.ingest.router` and in the mounted OpenAPI schema,
    with ZERO event-specific sub-routes (`/orders`, `/status`, etc.).
    """
    from backend.app.api.v1.ingest import router as ingest_router

    router_defs: list[tuple[str, frozenset[str]]] = []
    for route in ingest_router.routes:
        path = getattr(route, "path", "")
        methods = frozenset(getattr(route, "methods", set())) - {"HEAD", "OPTIONS"}
        router_defs.append((path, methods))

    assert sorted(router_defs) == sorted(
        [
            ("/{source_code}", frozenset({"POST"})),
            ("/events/{raw_event_id}", frozenset({"GET"})),
        ]
    )

    openapi_paths = app.openapi()["paths"]
    mounted_ingest_routes = {
        path: frozenset(m.upper() for m in spec.keys())
        for path, spec in openapi_paths.items()
        if path.startswith("/api/v1/ingest")
    }
    assert mounted_ingest_routes == {
        "/api/v1/ingest/{source_code}": frozenset({"POST"}),
        "/api/v1/ingest/events/{raw_event_id}": frozenset({"GET"}),
    }


@pytest.mark.structural
def test_slice3_ast_architecture_boundaries_no_adapters_workers_or_set_role():
    """
    Covers §12 items #23 and #25:
    Static AST verification over `intake_service.py` and `ingest.py`:
    - ZERO imports from `backend.app.adapters`, `backend.app.workers`, or Order Management.
    - ZERO `BackgroundTasks` usage replacing durable PostgreSQL queue.
    - ZERO `SET ROLE`, `SET LOCAL ROLE`, or `session_replication_role`.
    - ZERO calls to `.parse(...)` adapter methods.
    """
    forbidden_import_prefixes = (
        "backend.app.adapters",
        "backend.app.workers",
        "backend.app.services.order_management",
    )
    forbidden_names = {"BackgroundTasks", "BasePartnerAdapter", "AdapterRegistry"}
    forbidden_literals = ("SET ROLE", "SET LOCAL ROLE", "session_replication_role")

    violations: list[str] = []
    for path in (INTAKE_SERVICE_PATH, INGEST_API_PATH):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if any(
                        alias.name == pref or alias.name.startswith(pref + ".")
                        for pref in forbidden_import_prefixes
                    ):
                        violations.append(f"{path.name}:{node.lineno}: forbidden import '{alias.name}'")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if any(mod == pref or mod.startswith(pref + ".") for pref in forbidden_import_prefixes):
                    violations.append(f"{path.name}:{node.lineno}: forbidden from-import '{mod}'")
                for alias in node.names:
                    if alias.name in forbidden_names:
                        violations.append(f"{path.name}:{node.lineno}: forbidden symbol '{alias.name}'")
            elif isinstance(node, ast.Name) and node.id in forbidden_names:
                violations.append(f"{path.name}:{node.lineno}: forbidden reference '{node.id}'")
            elif isinstance(node, ast.Attribute) and node.attr == "parse":
                violations.append(f"{path.name}:{node.lineno}: forbidden adapter .parse() call")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                upper_val = node.value.upper()
                for lit in forbidden_literals:
                    if lit.upper() in upper_val and not _is_module_docstring(tree, node):
                        violations.append(f"{path.name}:{node.lineno}: forbidden literal {lit!r}")

    assert violations == [], "Slice 3 AST boundary violations:\n" + "\n".join(violations)


def _is_module_docstring(tree: ast.Module, node: ast.AST) -> bool:
    if not tree.body:
        return False
    first = tree.body[0]
    return isinstance(first, ast.Expr) and first.value is node


@pytest.mark.structural
def test_slice3_sender_scripts_hmac_compatibility_with_server():
    """
    Covers §12 item #26:
    Verifies both `mock_partner_a_sender.py` and `mock_partner_b_sender.py`:
    - Target the exact unified paths `/api/v1/ingest/mock_partner_a` and `/api/v1/ingest/mock_partner_b`.
    - Produce POST and GET requests accepted verbatim by `verify_dev_mock_request()`.
    - Fail verification if body or secret is tampered.
    """
    cfg = _make_test_settings()

    # Partner A POST + GET
    pa_payload = sender_a.build_partner_a_order_upsert_payload(
        event_id="evt-sender-a-1",
        order_ref="ORD-SENDER-A-1",
    )
    pa_path, pa_hdrs, pa_body = sender_a.build_signed_ingest_request(
        sender_id="dev-sender-alpha-a",
        dev_secret=SECRET_ALPHA_A,
        payload=pa_payload,
        delivery_id="deliv-sender-a-1",
        timestamp=FIXED_NOW_EPOCH,
    )
    assert pa_path == "/api/v1/ingest/mock_partner_a"
    binding_a, deliv_a, _ = verify_dev_mock_request(
        settings_obj=cfg,
        method="POST",
        request_target=pa_path,
        raw_headers=list(pa_hdrs.items()),
        raw_body=pa_body,
        expected_source_code="mock_partner_a",
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    assert binding_a.integration_id == INT_ALPHA_A_ID
    assert deliv_a == "deliv-sender-a-1"

    # Tampered Partner A body fails
    with pytest.raises(IntakeAuthError):
        verify_dev_mock_request(
            settings_obj=cfg,
            method="POST",
            request_target=pa_path,
            raw_headers=list(pa_hdrs.items()),
            raw_body=pa_body + b" ",
            expected_source_code="mock_partner_a",
            now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
        )

    # Partner B POST + GET
    pb_payload = sender_b.build_partner_b_ticket_upsert_payload(
        ticket_no="TKT-SENDER-B-1",
        notice_id=None,
    )
    pb_path, pb_hdrs, pb_body = sender_b.build_signed_ingest_request(
        sender_id="dev-sender-alpha-b",
        dev_secret=SECRET_ALPHA_B,
        payload=pb_payload,
        delivery_id="deliv-sender-b-1",
        timestamp=FIXED_NOW_EPOCH,
    )
    assert pb_path == "/api/v1/ingest/mock_partner_b"
    binding_b, deliv_b, _ = verify_dev_mock_request(
        settings_obj=cfg,
        method="POST",
        request_target=pb_path,
        raw_headers=list(pb_hdrs.items()),
        raw_body=pb_body,
        expected_source_code="mock_partner_b",
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    assert binding_b.integration_id == INT_ALPHA_B_ID
    assert deliv_b == "deliv-sender-b-1"

    # GET receipt request signed by Partner B sender passes server verification
    rid = uuid.uuid4()
    get_path, get_hdrs = sender_b.build_signed_receipt_request(
        sender_id="dev-sender-alpha-b",
        dev_secret=SECRET_ALPHA_B,
        raw_event_id=rid,
        delivery_id="deliv-get-b-1",
        timestamp=FIXED_NOW_EPOCH,
    )
    assert get_path == f"/api/v1/ingest/events/{rid}"
    binding_get, _, _ = verify_dev_mock_request(
        settings_obj=cfg,
        method="GET",
        request_target=get_path,
        raw_headers=list(get_hdrs.items()),
        raw_body=b"",
        now_epoch_fn=lambda: float(FIXED_NOW_EPOCH),
    )
    assert binding_get.integration_id == INT_ALPHA_B_ID


@pytest.mark.structural
def test_slice3_seed_script_destructive_guards_and_t53_hygiene_offline():
    """
    Covers §12 item #27 (100% Offline — NEVER connects to PostgreSQL):
    - `assert_seed_env_and_url_guard()` rejects production, development, disabled destructive
      flag, port 5432, `ordura_dev`, superuser `postgres`, and remote host.
    - Accepts ONLY `ENVIRONMENT=testing` + `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true` +
      `ordura_app@127.0.0.1:15432/ordura_test`.
    - `validate_synthetic_fixture_hygiene()` (`T53`) passes on default spec and rejects real
      vendor names or personal email domains.
    - `build_synthetic_dev_credentials_json()` integrates cleanly with `load_dev_mock_credentials()`.
    """
    safe_url = "postgresql+asyncpg://ordura_app:SyntheticPw123@127.0.0.1:15432/ordura_test"
    good_env = {"ENVIRONMENT": "testing", "ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS": "true"}

    assert seed_mod.assert_seed_env_and_url_guard(safe_url, env=good_env, expected_port=15432) == safe_url

    # Reject non-testing environments or disabled destructive flag
    for bad_env in (
        {"ENVIRONMENT": "production", "ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS": "true"},
        {"ENVIRONMENT": "development", "ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS": "true"},
        {"ENVIRONMENT": "testing", "ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS": "false"},
        {"ENVIRONMENT": "testing"},
    ):
        with pytest.raises(RuntimeError):
            seed_mod.assert_seed_env_and_url_guard(safe_url, env=bad_env, expected_port=15432)

    # Reject port 5432, ordura_dev, wrong role, remote host
    for bad_url in (
        "postgresql+asyncpg://ordura_app:SyntheticPw123@127.0.0.1:5432/ordura_test",
        "postgresql+asyncpg://ordura_app:SyntheticPw123@127.0.0.1:15432/ordura_dev",
        "postgresql+asyncpg://postgres:SyntheticPw123@127.0.0.1:15432/ordura_test",
        "postgresql+asyncpg://ordura_app:SyntheticPw123@10.0.0.5:15432/ordura_test",
    ):
        with pytest.raises(RuntimeError):
            seed_mod.assert_seed_env_and_url_guard(bad_url, env=good_env, expected_port=15432)

    # T53 synthetic hygiene passes on approved spec
    seed_mod.validate_synthetic_fixture_hygiene()

    # T53 rejects real vendor or personal email domain
    tainted = json.loads(json.dumps(seed_mod.SYNTHETIC_FIXTURE_SPEC))
    tainted["super_admin"]["email"] = "admin@gmail.com"
    with pytest.raises(ValueError, match="T53"):
        seed_mod.validate_synthetic_fixture_hygiene(tainted)

    # Credentials JSON builder integrates cleanly with server credential loader
    fake_fixtures = seed_mod.SeededPhase2Fixtures(
        super_admin_id=uuid.uuid4(),
        tenant_alpha_id=TENANT_ALPHA_ID,
        branch_alpha_main_id=uuid.uuid4(),
        branch_alpha_north_id=uuid.uuid4(),
        alpha_admin_id=uuid.uuid4(),
        alpha_sup_main_id=uuid.uuid4(),
        tenant_beta_id=TENANT_BETA_ID,
        branch_beta_central_id=uuid.uuid4(),
        beta_admin_id=uuid.uuid4(),
        partner_a_id=SOURCE_A_ID,
        partner_b_id=SOURCE_B_ID,
        int_alpha_a_id=INT_ALPHA_A_ID,
        int_alpha_b_id=INT_ALPHA_B_ID,
        int_beta_a_id=INT_BETA_A_ID,
    )
    creds_json = seed_mod.build_synthetic_dev_credentials_json(
        fake_fixtures,
        alpha_a_secret=SECRET_ALPHA_A,
        alpha_b_secret=SECRET_ALPHA_B,
        beta_a_secret=SECRET_BETA_A,
    )
    loaded = load_dev_mock_credentials(_make_test_settings(creds_json=creds_json))
    assert set(loaded.keys()) == {"dev-sender-alpha-a", "dev-sender-alpha-b", "dev-sender-beta-a"}
    assert loaded["dev-sender-alpha-a"].integration_id == INT_ALPHA_A_ID
    assert loaded["dev-sender-alpha-b"].source_code == "mock_partner_b"
    assert loaded["dev-sender-beta-a"].tenant_id == TENANT_BETA_ID


# =============================================================================
# PART B — LIVE POSTGRESQL INTEGRATION TESTS (Stage 3-B ONLY — NOT RUN IN 3-A)
# =============================================================================


async def _provision_live_slice3_sandbox(
    session_factory: async_sessionmaker,
    *,
    create_source_config: bool = True,
) -> dict[str, Any]:
    """
    Creates isolated per-test synthetic Tenant Alpha/Beta, unique DeliveryPartners,
    Integrations, and (optionally) `source_configs` on isolated `ordura_test` (port 15432).
    """
    tag = uuid.uuid4().hex[:10]
    code_a = f"mock_pa_{tag}"
    code_b = f"mock_pb_{tag}"
    async with session_factory() as session:
        async with session.begin():
            await switch_to_app_role(session)
            await set_platform_admin_context(session, enforce_role=False)

            t_alpha = uuid.UUID(
                str(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO public.tenants (name, slug, is_active) "
                                "VALUES (:n, :s, true) RETURNING id"
                            ),
                            {"n": f"Live Alpha {tag}", "s": f"live-alpha-{tag}"},
                        )
                    ).scalar_one()
                )
            )
            t_beta = uuid.UUID(
                str(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO public.tenants (name, slug, is_active) "
                                "VALUES (:n, :s, true) RETURNING id"
                            ),
                            {"n": f"Live Beta {tag}", "s": f"live-beta-{tag}"},
                        )
                    ).scalar_one()
                )
            )
            dp_a = uuid.UUID(
                str(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
                                "VALUES (:n, :c, 'mock_partner_a', true) RETURNING id"
                            ),
                            {"n": f"Partner A {tag}", "c": code_a},
                        )
                    ).scalar_one()
                )
            )
            dp_b = uuid.UUID(
                str(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
                                "VALUES (:n, :c, 'mock_partner_b', true) RETURNING id"
                            ),
                            {"n": f"Partner B {tag}", "c": code_b},
                        )
                    ).scalar_one()
                )
            )

            if create_source_config:
                await session.execute(
                    text(
                        "INSERT INTO public.source_configs "
                        "(source_id, freshness_mode, require_freshness_token, latest_snapshot_guaranteed, declared_timezone) "
                        "VALUES (:sid, 'VERSION', true, true, NULL)"
                    ),
                    {"sid": dp_a},
                )
                await session.execute(
                    text(
                        "INSERT INTO public.source_configs "
                        "(source_id, freshness_mode, require_freshness_token, latest_snapshot_guaranteed, declared_timezone) "
                        "VALUES (:sid, 'UPDATED_AT', false, true, 'Asia/Riyadh')"
                    ),
                    {"sid": dp_b},
                )

            await set_config_param(session, SETTING_PLATFORM_ADMIN, "false")
            await set_tenant_context(session, t_alpha, enforce_role=False)
            int_alpha_a = uuid.UUID(
                str(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO public.integrations (tenant_id, source_id, is_active) "
                                "VALUES (:tid, :sid, true) RETURNING id"
                            ),
                            {"tid": t_alpha, "sid": dp_a},
                        )
                    ).scalar_one()
                )
            )
            int_alpha_b = uuid.UUID(
                str(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO public.integrations (tenant_id, source_id, is_active) "
                                "VALUES (:tid, :sid, true) RETURNING id"
                            ),
                            {"tid": t_alpha, "sid": dp_b},
                        )
                    ).scalar_one()
                )
            )
            await set_tenant_context(session, t_beta, enforce_role=False)
            int_beta_a = uuid.UUID(
                str(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO public.integrations (tenant_id, source_id, is_active) "
                                "VALUES (:tid, :sid, true) RETURNING id"
                            ),
                            {"tid": t_beta, "sid": dp_a},
                        )
                    ).scalar_one()
                )
            )

    creds = json.dumps(
        {
            f"snd-aa-{tag}": {
                "tenant_id": str(t_alpha),
                "integration_id": str(int_alpha_a),
                "source_code": code_a,
                "dev_secret": SECRET_ALPHA_A,
            },
            f"snd-ab-{tag}": {
                "tenant_id": str(t_alpha),
                "integration_id": str(int_alpha_b),
                "source_code": code_b,
                "dev_secret": SECRET_ALPHA_B,
            },
            f"snd-ba-{tag}": {
                "tenant_id": str(t_beta),
                "integration_id": str(int_beta_a),
                "source_code": code_a,
                "dev_secret": SECRET_BETA_A,
            },
        }
    )
    return {
        "tag": tag,
        "code_a": code_a,
        "code_b": code_b,
        "tenant_alpha": t_alpha,
        "tenant_beta": t_beta,
        "dp_a": dp_a,
        "dp_b": dp_b,
        "int_alpha_a": int_alpha_a,
        "int_alpha_b": int_alpha_b,
        "int_beta_a": int_beta_a,
        "sender_aa": f"snd-aa-{tag}",
        "sender_ab": f"snd-ab-{tag}",
        "sender_ba": f"snd-ba-{tag}",
        "creds_json": creds,
    }


async def test_live_slice3_t1_ingest_both_partners_and_timezone_lock_ud_p2_05(app_db_url: str):
    """
    Live Stage 3-B: Verifies T1 ingestion (`202`) for both mock partners via the single route
    `/api/v1/ingest/{source_code}`, verifies atomic `raw_events` + `processing_jobs(QUEUED)`,
    verifies zero sensitive headers persisted in `filtered_headers`, and verifies first raw event
    triggers the `UD-P2-05` `declared_timezone` immutability lock in PostgreSQL.
    """
    engine = create_role_async_engine(app_db_url, testing=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        sb = await _provision_live_slice3_sandbox(session_factory, create_source_config=True)
        cfg = _make_test_settings(creds_json=sb["creds_json"])
        service = IntakeService(
            session_factory=session_factory,
            settings_provider=lambda: cfg,
            rate_limiter=ProcessLocalRateLimiter(),
        )
        app.dependency_overrides[get_intake_service] = lambda: service
        try:
            async with httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                ts_now = int(datetime.now(timezone.utc).timestamp())
                body_a = json.dumps(
                    sender_a.build_partner_a_order_upsert_payload(
                        event_id=f"live-a-{sb['tag']}", order_ref=f"ORD-LIVE-{sb['tag']}"
                    )
                ).encode("utf-8")
                path_a = f"/api/v1/ingest/{sb['code_a']}"
                sig_a = compute_dev_auth_signature(
                    dev_secret=SECRET_ALPHA_A,
                    sender_id=sb["sender_aa"],
                    method="POST",
                    request_target=path_a,
                    timestamp=ts_now,
                    delivery_id=f"deliv-a-{sb['tag']}",
                    raw_body=body_a,
                )
                r_a = await client.post(
                    path_a,
                    content=body_a,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer must-strip-live",
                        HEADER_DEV_SENDER: sb["sender_aa"],
                        HEADER_TIMESTAMP: str(ts_now),
                        HEADER_DELIVERY_ID: f"deliv-a-{sb['tag']}",
                        HEADER_SIGNATURE: sig_a,
                    },
                )
                assert r_a.status_code == 202
                raw_id_a = uuid.UUID(r_a.json()["raw_event_id"])

                body_b = json.dumps(
                    sender_b.build_partner_b_ticket_upsert_payload(
                        ticket_no=f"TKT-LIVE-{sb['tag']}"
                    )
                ).encode("utf-8")
                path_b = f"/api/v1/ingest/{sb['code_b']}"
                sig_b = compute_dev_auth_signature(
                    dev_secret=SECRET_ALPHA_B,
                    sender_id=sb["sender_ab"],
                    method="POST",
                    request_target=path_b,
                    timestamp=ts_now,
                    delivery_id=f"deliv-b-{sb['tag']}",
                    raw_body=body_b,
                )
                r_b = await client.post(
                    path_b,
                    content=body_b,
                    headers={
                        "Content-Type": "application/json",
                        HEADER_DEV_SENDER: sb["sender_ab"],
                        HEADER_TIMESTAMP: str(ts_now),
                        HEADER_DELIVERY_ID: f"deliv-b-{sb['tag']}",
                        HEADER_SIGNATURE: sig_b,
                    },
                )
                assert r_b.status_code == 202
                raw_id_b = uuid.UUID(r_b.json()["raw_event_id"])

            # Verify DB persistence & filtered_headers & UD-P2-05 lock
            async with session_factory() as session:
                async with session.begin():
                    await switch_to_app_role(session)
                    await set_tenant_context(session, sb["tenant_alpha"], enforce_role=False)
                    row_a = (
                        await session.execute(
                            text(
                                "SELECT derived_state, filtered_headers, rejected_jobs_count "
                                "FROM public.raw_events WHERE id = :id"
                            ),
                            {"id": raw_id_a},
                        )
                    ).mappings().one()
                    assert row_a["derived_state"] == "RECEIVED"
                    assert row_a["rejected_jobs_count"] == 0
                    assert "authorization" not in row_a["filtered_headers"]
                    assert "x-ordura-signature" not in row_a["filtered_headers"]
                    assert "x-ordura-dev-sender" not in row_a["filtered_headers"]

                    jobs_count = (
                        await session.execute(
                            text(
                                "SELECT count(*) FROM public.processing_jobs "
                                "WHERE raw_event_id IN (:a, :b) AND job_type = 'PARSE_RAW' AND state = 'QUEUED'"
                            ),
                            {"a": raw_id_a, "b": raw_id_b},
                        )
                    ).scalar_one()
                    assert jobs_count == 2

            # UD-P2-05: mutating declared_timezone AFTER first raw_event MUST fail physically
            async with session_factory() as session:
                with pytest.raises(Exception):
                    async with session.begin():
                        await switch_to_app_role(session)
                        await set_platform_admin_context(session, enforce_role=False)
                        await session.execute(
                            text(
                                "UPDATE public.source_configs SET declared_timezone = 'UTC' "
                                "WHERE source_id = :sid"
                            ),
                            {"sid": sb["dp_a"]},
                        )
        finally:
            app.dependency_overrides.pop(get_intake_service, None)
    finally:
        await engine.dispose()


async def test_live_slice3_source_config_readiness_gate_503_zero_rows_then_202(app_db_url: str):
    """
    Live Stage 3-B: Verifies missing `source_configs` rejects intake with
    `503 SOURCE_CONFIG_NOT_READY` and 0 rows in `raw_events`/`processing_jobs`,
    then succeeds with `202` once `source_configs` is provisioned prior to first raw event.
    """
    engine = create_role_async_engine(app_db_url, testing=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        sb = await _provision_live_slice3_sandbox(session_factory, create_source_config=False)
        cfg = _make_test_settings(creds_json=sb["creds_json"])
        service = IntakeService(
            session_factory=session_factory,
            settings_provider=lambda: cfg,
            rate_limiter=ProcessLocalRateLimiter(),
        )
        app.dependency_overrides[get_intake_service] = lambda: service
        try:
            async with httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                ts_now = int(datetime.now(timezone.utc).timestamp())
                path_a = f"/api/v1/ingest/{sb['code_a']}"
                body = b'{"readiness":"check"}'
                sig = compute_dev_auth_signature(
                    dev_secret=SECRET_ALPHA_A,
                    sender_id=sb["sender_aa"],
                    method="POST",
                    request_target=path_a,
                    timestamp=ts_now,
                    delivery_id=f"deliv-ready-{sb['tag']}",
                    raw_body=body,
                )
                hdrs = {
                    "Content-Type": "application/json",
                    HEADER_DEV_SENDER: sb["sender_aa"],
                    HEADER_TIMESTAMP: str(ts_now),
                    HEADER_DELIVERY_ID: f"deliv-ready-{sb['tag']}",
                    HEADER_SIGNATURE: sig,
                }
                r503 = await client.post(path_a, content=body, headers=hdrs)
                assert r503.status_code == 503
                assert r503.json() == {
                    "status": "UNAVAILABLE",
                    "reason_code": "SOURCE_CONFIG_NOT_READY",
                }

                # Confirm 0 rows written
                async with session_factory() as session:
                    async with session.begin():
                        await switch_to_app_role(session)
                        await set_tenant_context(session, sb["tenant_alpha"], enforce_role=False)
                        cnt = (
                            await session.execute(
                                text("SELECT count(*) FROM public.raw_events WHERE integration_id = :iid"),
                                {"iid": sb["int_alpha_a"]},
                            )
                        ).scalar_one()
                        assert cnt == 0

                # Provision SourceConfig BEFORE first raw event -> now succeeds 202
                async with session_factory() as session:
                    async with session.begin():
                        await switch_to_app_role(session)
                        await set_platform_admin_context(session, enforce_role=False)
                        await session.execute(
                            text(
                                "INSERT INTO public.source_configs "
                                "(source_id, freshness_mode, require_freshness_token, latest_snapshot_guaranteed, declared_timezone) "
                                "VALUES (:sid, 'VERSION', true, true, NULL)"
                            ),
                            {"sid": sb["dp_a"]},
                        )

                r202 = await client.post(path_a, content=body, headers=hdrs)
                assert r202.status_code == 202
        finally:
            app.dependency_overrides.pop(get_intake_service, None)
    finally:
        await engine.dispose()


async def test_live_slice3_t1r_malformed_json_utf8_and_depth_65_400_and_counter_once(app_db_url: str):
    """
    Live Stage 3-B (`T02`): Verifies malformed JSON, invalid UTF-8, and depth 65 all execute T1r:
    `400 Bad Request (MALFORMED_JSON)`, `raw_events.rejected_jobs_count == 1`, and terminal
    `PARSE_RAW` job in `REJECTED / MALFORMED_JSON / REJECTED_PARSE` with `terminal_at IS NOT NULL`.
    """
    engine = create_role_async_engine(app_db_url, testing=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        sb = await _provision_live_slice3_sandbox(session_factory, create_source_config=True)
        cfg = _make_test_settings(creds_json=sb["creds_json"])
        service = IntakeService(
            session_factory=session_factory,
            settings_provider=lambda: cfg,
            rate_limiter=ProcessLocalRateLimiter(),
        )
        app.dependency_overrides[get_intake_service] = lambda: service
        try:
            async with httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                ts_now = int(datetime.now(timezone.utc).timestamp())
                path_a = f"/api/v1/ingest/{sb['code_a']}"
                for idx, bad_payload in enumerate(
                    (b'{"broken":', b"\xff\xfe\xfd", (b"[" * 65) + b"1" + (b"]" * 65))
                ):
                    did = f"deliv-t1r-{sb['tag']}-{idx}"
                    sig = compute_dev_auth_signature(
                        dev_secret=SECRET_ALPHA_A,
                        sender_id=sb["sender_aa"],
                        method="POST",
                        request_target=path_a,
                        timestamp=ts_now,
                        delivery_id=did,
                        raw_body=bad_payload,
                    )
                    resp = await client.post(
                        path_a,
                        content=bad_payload,
                        headers={
                            "Content-Type": "application/json",
                            HEADER_DEV_SENDER: sb["sender_aa"],
                            HEADER_TIMESTAMP: str(ts_now),
                            HEADER_DELIVERY_ID: did,
                            HEADER_SIGNATURE: sig,
                        },
                    )
                    assert resp.status_code == 400
                    assert resp.json()["reason_code"] == "MALFORMED_JSON"
                    rid = uuid.UUID(resp.json()["raw_event_id"])

                    async with session_factory() as session:
                        async with session.begin():
                            await switch_to_app_role(session)
                            await set_tenant_context(session, sb["tenant_alpha"], enforce_role=False)
                            re_row = (
                                await session.execute(
                                    text(
                                        "SELECT derived_state, final_reason, rejected_jobs_count "
                                        "FROM public.raw_events WHERE id = :id"
                                    ),
                                    {"id": rid},
                                )
                            ).mappings().one()
                            assert re_row["derived_state"] == "REJECTED"
                            assert re_row["final_reason"] == "MALFORMED_JSON"
                            assert re_row["rejected_jobs_count"] == 1

                            job_row = (
                                await session.execute(
                                    text(
                                        "SELECT state, reason_code, last_outcome, terminal_at "
                                        "FROM public.processing_jobs WHERE raw_event_id = :id"
                                    ),
                                    {"id": rid},
                                )
                            ).mappings().one()
                            assert job_row["state"] == "REJECTED"
                            assert job_row["reason_code"] == "MALFORMED_JSON"
                            assert job_row["last_outcome"] == "REJECTED_PARSE"
                            assert job_row["terminal_at"] is not None
        finally:
            app.dependency_overrides.pop(get_intake_service, None)
    finally:
        await engine.dispose()


async def test_live_slice3_auth_401_size_413_media_415_ratelimit_429_zero_rows(app_db_url: str):
    """Live Stage 3-B: Verifies 401, 413, 415, and 429 leave 0 rows in `raw_events`/`processing_jobs`."""
    engine = create_role_async_engine(app_db_url, testing=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        sb = await _provision_live_slice3_sandbox(session_factory, create_source_config=True)
        cfg = _make_test_settings(creds_json=sb["creds_json"], rate_limit_max=1, rate_limit_window=60)
        service = IntakeService(
            session_factory=session_factory,
            settings_provider=lambda: cfg,
            rate_limiter=ProcessLocalRateLimiter(),
        )
        app.dependency_overrides[get_intake_service] = lambda: service
        try:
            async with httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                path_a = f"/api/v1/ingest/{sb['code_a']}"
                ts_now = int(datetime.now(timezone.utc).timestamp())

                assert (await client.post(path_a, content=b"{}", headers={"Content-Type": "text/plain"})).status_code == 415
                assert (
                    await client.post(
                        path_a,
                        content=b"{" + (b" " * 262143) + b"}",
                        headers={"Content-Type": "application/json"},
                    )
                ).status_code == 413
                assert (
                    await client.post(
                        path_a,
                        content=b"{}",
                        headers={
                            "Content-Type": "application/json",
                            HEADER_DEV_SENDER: sb["sender_aa"],
                            HEADER_TIMESTAMP: str(ts_now),
                            HEADER_DELIVERY_ID: "bad-sig-1",
                            HEADER_SIGNATURE: "0" * 64,
                        },
                    )
                ).status_code == 401

                # First valid request succeeds (1 row); second immediately hits 429 (still 1 row)
                body = b'{"ok":true}'
                sig = compute_dev_auth_signature(
                    dev_secret=SECRET_ALPHA_A,
                    sender_id=sb["sender_aa"],
                    method="POST",
                    request_target=path_a,
                    timestamp=ts_now,
                    delivery_id=f"rl-1-{sb['tag']}",
                    raw_body=body,
                )
                hdrs = {
                    "Content-Type": "application/json",
                    HEADER_DEV_SENDER: sb["sender_aa"],
                    HEADER_TIMESTAMP: str(ts_now),
                    HEADER_DELIVERY_ID: f"rl-1-{sb['tag']}",
                    HEADER_SIGNATURE: sig,
                }
                assert (await client.post(path_a, content=body, headers=hdrs)).status_code == 202
                r429 = await client.post(path_a, content=body, headers=hdrs)
                assert r429.status_code == 429
                assert int(r429.headers["Retry-After"]) >= 1

                async with session_factory() as session:
                    async with session.begin():
                        await switch_to_app_role(session)
                        await set_tenant_context(session, sb["tenant_alpha"], enforce_role=False)
                        cnt = (
                            await session.execute(
                                text("SELECT count(*) FROM public.raw_events WHERE integration_id = :iid"),
                                {"iid": sb["int_alpha_a"]},
                            )
                        ).scalar_one()
                        assert cnt == 1
        finally:
            app.dependency_overrides.pop(get_intake_service, None)
    finally:
        await engine.dispose()


async def test_live_slice3_idm5_sequential_and_10x_concurrent_dedup_t03(app_db_url: str):
    """
    Live Stage 3-B (`T03` / `IDM-5`): Submits 10 concurrent signed retries (including varied
    timestamps with valid HMACs) and sequential retries -> proves exactly 1 `raw_events` row
    and 1 `processing_jobs` row with identical `raw_event_id` across all responses.
    """
    engine = create_role_async_engine(app_db_url, testing=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        sb = await _provision_live_slice3_sandbox(session_factory, create_source_config=True)
        cfg = _make_test_settings(creds_json=sb["creds_json"], rate_limit_enabled=False)
        service = IntakeService(
            session_factory=session_factory,
            settings_provider=lambda: cfg,
            rate_limiter=ProcessLocalRateLimiter(),
        )
        app.dependency_overrides[get_intake_service] = lambda: service
        try:
            async with httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                path_a = f"/api/v1/ingest/{sb['code_a']}"
                base_ts = int(datetime.now(timezone.utc).timestamp())
                body = b'{"idm5":"concurrent-10x"}'
                did = f"deliv-10x-{sb['tag']}"

                async def _send_one(offset: int) -> httpx.Response:
                    ts = base_ts + offset
                    sig = compute_dev_auth_signature(
                        dev_secret=SECRET_ALPHA_A,
                        sender_id=sb["sender_aa"],
                        method="POST",
                        request_target=path_a,
                        timestamp=ts,
                        delivery_id=did,
                        raw_body=body,
                    )
                    return await client.post(
                        path_a,
                        content=body,
                        headers={
                            "Content-Type": "application/json",
                            HEADER_DEV_SENDER: sb["sender_aa"],
                            HEADER_TIMESTAMP: str(ts),
                            HEADER_DELIVERY_ID: did,
                            HEADER_SIGNATURE: sig,
                        },
                    )

                responses = await asyncio.gather(*[_send_one(i) for i in range(10)])
                assert all(r.status_code == 202 for r in responses)
                ids = {r.json()["raw_event_id"] for r in responses}
                assert len(ids) == 1
                the_id = uuid.UUID(next(iter(ids)))

                # Sequential retry with newer timestamp -> same raw_event_id
                seq_resp = await _send_one(25)
                assert seq_resp.status_code == 202
                assert uuid.UUID(seq_resp.json()["raw_event_id"]) == the_id

                async with session_factory() as session:
                    async with session.begin():
                        await switch_to_app_role(session)
                        await set_tenant_context(session, sb["tenant_alpha"], enforce_role=False)
                        re_cnt = (
                            await session.execute(
                                text("SELECT count(*) FROM public.raw_events WHERE integration_id = :iid"),
                                {"iid": sb["int_alpha_a"]},
                            )
                        ).scalar_one()
                        job_cnt = (
                            await session.execute(
                                text("SELECT count(*) FROM public.processing_jobs WHERE raw_event_id = :rid"),
                                {"rid": the_id},
                            )
                        ).scalar_one()
                        assert re_cnt == 1
                        assert job_cnt == 1
        finally:
            app.dependency_overrides.pop(get_intake_service, None)
    finally:
        await engine.dispose()


async def test_live_slice3_t01_db_failure_rollback_503_and_i1_zero(app_db_url: str):
    """
    Live Stage 3-B (`T01` / `I1 = 0`): Injects a DB failure right after `raw_events` INSERT
    inside `T1` -> verifies full PostgreSQL `ROLLBACK`, HTTP `503`, and 0 orphan `raw_events`
    (`I1 = 0`).
    """
    engine = create_role_async_engine(app_db_url, testing=True)
    real_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        sb = await _provision_live_slice3_sandbox(real_factory, create_source_config=True)
        cfg = _make_test_settings(creds_json=sb["creds_json"])

        class _FaultyJobSession:
            def __init__(self, inner: Any) -> None:
                self._inner = inner

            async def __aenter__(self) -> "_FaultyJobSession":
                await self._inner.__aenter__()
                return self

            async def __aexit__(self, et: Any, ev: Any, tb: Any) -> Any:
                return await self._inner.__aexit__(et, ev, tb)

            def begin(self) -> Any:
                return self._inner.begin()

            async def execute(self, stmt: Any, params: Any = None) -> Any:
                if "INSERT INTO public.processing_jobs" in str(stmt):
                    raise OperationalError("INSERT", params, RuntimeError("injected T01 fault"))
                return await self._inner.execute(stmt, params)

        service = IntakeService(
            session_factory=lambda: _FaultyJobSession(real_factory()),
            settings_provider=lambda: cfg,
            rate_limiter=ProcessLocalRateLimiter(),
        )
        app.dependency_overrides[get_intake_service] = lambda: service
        try:
            async with httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                path_a = f"/api/v1/ingest/{sb['code_a']}"
                ts_now = int(datetime.now(timezone.utc).timestamp())
                body = b'{"t01":"rollback"}'
                sig = compute_dev_auth_signature(
                    dev_secret=SECRET_ALPHA_A,
                    sender_id=sb["sender_aa"],
                    method="POST",
                    request_target=path_a,
                    timestamp=ts_now,
                    delivery_id=f"deliv-t01-{sb['tag']}",
                    raw_body=body,
                )
                resp = await client.post(
                    path_a,
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        HEADER_DEV_SENDER: sb["sender_aa"],
                        HEADER_TIMESTAMP: str(ts_now),
                        HEADER_DELIVERY_ID: f"deliv-t01-{sb['tag']}",
                        HEADER_SIGNATURE: sig,
                    },
                )
                assert resp.status_code == 503

            async with real_factory() as session:
                async with session.begin():
                    await switch_to_app_role(session)
                    await set_tenant_context(session, sb["tenant_alpha"], enforce_role=False)
                    orphan_cnt = (
                        await session.execute(
                            text("SELECT count(*) FROM public.raw_events WHERE integration_id = :iid"),
                            {"iid": sb["int_alpha_a"]},
                        )
                    ).scalar_one()
                    assert orphan_cnt == 0
        finally:
            app.dependency_overrides.pop(get_intake_service, None)
    finally:
        await engine.dispose()


async def test_live_slice3_receipt_auth_401_and_cross_tenant_cross_integration_404(app_db_url: str):
    """
    Live Stage 3-B: Verifies `GET /api/v1/ingest/events/{raw_event_id}`:
    - Owner integration reads its own receipt (`200`, exact 8 fields, zero `raw_payload`).
    - Unauthenticated request -> `401`.
    - Cross-Tenant (`Tenant Beta / Int-Beta-A`) -> `404`.
    - Cross-Integration within SAME Tenant (`Tenant Alpha / Int-Alpha-B`) -> `404`.
    """
    engine = create_role_async_engine(app_db_url, testing=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        sb = await _provision_live_slice3_sandbox(session_factory, create_source_config=True)
        cfg = _make_test_settings(creds_json=sb["creds_json"])
        service = IntakeService(
            session_factory=session_factory,
            settings_provider=lambda: cfg,
            rate_limiter=ProcessLocalRateLimiter(),
        )
        app.dependency_overrides[get_intake_service] = lambda: service
        try:
            async with httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                ts_now = int(datetime.now(timezone.utc).timestamp())
                path_a = f"/api/v1/ingest/{sb['code_a']}"
                body = b'{"receipt":"scope-check"}'
                sig_post = compute_dev_auth_signature(
                    dev_secret=SECRET_ALPHA_A,
                    sender_id=sb["sender_aa"],
                    method="POST",
                    request_target=path_a,
                    timestamp=ts_now,
                    delivery_id=f"deliv-rcpt-{sb['tag']}",
                    raw_body=body,
                )
                r_post = await client.post(
                    path_a,
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        HEADER_DEV_SENDER: sb["sender_aa"],
                        HEADER_TIMESTAMP: str(ts_now),
                        HEADER_DELIVERY_ID: f"deliv-rcpt-{sb['tag']}",
                        HEADER_SIGNATURE: sig_post,
                    },
                )
                assert r_post.status_code == 202
                raw_id = r_post.json()["raw_event_id"]
                get_path = f"/api/v1/ingest/events/{raw_id}"

                # 1. Unauthenticated -> 401
                assert (await client.get(get_path)).status_code == 401

                # 2. Owner (Alpha-A) -> 200
                _, hdrs_owner = sender_a.build_signed_receipt_request(
                    sender_id=sb["sender_aa"],
                    dev_secret=SECRET_ALPHA_A,
                    raw_event_id=raw_id,
                    delivery_id=f"get-own-{sb['tag']}",
                    timestamp=ts_now,
                )
                r_own = await client.get(get_path, headers=hdrs_owner)
                assert r_own.status_code == 200
                assert set(r_own.json().keys()) == set(ReceiptResponse.model_fields.keys())

                # 3. Cross-Integration SAME Tenant (Alpha-B) -> 404
                _, hdrs_cross_int = sender_b.build_signed_receipt_request(
                    sender_id=sb["sender_ab"],
                    dev_secret=SECRET_ALPHA_B,
                    raw_event_id=raw_id,
                    delivery_id=f"get-xi-{sb['tag']}",
                    timestamp=ts_now,
                )
                assert (await client.get(get_path, headers=hdrs_cross_int)).status_code == 404

                # 4. Cross-Tenant (Beta-A) -> 404
                _, hdrs_cross_tenant = sender_a.build_signed_receipt_request(
                    sender_id=sb["sender_ba"],
                    dev_secret=SECRET_BETA_A,
                    raw_event_id=raw_id,
                    delivery_id=f"get-xt-{sb['tag']}",
                    timestamp=ts_now,
                )
                assert (await client.get(get_path, headers=hdrs_cross_tenant)).status_code == 404
        finally:
            app.dependency_overrides.pop(get_intake_service, None)
    finally:
        await engine.dispose()
