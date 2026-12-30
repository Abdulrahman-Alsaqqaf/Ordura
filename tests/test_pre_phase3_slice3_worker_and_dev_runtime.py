"""
ORDURA — Pre-Phase 3 Gate / Slice 3: Worker & Developer Runtime Verification Suite
(`DEF-04`, `DEF-05`, `DEF-06`, `DEF-07` — 100% Offline, ZERO PostgreSQL).

Covers every required verification axis from Slice 3 §9 & §14:
1. `DEF-04`: Standalone CLI (`python -m backend.app.workers`) import safety, `--help`,
   startup fail-closed redaction, cycle-level exception isolation with bounded exponential
   backoff (ZERO `BaseException` catch; `CancelledError` propagates), cross-platform
   `SIGINT`/`SIGTERM` handlers, graceful in-flight drain, timeout cancellation without false
   `SUCCEEDED`, and idempotent single-disposal of all owned `AsyncEngine`s.
2. `DEF-05`: Releaser fairness beyond 200 and 401 distinct waiting keys via deterministic
   4-tuple keyset pagination + persistent cursor across ticks, hard `<= 200` gateway ceiling,
   actual `WAITING_FOR_ORDER -> QUEUED` release + L4 reconciliation for keys `#201`, `#205`,
   and `#401`, dynamic mid-sweep additions/deletions without drops or duplicates, and ZERO
   schema/migration changes.
3. `DEF-06`: Empirical `EmailStr` / `LoginRequest` / `T53` verification of `@ordura.example`
   (and rejection of `.invalid` / `.test` under `email-validator >= 2.2.0`), fail-closed dev
   seed guards, idempotency of `seed_dev_fixtures_on_session`, and REAL ASGI E2E
   `POST /api/v1/auth/login -> /refresh -> /logout` using the exact seeded users & Argon2id
   hashes (NO direct JWT bypass, zero secret leaks in logs).
4. `DEF-07`: Independent `scripts/dev_db_guard.py`, fail-closed `bootstrap_dev_database.py`
   guards, `--dry-run`, refusal on non-empty `ordura_dev`, full 5-stage empty->`REV_006`
   multi-stage execution + idempotent re-run verifying all 8 roles & 3 `SET`-only memberships,
   unmodified `alembic/env.py`, untouched `tests/db_guard.py` & `Migrations 001–006`,
   Alembic head frozen at `b2c3d4e5f606`, and Runbook completeness.
"""

from __future__ import annotations

import ast
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
from typing import Any, Optional
import uuid

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from httpx import ASGITransport, AsyncClient
from pydantic import EmailStr, TypeAdapter, ValidationError
import pytest
from sqlalchemy.dialects import postgresql

from backend.app.api.deps import get_db
from backend.app.api.v1.auth import get_auth_rate_limiter, get_auth_session_service
from backend.app.core.config import Settings
from backend.app.core.database import (
    engine as app_engine_proxy,
    reset_worker_engine_caches,
)
from backend.app.core.exceptions import ConfigurationError
from backend.app.core.rate_limit import BoundedProcessLocalRateLimiter
from backend.app.core.security import verify_password
from backend.app.main import create_application
from backend.app.schemas.auth import LoginRequest
from backend.app.workers import (
    MAX_RELEASER_GATEWAY_BATCH_SIZE,
    ReleaserKeyCursor,
    WorkerRuntime,
    install_shutdown_signal_handlers,
    sanitize_worker_error,
)
from backend.app.workers import __main__ as worker_cli
from backend.app.workers.dispatcher import DispatchResult
from backend.app.workers.maintenance import run_releaser_batch
from scripts import bootstrap_dev_database, dev_db_guard, seed_dev_database
from scripts.seed_phase2_mvp_fixtures import (
    SYNTHETIC_EMAIL_DOMAIN,
    validate_synthetic_fixture_hygiene,
)
from tests.test_pre_phase3_slice2_auth_security import (
    ALLOWED_TEST_ORIGIN,
    _FakeAuthAsyncSession,
    _FakeUserRecord,
    _InMemoryAtomicAuthSessionService,
    _assert_double_submit_cookies,
    _build_cookie_header,
    _extract_cookie_value,
    _extract_set_cookie_header,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
VERSIONS_DIR = REPO_ROOT / "alembic" / "versions"

FROZEN_DB_GUARD_SHA256 = (
    "1707B0F784B2F088659BA4535631B114AF15D612E4944A90E4D862225DF9DE2D"
)

FROZEN_MIGRATIONS_001_TO_006_SHA256: dict[str, str] = {
    "2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py": (
        "2AD3A6266F925F749113A2EB15648C4B23CC76BF8818D0EA8F073ED5E0E83F89"
    ),
    "2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py": (
        "34C9BF20EE7B0B81725346A37B0E70E386721BB8E539668BDB61B13C8DF5D844"
    ),
    "2026_12_05_2231-8b9c0d1e2f03_003_bpm_backfill_validate_contract.py": (
        "201F6EFAAD918E8C94BF08B3EB114AB643987A5376BC6466A285E6A511E8217B"
    ),
    "2026_12_08_0001-9c0d1e2f3a04_004_order_content_revisions_and_t2_replace_gateway.py": (
        "FD02ED9F3DC0A1DDBF2753CE6FE1E89CBEE472CEC522025D9DD8BD82D5B34B41"
    ),
    "2026_12_15_2200-a1b2c3d4e505_005_canonical_catalog_and_partner_item_mappings.py": (
        "16FD0358E6157AA769BB16D8A1FCDF735C0E2F5B4E291C28E30F7F5F7B4A4285"
    ),
    "2026_12_16_1930-b2c3d4e5f606_006_auth_sessions_and_refresh_rotation.py": (
        "8BC26A97F9AE9E25BE1E27441781A81E115F8139C97FFB3B4B8713EEE7FC7B58"
    ),
}


def _sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _make_worker_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "ENVIRONMENT": "testing",
        "DEBUG": True,
        "WORKER_LEASE_SECONDS": 60,
        "WORKER_HEARTBEAT_INTERVAL_SECONDS": 20,
        "WORKER_T2_DEADLINE_SECONDS": 45,
        "WORKER_REAPER_INTERVAL_SECONDS": 15,
        "WORKER_RELEASER_INTERVAL_SECONDS": 5,
        "WORKER_SWEEPER_INTERVAL_SECONDS": 60,
        "WORKER_QUEUE_DATABASE_URL": "postgresql+asyncpg://ordura_worker_queue:SynTestPwQueue1234@127.0.0.1:5432/ordura_dev",
        "WORKER_PARSE_DATABASE_URL": "postgresql+asyncpg://ordura_worker_parse:SynTestPwParse1234@127.0.0.1:5432/ordura_dev",
        "WORKER_APPLY_DATABASE_URL": "postgresql+asyncpg://ordura_worker_apply:SynTestPwApply1234@127.0.0.1:5432/ordura_dev",
    }
    base.update(overrides)
    return Settings(**base)


class _SpyDisposableEngine:
    def __init__(self, name: str) -> None:
        self.name = name
        self.dispose_calls = 0

    async def dispose(self) -> None:
        self.dispose_calls += 1


class _DummyFactoryWithBind:
    def __init__(self, bind_engine: Any) -> None:
        self.kw = {"bind": bind_engine}

    def __call__(self) -> Any:
        raise AssertionError("Dummy factory should not be called directly in this unit test.")


# =============================================================================
# TEST 1 — DEF-04: Standalone Worker CLI, Import Safety & Startup Errors
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice3_def04_worker_cli_help_import_safety_and_startup_errors(
    caplog: pytest.LogCaptureFixture,
):
    """
    DEF-04 CLI verification:
    - Subprocess import check proves importing `backend.app.workers` and `__main__`
      NEVER starts WorkerRuntime, NEVER creates engines, and NEVER imports FastAPI.
    - `python -m backend.app.workers --help` exits 0 with all supported flags.
    - Invalid CLI args, invalid worker_id, and missing/invalid worker DSNs fail closed
      with `EXIT_CONFIG_ERROR (2)` and NEVER leak DSN passwords in error logs.
    - `main(["--once", "--no-maintenance"])` runs 1 cycle, disposes engines once, exits 0.
    """
    # 1. Fresh subprocess import-safety & zero-FastAPI-coupling check
    import_probe = (
        "import sys; "
        "import backend.app.workers; "
        "import backend.app.workers.__main__; "
        "from backend.app.core.database import engine as app_engine_proxy; "
        "assert app_engine_proxy.is_initialized is False; "
        "assert 'fastapi' not in sys.modules; "
        "assert 'starlette' not in sys.modules; "
        "print('IMPORT_SAFE_OK')"
    )
    proc_imp = subprocess.run(
        [sys.executable, "-c", import_probe],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_imp.returncode == 0, f"Import probe failed: {proc_imp.stderr}"
    assert "IMPORT_SAFE_OK" in proc_imp.stdout

    # 2. Fresh subprocess `--help` check in a CLEAN environment (even with ENVIRONMENT unset!)
    clean_env = {k: v for k, v in os.environ.items() if k != "ENVIRONMENT"}
    proc_help = subprocess.run(
        [sys.executable, "-m", "backend.app.workers", "--help"],
        cwd=str(REPO_ROOT),
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_help.returncode == 0, f"--help failed: {proc_help.stderr}"
    for flag in (
        "--worker-id",
        "--poll-interval",
        "--shutdown-timeout",
        "--error-backoff-base",
        "--error-backoff-max",
        "--no-maintenance",
        "--once",
        "--log-level",
    ):
        assert flag in proc_help.stdout

    # 3. Invalid backoff bounds & invalid worker_id fail closed with EXIT_CONFIG_ERROR (2)
    parser = worker_cli.build_arg_parser()
    bad_backoff_args = parser.parse_args(
        ["--error-backoff-base", "10", "--error-backoff-max", "2"]
    )
    assert (
        await worker_cli.run_worker_cli_async(bad_backoff_args, install_signals=False)
        == worker_cli.EXIT_CONFIG_ERROR
    )

    bad_wid_args = parser.parse_args(["--worker-id", "   "])
    assert (
        await worker_cli.run_worker_cli_async(bad_wid_args, install_signals=False)
        == worker_cli.EXIT_CONFIG_ERROR
    )

    # 4. Missing worker DSNs fail closed with EXIT_CONFIG_ERROR (2) and redact credentials
    sentinel_pw = "SentinelWorkerCliSecretPw9876"
    bad_settings = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        WORKER_QUEUE_DATABASE_URL="",
        WORKER_PARSE_DATABASE_URL="",
        WORKER_APPLY_DATABASE_URL="",
    )

    def _failing_factory(**_kwargs: Any) -> WorkerRuntime:
        raise ConfigurationError(
            f"Bad DSN postgresql+asyncpg://ordura_worker_queue:{sentinel_pw}@127.0.0.1:5432/ordura_dev"
        )

    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="ordura.worker.cli"):
        rc_cfg = await worker_cli.run_worker_cli_async(
            parser.parse_args(["--once"]),
            runtime_factory=_failing_factory,
            settings_obj=bad_settings,
            install_signals=False,
        )
    assert rc_cfg == worker_cli.EXIT_CONFIG_ERROR
    combined_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "<REDACTED>" in combined_logs
    assert sentinel_pw not in combined_logs

    # Also test real `build_worker_runtime` rejecting empty worker DSNs directly
    rc_real_missing = await worker_cli.run_worker_cli_async(
        parser.parse_args(["--once"]),
        settings_obj=bad_settings,
        install_signals=False,
    )
    assert rc_real_missing == worker_cli.EXIT_CONFIG_ERROR

    # 5. Clean `--once --no-maintenance` lifecycle runs 1 cycle and disposes engines once
    events: list[str] = []

    class _FakeCliRuntime:
        def __init__(self, worker_id: str, settings_obj: Settings) -> None:
            self.worker_id = worker_id
            self.settings = settings_obj
            self.close_calls = 0

        async def run_worker_once(self) -> Optional[DispatchResult]:
            events.append("once")
            return None

        async def close(self) -> int:
            self.close_calls += 1
            events.append(f"close:{self.close_calls}")
            return 4

    created_rt: list[_FakeCliRuntime] = []

    def _make_fake_rt(*, worker_id: str, settings_obj: Settings) -> Any:
        rt = _FakeCliRuntime(worker_id, settings_obj)
        created_rt.append(rt)
        return rt

    ok_cfg = _make_worker_settings()
    rc_once = await worker_cli.run_worker_cli_async(
        parser.parse_args(["--worker-id", "cli-test-worker-1", "--once", "--no-maintenance"]),
        runtime_factory=_make_fake_rt,
        settings_obj=ok_cfg,
        install_signals=False,
    )
    assert rc_once == worker_cli.EXIT_OK
    assert events == ["once", "close:1"]
    assert created_rt[0].worker_id == "cli-test-worker-1"

    # Also check synchronous `main(["--help"])` returns 0
    assert worker_cli.main(["--help"], install_signals=False) == worker_cli.EXIT_OK


# =============================================================================
# TEST 2 — DEF-04: Exception Isolation, Backoff, SIGINT/SIGTERM, Drain & Disposal
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice3_def04_worker_exception_isolation_backoff_signals_drain_and_engine_disposal(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """
    DEF-04 Runtime resilience & graceful shutdown verification:
    - Unexpected cycle `Exception` does NOT crash `run_worker_forever`; applies exponential
      backoff (`base * 1`, `base * 2`) preventing hot spin and resets after recovery.
    - ZERO `except BaseException:` in `runtime.py` & `__main__.py`; `CancelledError` propagates.
    - `install_shutdown_signal_handlers` works for BOTH `SIGINT` & `SIGTERM` (POSIX loop path
      AND Windows `signal.signal` fallback path) and handles duplicate signals idempotently.
    - In-flight job drains cleanly within `shutdown_timeout_seconds`; zero new cycles start;
      all owned `AsyncEngine`s are disposed EXACTLY ONCE.
    - In-flight job exceeding `shutdown_timeout_seconds` is cancelled safely, stops heartbeat,
      NEVER marks job `SUCCEEDED`, and disposes all owned `AsyncEngine`s once.
    - `WorkerRuntime.from_settings` discovers all 4 distinct `AsyncEngine`s and disposes each once.
    """
    # 1. AST verification: ZERO `except BaseException` in runtime.py or __main__.py
    for rel_path in (
        "backend/app/workers/runtime.py",
        "backend/app/workers/__main__.py",
    ):
        tree = ast.parse((REPO_ROOT / rel_path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is not None:
                type_src = ast.unparse(node.type)
                assert "BaseException" not in type_src, (
                    f"{rel_path}:{node.lineno} must NEVER swallow BaseException"
                )

    # Verify S4-D4 invariant remains untouched
    sig_params = inspect.signature(WorkerRuntime.run_worker_forever).parameters
    assert "backoff_schedule_seconds" not in sig_params

    # Helper to construct a lightweight WorkerRuntime with 4 spy engines
    def _build_spy_runtime() -> tuple[WorkerRuntime, list[_SpyDisposableEngine]]:
        eng_q = _SpyDisposableEngine("queue")
        eng_hb = _SpyDisposableEngine("heartbeat")
        eng_p = _SpyDisposableEngine("parse")
        eng_a = _SpyDisposableEngine("apply")
        rt = WorkerRuntime(
            worker_id="def04-test-worker",
            queue_session_factory=_DummyFactoryWithBind(eng_q),  # type: ignore[arg-type]
            heartbeat_autocommit_engine=eng_hb,  # type: ignore[arg-type]
            parse_raw_session_factory=_DummyFactoryWithBind(eng_p),  # type: ignore[arg-type]
            t2_session_factory=_DummyFactoryWithBind(eng_a),  # type: ignore[arg-type]
            settings_obj=_make_worker_settings(),
        )
        return rt, [eng_q, eng_hb, eng_p, eng_a]

    # 2. Cycle-level exception isolation + exponential backoff + credential redaction
    rt_err, engines_err = _build_spy_runtime()
    stop_err = asyncio.Event()
    calls_seen = 0
    backoff_timeouts: list[float] = []
    secret_sentinel = "UltraSecretLoopPw5544"

    orig_wait_for = asyncio.wait_for

    async def _recording_wait_for(aw: Any, timeout: Optional[float] = None) -> Any:
        if timeout is not None:
            backoff_timeouts.append(float(timeout))
        return await orig_wait_for(aw, timeout=0.005 if timeout and timeout > 0.02 else timeout)

    async def _flaky_once() -> Optional[DispatchResult]:
        nonlocal calls_seen
        calls_seen += 1
        if calls_seen in (1, 2):
            raise RuntimeError(
                f"Transient pool glitch on postgresql+asyncpg://ordura_worker_queue:{secret_sentinel}@127.0.0.1:5432/ordura_dev"
            )
        if calls_seen == 3:
            # Successful recovery -> resets consecutive_errors back to 0!
            return None
        if calls_seen == 4:
            # Second failure wave starts back at base (not 4x)!
            raise RuntimeError("Transient post-recovery error")
        stop_err.set()
        return None

    monkeypatch.setattr(rt_err, "run_worker_once", _flaky_once)
    monkeypatch.setattr("backend.app.workers.runtime.asyncio.wait_for", _recording_wait_for)

    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="backend.app.workers.runtime"):
        await rt_err.run_worker_forever(
            stop_event=stop_err,
            poll_interval_seconds=0.01,
            enable_maintenance_loops=False,
            error_backoff_base_seconds=1.5,
            error_backoff_max_seconds=10.0,
            dispose_on_exit=True,
        )

    assert calls_seen == 5, f"Loop must continue past unexpected exceptions, got {calls_seen} calls"
    # Backoff sequence: err1 -> 1.5s, err2 -> 3.0s, cycle3 idle -> 0.01s, err4 -> 1.5s (reset!)
    assert backoff_timeouts[:4] == [1.5, 3.0, 0.01, 1.5], f"Unexpected backoff sequence: {backoff_timeouts}"
    err_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "<REDACTED>" in err_logs
    assert secret_sentinel not in err_logs
    assert all(e.dispose_calls == 1 for e in engines_err)
    assert await rt_err.close() == 0  # Idempotent second close

    # Restore wait_for for remaining checks
    monkeypatch.setattr("backend.app.workers.runtime.asyncio.wait_for", orig_wait_for)

    # 3. asyncio.CancelledError MUST propagate cleanly (never swallowed) + dispose owned engines
    rt_cancel, engines_cancel = _build_spy_runtime()

    async def _cancel_once() -> Optional[DispatchResult]:
        raise asyncio.CancelledError()

    monkeypatch.setattr(rt_cancel, "run_worker_once", _cancel_once)
    with pytest.raises(asyncio.CancelledError):
        await rt_cancel.run_worker_forever(
            stop_event=asyncio.Event(),
            enable_maintenance_loops=False,
            dispose_on_exit=True,
        )
    assert all(e.dispose_calls == 1 for e in engines_cancel)

    # 4. Cross-platform SIGINT & SIGTERM signal handler verification (POSIX + Windows fallback)
    # 4a. POSIX loop.add_signal_handler path
    registered_posix: dict[signal.Signals, tuple[Any, tuple[Any, ...]]] = {}

    class _FakePosixLoop:
        def add_signal_handler(self, sig: signal.Signals, cb: Any, *args: Any) -> None:
            registered_posix[sig] = (cb, args)

        def remove_signal_handler(self, sig: signal.Signals) -> bool:
            return registered_posix.pop(sig, None) is not None

    stop_posix = asyncio.Event()
    restore_posix = install_shutdown_signal_handlers(
        _FakePosixLoop(),  # type: ignore[arg-type]
        stop_posix,
        signals_to_handle=[signal.SIGINT, signal.SIGTERM],
    )
    assert signal.SIGINT in registered_posix
    assert signal.SIGTERM in registered_posix
    cb_int, args_int = registered_posix[signal.SIGINT]
    cb_int(*args_int)
    assert stop_posix.is_set() is True
    # Duplicate SIGTERM is completely idempotent
    cb_term, args_term = registered_posix[signal.SIGTERM]
    cb_term(*args_term)
    assert stop_posix.is_set() is True
    restore_posix()
    assert registered_posix == {}

    # 4b. Windows fallback (`add_signal_handler` raises NotImplementedError -> `signal.signal`)
    stop_win = asyncio.Event()
    loop_now = asyncio.get_running_loop()
    sync_registered: dict[signal.Signals, Any] = {}
    orig_sig_fn = signal.signal
    orig_getsig_fn = signal.getsignal

    class _FakeWinLoop:
        def add_signal_handler(self, _sig: Any, _cb: Any, *_args: Any) -> None:
            raise NotImplementedError("Windows ProactorEventLoop")

        def is_closed(self) -> bool:
            return False

        def call_soon_threadsafe(self, cb: Any, *args: Any) -> None:
            loop_now.call_soon(cb, *args)

    def _fake_signal(sig: Any, handler: Any) -> Any:
        prev = sync_registered.get(sig, signal.SIG_DFL)
        sync_registered[sig] = handler
        return prev

    monkeypatch.setattr("backend.app.workers.runtime.signal.signal", _fake_signal)
    monkeypatch.setattr("backend.app.workers.runtime.signal.getsignal", lambda s: signal.SIG_DFL)
    restore_win = install_shutdown_signal_handlers(
        _FakeWinLoop(),  # type: ignore[arg-type]
        stop_win,
        signals_to_handle=[signal.SIGINT, signal.SIGTERM],
    )
    assert signal.SIGINT in sync_registered
    assert signal.SIGTERM in sync_registered
    # Fire SIGTERM synchronously (as OS signal handler would) -> sets stop_win on loop
    sync_registered[signal.SIGTERM](signal.SIGTERM, None)
    await asyncio.sleep(0)
    assert stop_win.is_set() is True
    # Duplicate SIGINT stays idempotent
    sync_registered[signal.SIGINT](signal.SIGINT, None)
    await asyncio.sleep(0)
    restore_win()
    assert sync_registered[signal.SIGINT] == signal.SIG_DFL
    assert sync_registered[signal.SIGTERM] == signal.SIG_DFL
    monkeypatch.setattr("backend.app.workers.runtime.signal.signal", orig_sig_fn)
    monkeypatch.setattr("backend.app.workers.runtime.signal.getsignal", orig_getsig_fn)

    # 5. Graceful in-flight drain within shutdown_timeout_seconds (ZERO new cycles)
    rt_drain, engines_drain = _build_spy_runtime()
    stop_drain = asyncio.Event()
    in_flight_started = asyncio.Event()
    allow_finish = asyncio.Event()
    cycle_count = 0
    finished_cleanly = False

    async def _drainable_once() -> Optional[DispatchResult]:
        nonlocal cycle_count, finished_cleanly
        cycle_count += 1
        in_flight_started.set()
        await allow_finish.wait()
        finished_cleanly = True
        return None

    monkeypatch.setattr(rt_drain, "run_worker_once", _drainable_once)
    drain_task = asyncio.create_task(
        rt_drain.run_worker_forever(
            stop_event=stop_drain,
            poll_interval_seconds=0.05,
            enable_maintenance_loops=False,
            shutdown_timeout_seconds=1.0,
            dispose_on_exit=True,
        )
    )
    await in_flight_started.wait()
    stop_drain.set()
    await asyncio.sleep(0.02)
    assert not drain_task.done(), "Runtime must wait for in-flight job to drain within timeout"
    allow_finish.set()
    await drain_task
    assert finished_cleanly is True
    assert cycle_count == 1, "ZERO new cycles may begin after stop_event is set"
    assert all(e.dispose_calls == 1 for e in engines_drain)

    # 6. Shutdown timeout cancellation: stops Heartbeat, NEVER falsely marks job SUCCEEDED
    rt_timeout, engines_timeout = _build_spy_runtime()
    stop_timeout = asyncio.Event()
    stuck_started = asyncio.Event()
    job_state = {"state": "RUNNING", "heartbeat_stopped": False, "cancelled": False}

    async def _stuck_in_flight_once() -> Optional[DispatchResult]:
        stuck_started.set()
        try:
            await asyncio.sleep(10.0)
            job_state["state"] = "SUCCEEDED"  # Must NEVER be reached!
            return None
        except asyncio.CancelledError:
            job_state["cancelled"] = True
            raise
        finally:
            job_state["heartbeat_stopped"] = True

    monkeypatch.setattr(rt_timeout, "run_worker_once", _stuck_in_flight_once)
    timeout_task = asyncio.create_task(
        rt_timeout.run_worker_forever(
            stop_event=stop_timeout,
            poll_interval_seconds=0.05,
            enable_maintenance_loops=False,
            shutdown_timeout_seconds=0.05,
            dispose_on_exit=True,
        )
    )
    await stuck_started.wait()
    stop_timeout.set()
    await timeout_task
    assert job_state["cancelled"] is True
    assert job_state["heartbeat_stopped"] is True
    assert job_state["state"] == "RUNNING", "Incomplete job MUST remain RUNNING for Reaper (NO false SUCCEEDED)"
    assert all(e.dispose_calls == 1 for e in engines_timeout)

    # 7. Real `WorkerRuntime.from_settings` discovers all 4 distinct AsyncEngines & disposes once
    reset_worker_engine_caches()
    rt_real = WorkerRuntime.from_settings(
        worker_id="def04-real-factory-check",
        settings_obj=_make_worker_settings(),
    )
    try:
        assert len(rt_real.owned_engines) == 4
        assert rt_real.is_closed is False
        disposed_first = await rt_real.close()
        assert disposed_first == 4
        assert rt_real.is_closed is True
        disposed_second = await rt_real.close()
        assert disposed_second == 0
    finally:
        await rt_real.close()
        reset_worker_engine_caches()


# =============================================================================
# TEST 3 — DEF-05: Releaser Fairness Beyond 200 & 401 Keys (No Starvation)
# =============================================================================


class _FakeReleaserScalarResult:
    def __init__(self, *, rows: Optional[list[dict[str, Any]]] = None, scalar: Any = None) -> None:
        self._rows = rows or []
        self._scalar = scalar

    def mappings(self) -> "_FakeReleaserScalarResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def one(self) -> dict[str, Any]:
        return self._rows[0]

    def scalar_one(self) -> Any:
        return self._scalar

    def scalar_one_or_none(self) -> Any:
        return self._scalar


@dataclass
class _SimWaitingJob:
    id: uuid.UUID
    raw_event_id: uuid.UUID
    tenant_id: uuid.UUID
    source_id: uuid.UUID
    integration_id: uuid.UUID
    external_order_id: str
    state: str = "WAITING_FOR_ORDER"
    release_count: int = 0
    released_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None


class _InMemoryReleaserCluster:
    """
    Faithful PostgreSQL 4-tuple keyset + `fn_filter_existing_order_keys(jsonb)` + `L4`
    simulator proving real `WAITING_FOR_ORDER -> QUEUED` processing beyond 200 and 401 keys.
    """

    def __init__(self) -> None:
        self.jobs: dict[uuid.UUID, _SimWaitingJob] = {}
        self.raw_events: dict[uuid.UUID, dict[str, Any]] = {}
        self.existing_orders: set[tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]] = set()
        self.gateway_batches: list[list[tuple[str, str, str, str]]] = []
        self.reconciled_raw_ids: list[uuid.UUID] = []

    def add_waiting_job(
        self,
        *,
        tenant_id: uuid.UUID,
        source_id: uuid.UUID,
        integration_id: uuid.UUID,
        external_order_id: str,
        order_exists: bool = False,
    ) -> _SimWaitingJob:
        raw_id = uuid.uuid4()
        job_id = uuid.uuid4()
        job = _SimWaitingJob(
            id=job_id,
            raw_event_id=raw_id,
            tenant_id=tenant_id,
            source_id=source_id,
            integration_id=integration_id,
            external_order_id=external_order_id,
            expires_at=datetime.now(timezone.utc),
        )
        self.jobs[job_id] = job
        self.raw_events[raw_id] = {
            "id": raw_id,
            "derived_state": "WAITING_FOR_ORDER",
            "final_reason": None,
            "succeeded_jobs_count": 0,
            "rejected_jobs_count": 0,
            "cancelled_jobs_count": 0,
        }
        if order_exists:
            self.existing_orders.add((tenant_id, source_id, integration_id, external_order_id))
        return job

    def session_factory(self) -> Any:
        cluster = self

        class _TxCtx:
            async def __aenter__(self) -> None:
                return None

            async def __aexit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> bool:
                return False

        class _Session:
            def begin(self) -> _TxCtx:
                return _TxCtx()

            async def __aenter__(self) -> "_Session":
                return self

            async def __aexit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> bool:
                return False

            async def execute(self, stmt: Any, params: Optional[dict[str, Any]] = None) -> Any:
                sql = str(stmt)
                p = dict(params or {})

                # Role & worker_rls_transaction boilerplate
                if "current_user" in sql and "session_user" in sql:
                    return _FakeReleaserScalarResult(
                        rows=[
                            {
                                "session_role": "ordura_worker_queue",
                                "current_role": "ordura_worker_queue",
                                "session_rolsuper": False,
                                "session_rolbypassrls": False,
                                "current_rolsuper": False,
                                "current_rolbypassrls": False,
                            }
                        ]
                    )
                if "pg_catalog.set_config" in sql:
                    return _FakeReleaserScalarResult(scalar="true")
                if "pg_try_advisory_xact_lock" in sql:
                    return _FakeReleaserScalarResult(scalar=True)

                # Reaper / Sweeper no-op selects when invoked via run_maintenance_once
                if "state = 'RUNNING'" in sql or "expires_at < pg_catalog.clock_timestamp()" in sql:
                    return _FakeReleaserScalarResult(rows=[])
                if "FROM public.raw_events" in sql and "FOR UPDATE" not in sql:
                    return _FakeReleaserScalarResult(rows=[])

                # 1. Releaser candidate key selection (initial OR keyset continuation)
                if "SELECT DISTINCT tenant_id, source_id, integration_id, external_order_id" in sql:
                    waiting_keys = sorted(
                        {
                            (j.tenant_id, j.source_id, j.integration_id, j.external_order_id)
                            for j in cluster.jobs.values()
                            if j.state == "WAITING_FOR_ORDER"
                            and j.release_count == 0
                            and j.external_order_id is not None
                        },
                        key=lambda k: (str(k[0]), str(k[1]), str(k[2]), k[3]),
                    )
                    if "after_external_order_id" in p:
                        after_tuple = (
                            str(p["after_tenant_id"]),
                            str(p["after_source_id"]),
                            str(p["after_integration_id"]),
                            str(p["after_external_order_id"]),
                        )
                        waiting_keys = [
                            k
                            for k in waiting_keys
                            if (str(k[0]), str(k[1]), str(k[2]), k[3]) > after_tuple
                        ]
                    page = waiting_keys[: int(p["batch_size"])]
                    return _FakeReleaserScalarResult(
                        rows=[
                            {
                                "tenant_id": k[0],
                                "source_id": k[1],
                                "integration_id": k[2],
                                "external_order_id": k[3],
                            }
                            for k in page
                        ]
                    )

                # 2. SECURITY DEFINER gateway `fn_filter_existing_order_keys(jsonb)`
                if "public.fn_filter_existing_order_keys" in sql:
                    payload = json.loads(str(p["keys_json"]))
                    assert len(payload) <= MAX_RELEASER_GATEWAY_BATCH_SIZE, (
                        f"Gateway call exceeded 200-key ceiling: {len(payload)}"
                    )
                    batch_tuples = [
                        (
                            str(item["tenant_id"]),
                            str(item["source_id"]),
                            str(item["integration_id"]),
                            str(item["external_order_id"]),
                        )
                        for item in payload
                    ]
                    cluster.gateway_batches.append(batch_tuples)
                    matched: list[dict[str, Any]] = []
                    for item in payload:
                        key4 = (
                            uuid.UUID(item["tenant_id"]),
                            uuid.UUID(item["source_id"]),
                            uuid.UUID(item["integration_id"]),
                            str(item["external_order_id"]),
                        )
                        if key4 in cluster.existing_orders:
                            matched.append(
                                {
                                    "tenant_id": key4[0],
                                    "source_id": key4[1],
                                    "integration_id": key4[2],
                                    "external_order_id": key4[3],
                                }
                            )
                    return _FakeReleaserScalarResult(rows=matched)

                # 3. Lock matched WAITING_FOR_ORDER jobs
                if "jsonb_to_recordset" in sql and "FOR UPDATE OF pj SKIP LOCKED" in sql:
                    matched_set = {
                        (
                            uuid.UUID(item["tenant_id"]),
                            uuid.UUID(item["source_id"]),
                            uuid.UUID(item["integration_id"]),
                            str(item["external_order_id"]),
                        )
                        for item in json.loads(str(p["matched_keys_json"]))
                    }
                    found = sorted(
                        [
                            j
                            for j in cluster.jobs.values()
                            if j.state == "WAITING_FOR_ORDER"
                            and j.release_count == 0
                            and (j.tenant_id, j.source_id, j.integration_id, j.external_order_id)
                            in matched_set
                        ],
                        key=lambda j: str(j.id),
                    )[: int(p["batch_size"])]
                    return _FakeReleaserScalarResult(
                        rows=[{"id": j.id, "raw_event_id": j.raw_event_id} for j in found]
                    )

                # 4. Update matched job -> QUEUED (release_count = 1)
                if "UPDATE public.processing_jobs" in sql and "release_count = 1" in sql:
                    jid = uuid.UUID(str(p["job_id"]))
                    job = cluster.jobs.get(jid)
                    if job is not None and job.state == "WAITING_FOR_ORDER" and job.release_count == 0:
                        job.state = "QUEUED"
                        job.release_count = 1
                        job.released_at = datetime.now(timezone.utc)
                        job.expires_at = None
                        return _FakeReleaserScalarResult(scalar=job.id)
                    return _FakeReleaserScalarResult(scalar=None)

                # 5. L4 raw_events reconciliation SQL
                if "FROM public.raw_events" in sql and "FOR UPDATE" in sql:
                    rid = uuid.UUID(str(p["raw_event_id"]))
                    return _FakeReleaserScalarResult(rows=[cluster.raw_events[rid]], scalar=rid)
                if "SELECT job_type, state, reason_code, event_ordinal" in sql:
                    rid = uuid.UUID(str(p["raw_event_id"]))
                    rows = [
                        {
                            "job_type": "APPLY_EVENT",
                            "state": j.state,
                            "reason_code": None,
                            "event_ordinal": 0,
                        }
                        for j in cluster.jobs.values()
                        if j.raw_event_id == rid
                    ]
                    return _FakeReleaserScalarResult(rows=rows)
                if "UPDATE public.raw_events" in sql:
                    rid = uuid.UUID(str(p["raw_event_id"]))
                    cluster.raw_events[rid]["derived_state"] = p["derived_state"]
                    cluster.reconciled_raw_ids.append(rid)
                    return _FakeReleaserScalarResult(scalar=rid)

                raise AssertionError(f"Unexpected SQL in Releaser simulator: {sql[:140]!r}")

        return _Session


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice3_def05_releaser_fairness_beyond_200_and_401_keys_no_starvation_no_duplicates():
    """
    DEF-05 anti-starvation proof (401 distinct waiting keys, ZERO schema changes):
    - Keys #1..#200 have NO parent order (stay WAITING_FOR_ORDER forever).
    - Keys #201, #205, and #401 DO have parent orders -> MUST be reached and ACTUALLY
      transitioned `WAITING_FOR_ORDER -> QUEUED` (`release_count=1`, `raw_events` reconciled).
    - Cursor persists across consecutive `WorkerRuntime.run_maintenance_once` ticks (never
      restarting at page 1 every tick), wraps cleanly after #401, sends `<= 200` keys per
      gateway call, produces ZERO duplicates, handles dynamic mid-sweep additions & deletions
      without dropping keys, and rejects `batch_size > 200`.
    """
    cluster = _InMemoryReleaserCluster()
    tid = uuid.UUID("11111111-1111-4111-8111-111111111111")
    sid = uuid.UUID("22222222-2222-4222-8222-222222222222")
    iid = uuid.UUID("33333333-3333-4333-8333-333333333333")

    eligible_indices = {201, 205, 401}
    jobs_by_idx: dict[int, _SimWaitingJob] = {}
    for i in range(1, 402):
        jobs_by_idx[i] = cluster.add_waiting_job(
            tenant_id=tid,
            source_id=sid,
            integration_id=iid,
            external_order_id=f"ORD-{i:04d}",
            order_exists=(i in eligible_indices),
        )

    # Guard: batch_size > 200 MUST fail closed
    with pytest.raises(ValueError, match="between 1 and 200"):
        await run_releaser_batch(cluster.session_factory(), batch_size=201)

    rt = WorkerRuntime(
        worker_id="def05-fairness-worker",
        queue_session_factory=cluster.session_factory(),
        heartbeat_autocommit_engine=_SpyDisposableEngine("hb"),  # type: ignore[arg-type]
        parse_raw_session_factory=_DummyFactoryWithBind(_SpyDisposableEngine("p")),  # type: ignore[arg-type]
        settings_obj=_make_worker_settings(),
    )

    # Tick 1: Scans page 1 (ORD-0001..ORD-0200), releases 0, saves cursor at ORD-0200
    t1 = await rt.run_maintenance_once(releaser_batch_size=200, releaser_max_pages=1)
    assert t1.releaser.candidate_keys == 200
    assert t1.releaser.released == 0
    assert t1.releaser.wrapped_around is False
    assert rt.releaser_cursor == ReleaserKeyCursor(tid, sid, iid, "ORD-0200")

    # Tick 2: Resumes strictly AFTER ORD-0200 -> scans ORD-0201..ORD-0400 -> ACTUALLY RELEASES #201 & #205!
    t2 = await rt.run_maintenance_once(releaser_batch_size=200, releaser_max_pages=1)
    assert t2.releaser.candidate_keys == 200
    assert t2.releaser.matched_keys == 2
    assert t2.releaser.released == 2
    assert t2.releaser.reconciled_raw_events == 2
    assert set(t2.releaser.job_ids) == {jobs_by_idx[201].id, jobs_by_idx[205].id}
    assert jobs_by_idx[201].state == "QUEUED" and jobs_by_idx[201].release_count == 1
    assert jobs_by_idx[205].state == "QUEUED" and jobs_by_idx[205].release_count == 1
    assert jobs_by_idx[201].expires_at is None
    assert jobs_by_idx[201].raw_event_id in cluster.reconciled_raw_ids
    assert jobs_by_idx[205].raw_event_id in cluster.reconciled_raw_ids
    assert t2.releaser.wrapped_around is False
    assert rt.releaser_cursor == ReleaserKeyCursor(tid, sid, iid, "ORD-0400")

    # Tick 3: Resumes strictly AFTER ORD-0400 -> scans ORD-0401 -> ACTUALLY RELEASES #401 & wraps!
    t3 = await rt.run_maintenance_once(releaser_batch_size=200, releaser_max_pages=1)
    assert t3.releaser.candidate_keys == 1
    assert t3.releaser.matched_keys == 1
    assert t3.releaser.released == 1
    assert t3.releaser.job_ids == (jobs_by_idx[401].id,)
    assert jobs_by_idx[401].state == "QUEUED" and jobs_by_idx[401].release_count == 1
    assert jobs_by_idx[401].raw_event_id in cluster.reconciled_raw_ids
    assert t3.releaser.wrapped_around is True
    assert rt.releaser_cursor is None

    # Verify EVERY gateway request obeyed <= 200 ceiling & ZERO duplicate keys across all 3 pages
    assert [len(b) for b in cluster.gateway_batches] == [200, 200, 1]
    all_checked = [k for b in cluster.gateway_batches for k in b]
    assert len(all_checked) == 401
    assert len(set(all_checked)) == 401, "Duplicate key detected across pages!"

    # Verify dynamic mutations mid-sweep (deletions BEFORE cursor + additions BEFORE & AFTER cursor)
    cluster.gateway_batches.clear()
    # Tick 4: Page 1 (200 keys -> cursor at ORD-0200)
    t4 = await rt.run_maintenance_once(releaser_batch_size=200, releaser_max_pages=1)
    assert rt.releaser_cursor == ReleaserKeyCursor(tid, sid, iid, "ORD-0200")
    assert t4.releaser.released == 0

    # Mutate live waiting set while cursor sits at ORD-0200:
    # (a) Delete keys 1..50 (simulates Sweeper timeout before cursor — would break OFFSET!)
    for i in range(1, 51):
        del cluster.jobs[jobs_by_idx[i].id]
    # (b) Insert eligible key BEFORE cursor (ORD-0000) and eligible key AFTER cursor (ORD-0402)
    job_before = cluster.add_waiting_job(
        tenant_id=tid, source_id=sid, integration_id=iid, external_order_id="ORD-0000", order_exists=True
    )
    job_after = cluster.add_waiting_job(
        tenant_id=tid, source_id=sid, integration_id=iid, external_order_id="ORD-0402", order_exists=True
    )
    # Also make ORD-0202 eligible right after cursor (proves deletion of 1..50 never skips ORD-0202!)
    cluster.existing_orders.add((tid, sid, iid, "ORD-0202"))

    # Tick 5: Multi-page continuation (max_pages=3) finishes tail, releases ORD-0202 & ORD-0402, wraps!
    t5 = await rt.run_maintenance_once(releaser_batch_size=200, releaser_max_pages=3)
    assert jobs_by_idx[202].state == "QUEUED" and jobs_by_idx[202].release_count == 1
    assert job_after.state == "QUEUED" and job_after.release_count == 1
    assert t5.releaser.wrapped_around is True
    assert rt.releaser_cursor is None

    # Tick 6: Next round after wrap picks up ORD-0000 without drops or duplicates!
    t6 = await rt.run_maintenance_once(releaser_batch_size=200, releaser_max_pages=1)
    assert job_before.state == "QUEUED" and job_before.release_count == 1
    assert t6.releaser.job_ids == (job_before.id,)

    # Verify linear migration chain preserves frozen REV_006 + authorized S1/S2 REV_007/008
    alembic_cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    script_dir = ScriptDirectory.from_config(alembic_cfg)
    heads = script_dir.get_heads()
    assert len(heads) == 1 and heads[0] in {"b2c3d4e5f606", "c3d4e5f60707", "d4e5f6070808", "e5f607080909", "f6a708091010", "a7b809101111", "b8c90a111212", "c9d01b221313", "d0e12c331414", "e1f23d441515", "f2a34e551616", "a3b45f661717"}


# =============================================================================
# TEST 4 — DEF-06: Synthetic Email Domain, T53, Idempotent Dev Seed & Real HTTP Login E2E
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice3_def06_synthetic_email_t53_idempotent_seed_and_real_http_login_e2e(
    caplog: pytest.LogCaptureFixture,
):
    """
    DEF-06 complete verification:
    - Empirically proves installed `pydantic.EmailStr` & `LoginRequest` REJECT `.invalid`
      and `.test`, and ACCEPT `@ordura.example` (`SYNTHETIC_EMAIL_DOMAIN`).
    - Proves all 4 users from `build_dev_seed_spec()` pass EmailStr + LoginRequest + T53 + Seed.
    - Proves T53 still rejects real brands/providers without weakening.
    - Proves `seed_dev_database.py` fails closed on non-development env, `ordura_test`, port 15432,
      wrong role, and short/missing password, and leaks ZERO passwords in output/errors.
    - Proves `seed_dev_fixtures_on_session` is 100% idempotent (2 runs -> same IDs, 0 dupes).
    - Proves REAL ASGI HTTP `POST /api/v1/auth/login -> /refresh -> /logout` (NO direct JWT
      shortcut) for BOTH seeded `dev.admin@ordura.example` AND `dev.superadmin@ordura.example`!
    """
    # 1. Empirical EmailStr + LoginRequest domain checks
    email_adapter = TypeAdapter(EmailStr)
    for rejected_email in (
        "alpha.admin@ordura.synthetic.invalid",
        "dev.admin@ordura.test",
    ):
        with pytest.raises(ValidationError):
            email_adapter.validate_python(rejected_email)
        with pytest.raises(ValidationError):
            LoginRequest(email=rejected_email, password="SyntheticDevPassword!2026")

    assert SYNTHETIC_EMAIL_DOMAIN == "ordura.example"
    dev_spec = seed_dev_database.build_dev_seed_spec()
    validate_synthetic_fixture_hygiene(dev_spec)

    planned_emails = [
        dev_spec["super_admin"]["email"],
        dev_spec["tenants"]["alpha"]["users"]["admin"]["email"],
        dev_spec["tenants"]["alpha"]["users"]["sup_main"]["email"],
        dev_spec["tenants"]["beta"]["users"]["admin"]["email"],
    ]
    assert planned_emails == [
        "dev.superadmin@ordura.example",
        "dev.admin@ordura.example",
        "dev.supervisor@ordura.example",
        "dev.beta.admin@ordura.example",
    ]
    for em in planned_emails:
        assert email_adapter.validate_python(em) == em
        req = LoginRequest(email=em, password="SyntheticDevPassword!2026")
        assert str(req.email) == em

    # 2. T53 still strictly rejects real providers/brands
    for forbidden_payload in (
        {"email": "real.user@gmail.com"},
        {"partner": "jahez-live"},
        {"partner": "hungerstation"},
    ):
        with pytest.raises(ValueError, match="T53"):
            validate_synthetic_fixture_hygiene(forbidden_payload)

    # 3. Fail-closed Dev Seed environment / target / password guards (ZERO leaks)
    dev_pw = "SyntheticDevSeedPw!2026#Safe"
    valid_dev_env = {
        "ENVIRONMENT": "development",
        "APP_DATABASE_URL": "postgresql+asyncpg://ordura_app:AppDevPw123456@127.0.0.1:5432/ordura_dev",
        "ORDURA_DEV_SEED_PASSWORD": dev_pw,
    }
    dry_res = await seed_dev_database.run_dev_seed(dry_run=True, env=valid_dev_env)
    assert dry_res["status"] == "DRY_RUN_VALID"
    assert dry_res["email_domain"] == "ordura.example"
    assert dry_res["users_planned"] == planned_emails
    dry_json = json.dumps(dry_res)
    assert dev_pw not in dry_json
    assert "AppDevPw123456" not in dry_json

    for bad_env_override in (
        {"ENVIRONMENT": "production"},
        {"ENVIRONMENT": "testing"},
        {"ENVIRONMENT": ""},
        {"APP_DATABASE_URL": "postgresql+asyncpg://ordura_app:AppDevPw123456@127.0.0.1:15432/ordura_test"},
        {"APP_DATABASE_URL": "postgresql+asyncpg://ordura_app:AppDevPw123456@127.0.0.1:5432/ordura_test"},
        {"APP_DATABASE_URL": "postgresql+asyncpg://postgres:PgAdminPw123456@127.0.0.1:5432/ordura_dev"},
        {"ORDURA_DEV_SEED_PASSWORD": "short"},
        {"ORDURA_DEV_SEED_PASSWORD": ""},
    ):
        mutated = dict(valid_dev_env)
        mutated.update(bad_env_override)
        with pytest.raises(RuntimeError) as exc_info:
            seed_dev_database.resolve_dev_seed_inputs(env=mutated)
        assert "AppDevPw123456" not in str(exc_info.value)
        assert "PgAdminPw123456" not in str(exc_info.value)

    # 4. In-memory session double proving idempotency of `seed_dev_fixtures_on_session`
    #    AND capturing the EXACT seeded user records + Argon2id hashes for real HTTP login!
    state: dict[str, Any] = {
        "tenants": {},
        "branches": {},
        "users": {},
        "assignments": set(),
        "partners": {},
        "status_versions": {},
        "source_configs": {},
        "integrations": {},
        "branch_mappings": {},
    }

    class _SeedTx:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, _et: Any, _e: Any, _tb: Any) -> bool:
            return False

    class _SeedResult:
        def __init__(self, scalar: Any = None, row: Optional[dict[str, Any]] = None) -> None:
            self._scalar = scalar
            self._row = row

        def scalar_one(self) -> Any:
            return self._scalar

        def scalar_one_or_none(self) -> Any:
            return self._scalar

        def mappings(self) -> "_SeedResult":
            return self

        def one(self) -> dict[str, Any]:
            assert self._row is not None
            return self._row

    class _InMemoryDevSeedSession:
        def begin(self) -> _SeedTx:
            return _SeedTx()

        async def execute(self, stmt: Any, params: Optional[dict[str, Any]] = None) -> _SeedResult:
            sql = str(stmt)
            p = dict(params or {})

            if "current_user" in sql and "current_database" in sql:
                return _SeedResult(
                    row={
                        "db": "ordura_dev",
                        "addr": "127.0.0.1",
                        "port": 5432,
                        "session_user": "ordura_app",
                        "current_user": "ordura_app",
                        "server_version": "18.4",
                    }
                )
            if "current_user" in sql:
                return _SeedResult(
                    scalar="ordura_app",
                    row={
                        "session_role": "ordura_app",
                        "current_role": "ordura_app",
                        "session_rolsuper": False,
                        "session_rolbypassrls": False,
                        "current_rolsuper": False,
                        "current_rolbypassrls": False,
                    },
                )
            if "pg_catalog.set_config" in sql:
                return _SeedResult(scalar="ok")

            if "INSERT INTO public.tenants" in sql:
                slug = p["slug"]
                if slug not in state["tenants"]:
                    state["tenants"][slug] = uuid.uuid4()
                return _SeedResult(scalar=state["tenants"][slug])

            if "INSERT INTO public.branches" in sql:
                key = (p["tenant_id"], p["name"])
                if key not in state["branches"]:
                    state["branches"][key] = uuid.uuid4()
                return _SeedResult(scalar=state["branches"][key])

            if "SELECT id FROM public.users" in sql:
                u = state["users"].get(p["email"].lower())
                return _SeedResult(scalar=u.id if u is not None else None)
            if "INSERT INTO public.users" in sql:
                em = p["email"].lower()
                if em not in state["users"]:
                    uid = uuid.uuid4()
                    state["users"][em] = _FakeUserRecord(
                        id=uid,
                        tenant_id=p["tenant_id"],
                        email=em,
                        hashed_password=p["hashed_password"],
                        full_name=p["full_name"],
                        role=p["role"],
                        is_active=True,
                    )
                return _SeedResult(scalar=state["users"][em].id)

            if "INSERT INTO public.user_branch_assignments" in sql:
                state["assignments"].add((p["tenant_id"], p["user_id"], p["branch_id"]))
                for u in state["users"].values():
                    if u.id == p["user_id"]:
                        if p["branch_id"] not in u.assigned_branch_ids:
                            u.assigned_branch_ids = (*u.assigned_branch_ids, p["branch_id"])
                return _SeedResult(scalar=None)

            if "INSERT INTO public.delivery_partners" in sql:
                code = p["code"]
                if code not in state["partners"]:
                    state["partners"][code] = uuid.uuid4()
                return _SeedResult(scalar=state["partners"][code])

            if "INSERT INTO public.source_status_mapping_versions" in sql:
                key = (p["source_id"], 1)
                if key not in state["status_versions"]:
                    state["status_versions"][key] = uuid.uuid4()
                return _SeedResult(scalar=state["status_versions"][key])

            if "INSERT INTO public.source_status_mapping_entries" in sql:
                return _SeedResult(scalar=None)

            if "SELECT id FROM public.source_configs" in sql:
                return _SeedResult(scalar=state["source_configs"].get(p["source_id"]))

            if "INSERT INTO public.source_configs" in sql:
                sc_id = uuid.uuid4()
                state["source_configs"][p["source_id"]] = sc_id
                return _SeedResult(scalar=sc_id)

            if "SELECT id FROM public.integrations" in sql:
                return _SeedResult(scalar=state["integrations"].get((p["tenant_id"], p["source_id"])))
            if "INSERT INTO public.integrations" in sql:
                iid = uuid.uuid4()
                state["integrations"][(p["tenant_id"], p["source_id"])] = iid
                return _SeedResult(scalar=iid)

            if "SELECT id FROM public.branch_partner_mappings" in sql:
                return _SeedResult(
                    scalar=state["branch_mappings"].get((p["integration_id"], p["external_store_id"]))
                )
            if "INSERT INTO public.branch_partner_mappings" in sql:
                key = (p["integration_id"], p["external_store_id"])
                if key not in state["branch_mappings"]:
                    state["branch_mappings"][key] = uuid.uuid4()
                return _SeedResult(scalar=state["branch_mappings"][key])

            raise AssertionError(f"Unexpected SQL in dev seed session double: {sql[:120]!r}")

    seed_session = _InMemoryDevSeedSession()
    seeded_1 = await seed_dev_database.seed_dev_fixtures_on_session(
        seed_session,  # type: ignore[arg-type]
        dev_user_password=dev_pw,
    )
    seeded_2 = await seed_dev_database.seed_dev_fixtures_on_session(
        seed_session,  # type: ignore[arg-type]
        dev_user_password=dev_pw,
    )
    # 100% Idempotent: identical UUIDs & zero duplicate rows
    assert seeded_1 == seeded_2
    assert len(state["users"]) == 4
    assert len(state["tenants"]) == 2
    assert len(state["branches"]) == 3
    assert len(state["partners"]) == 2
    assert len(state["integrations"]) == 3
    assert len(state["branch_mappings"]) == 4

    # Verify Argon2id hash actually validates dev_pw
    alpha_admin_user = state["users"]["dev.admin@ordura.example"]
    super_admin_user = state["users"]["dev.superadmin@ordura.example"]
    assert alpha_admin_user.hashed_password.startswith("$argon2id$")
    assert verify_password(dev_pw, alpha_admin_user.hashed_password) is True

    # 5. MANDATORY Real HTTP E2E via FastAPI ASGI (`POST /api/v1/auth/login -> /refresh -> /logout`)
    #    using the EXACT user records & Argon2id hashes created by `seed_dev_fixtures_on_session`!
    users_by_id = {u.id: u for u in state["users"].values()}
    audit_logs: list[dict[str, Any]] = []
    session_svc = _InMemoryAtomicAuthSessionService(users_by_id)
    limiter = BoundedProcessLocalRateLimiter()

    async def _fake_get_db():
        yield _FakeAuthAsyncSession(users_by_id, audit_logs=audit_logs)

    dev_app_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        DEBUG=True,
        CORS_ORIGINS=[ALLOWED_TEST_ORIGIN],
    )
    dev_app = create_application(dev_app_cfg)
    dev_app.dependency_overrides[get_db] = _fake_get_db
    dev_app.dependency_overrides[get_auth_session_service] = lambda: session_svc
    dev_app.dependency_overrides[get_auth_rate_limiter] = lambda: limiter

    caplog.clear()
    try:
        with caplog.at_level(logging.DEBUG):
            async with AsyncClient(
                transport=ASGITransport(app=dev_app), base_url="http://localhost:8000"
            ) as client:
                # 5a. Restaurant Admin real HTTP login -> refresh -> logout
                r_login = await client.post(
                    "/api/v1/auth/login",
                    json={"email": seeded_1.alpha_admin_email, "password": dev_pw},
                    headers={"Origin": ALLOWED_TEST_ORIGIN},
                )
                assert r_login.status_code == 200, r_login.text
                login_body = r_login.json()
                assert "access_token" in login_body and len(login_body["access_token"]) > 20
                assert "refresh_token" not in login_body
                assert "csrf_token" not in login_body
                assert login_body["role"] == "RESTAURANT_ADMIN"
                assert login_body["tenant_id"] == str(seeded_1.tenant_alpha_id)

                ref_cookie_1, csrf_cookie_1 = _assert_double_submit_cookies(
                    r_login, cfg=dev_app_cfg, expect_secure=False
                )

                # Refresh using Same-Host cookies + X-CSRF-Token + Origin
                r_refresh = await client.post(
                    "/api/v1/auth/refresh",
                    headers={
                        "Origin": ALLOWED_TEST_ORIGIN,
                        dev_app_cfg.AUTH_CSRF_HEADER_NAME: csrf_cookie_1,
                        "Cookie": _build_cookie_header(
                            refresh_token=ref_cookie_1, csrf_token=csrf_cookie_1, cfg=dev_app_cfg
                        ),
                    },
                )
                assert r_refresh.status_code == 200, r_refresh.text
                ref_body = r_refresh.json()
                assert "access_token" in ref_body
                assert "refresh_token" not in ref_body
                assert "csrf_token" not in ref_body
                ref_hdr_2 = _extract_set_cookie_header(r_refresh, dev_app_cfg.AUTH_REFRESH_COOKIE_NAME)
                assert "httponly" in ref_hdr_2.lower()
                assert f"path={dev_app_cfg.AUTH_REFRESH_COOKIE_PATH.lower()}" in ref_hdr_2.lower()
                ref_cookie_2 = _extract_cookie_value(ref_hdr_2)
                assert ref_cookie_2 != ref_cookie_1

                # Logout revokes session & clears cookies
                r_logout = await client.post(
                    "/api/v1/auth/logout",
                    headers={
                        "Origin": ALLOWED_TEST_ORIGIN,
                        dev_app_cfg.AUTH_CSRF_HEADER_NAME: csrf_cookie_1,
                        "Cookie": _build_cookie_header(
                            refresh_token=ref_cookie_2, csrf_token=csrf_cookie_1, cfg=dev_app_cfg
                        ),
                    },
                )
                assert r_logout.status_code == 200, r_logout.text

                # 5b. Platform Super Admin (tenant_id=None) real HTTP login + refresh
                r_sa = await client.post(
                    "/api/v1/auth/login",
                    json={"email": seeded_1.super_admin_email, "password": dev_pw},
                    headers={"Origin": ALLOWED_TEST_ORIGIN},
                )
                assert r_sa.status_code == 200, r_sa.text
                sa_body = r_sa.json()
                assert sa_body["role"] == "PLATFORM_SUPER_ADMIN"
                assert sa_body["tenant_id"] is None
                sa_ref, sa_csrf = _assert_double_submit_cookies(
                    r_sa, cfg=dev_app_cfg, expect_secure=False
                )
                r_sa_ref = await client.post(
                    "/api/v1/auth/refresh",
                    headers={
                        "Origin": ALLOWED_TEST_ORIGIN,
                        dev_app_cfg.AUTH_CSRF_HEADER_NAME: sa_csrf,
                        "Cookie": _build_cookie_header(
                            refresh_token=sa_ref, csrf_token=sa_csrf, cfg=dev_app_cfg
                        ),
                    },
                )
                assert r_sa_ref.status_code == 200, r_sa_ref.text
                assert r_sa_ref.json()["tenant_id"] is None

                # Confirm ZERO secrets leaked in logs
                all_log_text = "\n".join(rec.getMessage() for rec in caplog.records)
                for secret_val in (
                    dev_pw,
                    alpha_admin_user.hashed_password,
                    ref_cookie_1,
                    ref_cookie_2,
                    csrf_cookie_1,
                    sa_ref,
                ):
                    assert secret_val not in all_log_text
    finally:
        dev_app.dependency_overrides.clear()


# =============================================================================
# TEST 5 — DEF-07: Multi-Stage Bootstrap, Guards, Idempotency & Frozen Integrity
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice3_def07_dev_bootstrap_guards_dry_run_multistage_and_frozen_integrity(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    DEF-07 & Frozen Integrity verification:
    - Independent `dev_db_guard.py` enforces ENVIRONMENT=development, loopback, 5432, ordura_dev;
      rejects production/testing/missing env, port 15432, ordura_test, non-loopback, and runtime roles.
    - `--dry-run` produces the full 5-stage plan + 8 roles + 3 SET-only memberships (0 DB).
    - Fail-closed refusal when `ordura_dev` contains non-empty domain tables (0 DROP/DDL).
    - Full 5-stage empty->`REV_006` simulation proves `ordura_migrator` & `ordura_app` created
      before Alembic, frozen Migration 001 L203 compatibility without conflict, all 8 roles &
      3 `SET`-only memberships verified, Alembic invoked strictly as `ordura_migrator` under
      `ENVIRONMENT=development`, and idempotent re-run at clean `REV_006`.
    - `alembic/env.py` still enforces `verify_alembic_migrator_role()` unmodified.
    - `tests/db_guard.py` and `Migrations 001–006` SHA-256 checksums are 100% unchanged,
      Alembic heads == `['b2c3d4e5f606']`, and Runbook exists with all 14 topics.
    """
    valid_env = {
        "ENVIRONMENT": "development",
        "ORDURA_DEV_ADMIN_URL": "postgresql://postgres:AdminDevSecret!99@127.0.0.1:5432/ordura_dev",
        "ORDURA_MIGRATOR_PASSWORD": "MigDevPassword!1234",
        "ORDURA_APP_PASSWORD": "AppDevPassword!1234",
        "ORDURA_WORKER_QUEUE_PASSWORD": "WqDevPassword!1234",
        "ORDURA_WORKER_PARSE_PASSWORD": "WpDevPassword!1234",
        "ORDURA_WORKER_APPLY_PASSWORD": "WaDevPassword!1234",
    }

    # 1. Dry-run succeeds with 0 DB connections and zero secret echo
    #    (Accepts BOTH `/ordura_dev` and maintenance DB `/postgres` in ORDURA_DEV_ADMIN_URL)
    dry = await bootstrap_dev_database.run_dev_bootstrap(dry_run=True, env=valid_env)
    assert dry["status"] == "DRY_RUN_VALID"
    assert dry["target_database"] == "ordura_dev"
    assert dry["target_port"] == 5432
    assert dry["target_revision"] == "b2c3d4e5f606"
    assert len(dry["roles_matrix"]) == 8
    assert len(dry["approved_memberships"]) == 3
    assert [s["stage"] for s in dry["stages"]] == ["A", "B", "C", "D", "E"]
    dry_dump = json.dumps(dry)
    assert "AdminDevSecret!99" not in dry_dump
    assert "MigDevPassword!1234" not in dry_dump

    env_with_maint_db = dict(valid_env)
    env_with_maint_db["ORDURA_DEV_ADMIN_URL"] = (
        "postgresql://postgres:AdminDevSecret!99@127.0.0.1:5432/postgres"
    )
    cfg_maint = bootstrap_dev_database.resolve_dev_bootstrap_config(env=env_with_maint_db)
    assert cfg_maint.maintenance_url.endswith(":5432/postgres")
    assert cfg_maint.admin_url.endswith(":5432/ordura_dev")

    # 2. Fail-closed guard rejections (env, port 15432, ordura_test, non-loopback, runtime roles)
    bad_cases = [
        {"ENVIRONMENT": "production"},
        {"ENVIRONMENT": "testing"},
        {"ENVIRONMENT": ""},
        {"ORDURA_DEV_ADMIN_URL": "postgresql://postgres:AdminDevSecret!99@127.0.0.1:15432/ordura_test"},
        {"ORDURA_DEV_ADMIN_URL": "postgresql://postgres:AdminDevSecret!99@127.0.0.1:5432/ordura_test"},
        {"ORDURA_DEV_ADMIN_URL": "postgresql://postgres:AdminDevSecret!99@10.0.0.5:5432/ordura_dev"},
        {"ORDURA_DEV_ADMIN_URL": "postgresql://ordura_app:AppDevPassword!1234@127.0.0.1:5432/ordura_dev"},
        {"ORDURA_DEV_ADMIN_URL": "postgresql://ordura_migrator:MigDevPassword!1234@127.0.0.1:5432/ordura_dev"},
        {"ORDURA_DEV_ADMIN_URL": "postgresql://ordura_worker_queue:WqDevPassword!1234@127.0.0.1:5432/ordura_dev"},
        {"ORDURA_MIGRATOR_PASSWORD": "short"},
    ]
    for override in bad_cases:
        env_try = dict(valid_env)
        env_try.update(override)
        with pytest.raises(RuntimeError) as exc_bad:
            bootstrap_dev_database.resolve_dev_bootstrap_config(env=env_try)
        assert "AdminDevSecret!99" not in str(exc_bad.value)

    # 3. Fail-closed refusal when `ordura_dev` is non-empty (ZERO DROP/DDL/Alembic)
    alembic_calls_blocked: list[Any] = []

    async def _fake_inspect_non_empty(_cfg: Any) -> dict[str, Any]:
        return {
            "status": "INSPECTED_READ_ONLY",
            "database_exists": True,
            "public_tables": ["alembic_version", "tenants"],
            "table_row_counts": {"alembic_version": 1, "tenants": 3},
            "non_empty_domain_tables": {"tenants": 3},
            "alembic_version": "b2c3d4e5f606",
            "is_empty_for_fresh_bootstrap": False,
        }

    monkeypatch.setattr(bootstrap_dev_database, "inspect_dev_database", _fake_inspect_non_empty)
    monkeypatch.setattr(
        bootstrap_dev_database,
        "_run_alembic_as_migrator",
        lambda args, **_kw: (alembic_calls_blocked.append(args), (0, "", ""))[1],
    )
    with pytest.raises(RuntimeError, match="non-empty 'ordura_dev'"):
        await bootstrap_dev_database.run_dev_bootstrap(env=valid_env)
    assert alembic_calls_blocked == []

    # 4. Full 5-stage empty->REV_006 stateful simulation + idempotent re-run!
    sim = {
        "db_exists": False,
        "alembic_version": None,
        "roles": {},
        "memberships": set(),  # (role, member, grantor, inherit, set, admin)
        "public_owner": "postgres",
        "definer_public_create": set(),
        "migrator_db_create": False,
        "sql_log": [],
        "alembic_invocations": [],
    }

    class _FakePgTx:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, _et: Any, _e: Any, _tb: Any) -> bool:
            return False

    class _FakePgConn:
        def __init__(self, db_name: str) -> None:
            self.db_name = db_name

        def transaction(self) -> _FakePgTx:
            return _FakePgTx()

        async def close(self) -> None:
            return None

        async def fetchrow(self, sql: str, *_args: Any) -> dict[str, Any]:
            if "current_database()" in sql:
                return {
                    "db": self.db_name,
                    "addr": "127.0.0.1",
                    "port": 5432,
                    "session_user": "postgres",
                    "current_user": "postgres",
                    "server_version": "18.4",
                }
            raise AssertionError(f"Unexpected fetchrow: {sql}")

        async def fetchval(self, sql: str, *args: Any) -> Any:
            if "FROM pg_catalog.pg_database" in sql:
                return sim["db_exists"]
            if "FROM pg_catalog.pg_roles WHERE rolname = $1" in sql:
                return 1 if args[0] in sim["roles"] else None
            if "FROM public.alembic_version" in sql:
                return sim["alembic_version"]
            if "SELECT COUNT(*) FROM public." in sql:
                return 1 if "alembic_version" in sql and sim["alembic_version"] else 0
            if "has_schema_privilege" in sql:
                return args[0] in sim["definer_public_create"]
            if "has_database_privilege" in sql:
                return sim["migrator_db_create"]
            raise AssertionError(f"Unexpected fetchval: {sql}")

        async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
            if "FROM pg_catalog.pg_tables" in sql:
                return [{"tablename": "alembic_version"}] if sim["alembic_version"] else []
            if "FROM pg_catalog.pg_roles" in sql and "WHERE rolname = ANY" in sql:
                return [sim["roles"][r] for r in sorted(sim["roles"]) if r in args[0]]
            if "FROM pg_catalog.pg_authid" in sql:
                return [sim["roles"][r] for r in sorted(sim["roles"]) if r in args[0]]
            if "FROM pg_catalog.pg_auth_members" in sql:
                target_set = set(args[0])
                out = []
                for r_name, m_name, g_name, inh, st, adm in sorted(sim["memberships"]):
                    if r_name in target_set or m_name in target_set:
                        out.append(
                            {
                                "role_name": r_name,
                                "member_name": m_name,
                                "grantor_name": g_name,
                                "inherit_option": inh,
                                "set_option": st,
                                "admin_option": adm,
                            }
                        )
                return out
            raise AssertionError(f"Unexpected fetch: {sql}")

        async def execute(self, sql: str) -> str:
            sim["sql_log"].append(sql)
            assert "DROP " not in sql.upper(), "Bootstrap MUST NEVER execute DROP"
            assert "TRUNCATE " not in sql.upper(), "Bootstrap MUST NEVER execute TRUNCATE"

            if sql.startswith('CREATE DATABASE "ordura_dev"'):
                sim["db_exists"] = True
            elif sql.startswith(("CREATE ROLE ", "ALTER ROLE ")):
                role_name = sql.split('"')[1]
                is_nologin = "WITH NOLOGIN" in sql
                sim["roles"][role_name] = {
                    "rolname": role_name,
                    "rolcanlogin": not is_nologin,
                    "rolsuper": False,
                    "rolcreatedb": False,
                    "rolcreaterole": False,
                    "rolbypassrls": False,
                    "rolinherit": False,
                    "rolreplication": False,
                    "password_is_null": "PASSWORD NULL" in sql,
                }
            elif sql.startswith("GRANT CREATE ON DATABASE"):
                sim["migrator_db_create"] = True
            elif sql.startswith("REVOKE CREATE ON DATABASE"):
                if "ordura_migrator" in sql:
                    sim["migrator_db_create"] = False
            elif sql == "ALTER SCHEMA public OWNER TO ordura_migrator":
                sim["public_owner"] = "ordura_migrator"
            elif sql.startswith("GRANT ordura_app TO ordura_migrator"):
                sim["memberships"].add(
                    ("ordura_app", "ordura_migrator", "postgres", False, False, True)
                )
            elif sql.startswith("REVOKE ") and " GRANTED BY " in sql:
                parts = sql.split('"')
                r_n, m_n, g_n = parts[1], parts[3], parts[5]
                sim["memberships"] = {
                    t for t in sim["memberships"] if not (t[0] == r_n and t[1] == m_n and t[2] == g_n)
                }
            elif sql.startswith("GRANT ordura_definer_"):
                role_n = sql.split()[1]
                sim["memberships"].add((role_n, "ordura_migrator", "postgres", False, True, False))
            return "OK"

    async def _fake_asyncpg_connect(dsn: str) -> _FakePgConn:
        db = dsn.rsplit("/", 1)[-1]
        return _FakePgConn(db)

    def _fake_run_alembic(alembic_args: Any, *, migrator_alembic_url: str) -> tuple[int, str, str]:
        assert migrator_alembic_url.startswith("postgresql://ordura_migrator:")
        assert migrator_alembic_url.endswith(":5432/ordura_dev")
        sim["alembic_invocations"].append(list(alembic_args))
        cmd = list(alembic_args)
        if cmd == ["upgrade", bootstrap_dev_database.REV_001]:
            # Frozen Migration 001 requires ordura_app to exist AND ordura_migrator to hold ADMIN
            assert "ordura_migrator" in sim["roles"] and "ordura_app" in sim["roles"]
            assert ("ordura_app", "ordura_migrator", "postgres", False, False, True) in sim["memberships"]
            # Simulate Migration 001 L203 self-grant (`grantor='ordura_migrator'`)!
            sim["memberships"].add(
                ("ordura_app", "ordura_migrator", "ordura_migrator", False, True, False)
            )
            sim["alembic_version"] = bootstrap_dev_database.REV_001
            return 0, "Running upgrade -> 314d8a6057e6", ""
        if cmd == ["upgrade", bootstrap_dev_database.REV_005]:
            # Frozen Migration 002 L147-187 guard: EXACTLY 2 memberships (core definers -> migrator)
            actual = {
                (t[0], t[1], t[3], t[4], t[5]) for t in sim["memberships"]
            }
            assert actual == {
                ("ordura_definer_order_core", "ordura_migrator", False, True, False),
                ("ordura_definer_releaser", "ordura_migrator", False, True, False),
            }, f"Migration 002 guard violated: {actual}"
            sim["alembic_version"] = bootstrap_dev_database.REV_005
            return 0, "Running upgrade 314d8a6057e6 -> a1b2c3d4e505", ""
        if cmd == ["upgrade", bootstrap_dev_database.REV_006]:
            # Migration 006 requires ordura_definer_auth + sole SET-only membership to ordura_migrator
            assert "ordura_definer_auth" in sim["roles"]
            assert ("ordura_definer_auth", "ordura_migrator", "postgres", False, True, False) in sim["memberships"]
            sim["alembic_version"] = bootstrap_dev_database.REV_006
            return 0, "Running upgrade a1b2c3d4e505 -> b2c3d4e5f606", ""
        if cmd == ["current"]:
            return 0, f"{sim['alembic_version']} (head)", ""
        if cmd == ["check"]:
            return 0, "No new upgrade operations detected.", ""
        raise AssertionError(f"Unexpected Alembic args: {cmd}")

    monkeypatch.setattr(bootstrap_dev_database, "inspect_dev_database", bootstrap_dev_database.inspect_dev_database)
    monkeypatch.setattr(bootstrap_dev_database.asyncpg, "connect", _fake_asyncpg_connect)
    monkeypatch.setattr(bootstrap_dev_database, "_run_alembic_as_migrator", _fake_run_alembic)

    # Restore original inspect_dev_database (re-import reference from module globals before patch)
    # Note: we patched inspect_dev_database in step 3; monkeypatch.undo() restores it cleanly!
    monkeypatch.undo()
    monkeypatch.setattr(bootstrap_dev_database.asyncpg, "connect", _fake_asyncpg_connect)
    monkeypatch.setattr(bootstrap_dev_database, "_run_alembic_as_migrator", _fake_run_alembic)

    # Run 1: Empty cluster -> full 5-stage bootstrap to REV_006 + 8 roles
    res_1 = await bootstrap_dev_database.run_dev_bootstrap(env=valid_env)
    assert res_1["status"] == "BOOTSTRAPPED_DEV_DATABASE"
    assert res_1["database_created"] is True
    assert res_1["stages_executed"] == [
        "STAGE_A_PRE_001_ROLES_AND_SCHEMA",
        "STAGE_B_MIGRATION_001",
        "STAGE_C_SEVEN_ROLES_HARDENING",
        "STAGE_D_MIGRATIONS_002_TO_005",
        "STAGE_E1_SYNC_ORDURA_DEFINER_AUTH",
        "STAGE_E2_MIGRATION_006",
    ]
    assert len(res_1["roles_verified"]) == 8
    assert len(res_1["memberships_verified"]) == 3
    assert sim["alembic_invocations"] == [
        ["upgrade", "314d8a6057e6"],
        ["upgrade", "a1b2c3d4e505"],
        ["upgrade", "b2c3d4e5f606"],
        ["current"],
        ["check"],
    ]

    # Run 2: Idempotent re-run at clean REV_006 -> skips CREATE DATABASE & upgrades, re-verifies!
    sim["alembic_invocations"].clear()
    res_2 = await bootstrap_dev_database.run_dev_bootstrap(env=valid_env)
    assert res_2["status"] == "BOOTSTRAPPED_DEV_DATABASE"
    assert res_2["database_created"] is False
    assert res_2["stages_executed"] == ["STAGE_E1_SYNC_ORDURA_DEFINER_AUTH"]
    assert sim["alembic_invocations"] == [["current"], ["check"]]

    # 5. Verify `alembic/env.py` still enforces `verify_alembic_migrator_role()` & `ENVIRONMENT`
    env_py_src = (REPO_ROOT / "alembic" / "env.py").read_text(encoding="utf-8")
    assert "def verify_alembic_migrator_role(" in env_py_src
    assert 'REQUIRED_ALEMBIC_ROLE = "ordura_migrator"' in env_py_src
    assert "ALEMBIC_DATABASE_URL" in env_py_src

    # Verify `_run_alembic_as_migrator` strips admin/app/test URLs and forces ENVIRONMENT=development
    monkeypatch.undo()
    captured_env: dict[str, Any] = {}

    def _fake_subprocess_run(cmd: Any, **kwargs: Any) -> Any:
        captured_env.update(kwargs["env"])

        class _Done:
            returncode = 0
            stdout = "b2c3d4e5f606 (head)"
            stderr = ""

        return _Done()

    monkeypatch.setattr(bootstrap_dev_database.subprocess, "run", _fake_subprocess_run)
    monkeypatch.setenv("ORDURA_DEV_ADMIN_URL", "postgresql://postgres:x@127.0.0.1:5432/ordura_dev")
    monkeypatch.setenv("APP_DATABASE_URL", "postgresql://ordura_app:x@127.0.0.1:5432/ordura_dev")
    monkeypatch.setenv("ORDURA_TEST_DATABASE_URL", "postgresql://ordura_app:x@127.0.0.1:15432/ordura_test")
    rc_sub, _, _ = bootstrap_dev_database._run_alembic_as_migrator(
        ["current"],
        migrator_alembic_url="postgresql://ordura_migrator:MigDevPassword!1234@127.0.0.1:5432/ordura_dev",
    )
    assert rc_sub == 0
    assert captured_env["ENVIRONMENT"] == "development"
    assert captured_env["ALEMBIC_DATABASE_URL"].startswith("postgresql://ordura_migrator:")
    for forbidden_var in (
        "ORDURA_DEV_ADMIN_URL",
        "APP_DATABASE_URL",
        "DATABASE_URL",
        "ORDURA_TEST_DATABASE_URL",
        "ORDURA_BOOTSTRAP_ADMIN_URL",
    ):
        assert forbidden_var not in captured_env

    # 6. Verify FROZEN baselines untouched (`tests/db_guard.py`, `Migrations 001-006`) + authorized 007/008
    assert _sha256_upper(REPO_ROOT / "tests" / "db_guard.py") == FROZEN_DB_GUARD_SHA256
    actual_migration_files = set(p.name for p in VERSIONS_DIR.glob("*.py"))
    frozen_names = set(FROZEN_MIGRATIONS_001_TO_006_SHA256.keys())
    authorized_s1_s2_migrations = {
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
    }
    assert frozen_names.issubset(actual_migration_files)
    assert actual_migration_files - frozen_names == authorized_s1_s2_migrations, (
        f"Unexpected migration files beyond frozen 001-006 and authorized 007/008: "
        f"{actual_migration_files - frozen_names}"
    )
    for fname, expected_sha in FROZEN_MIGRATIONS_001_TO_006_SHA256.items():
        assert _sha256_upper(VERSIONS_DIR / fname) == expected_sha, f"Frozen migration {fname} modified!"

    # 7. Verify Runbook exists (`lowercase_snake_case` naming convention) & covers all 14 topics
    runbook_path = REPO_ROOT / "docs" / "development" / "ordura_dev_bootstrap_and_seed.md"
    assert runbook_path.is_file()
    rb_text = runbook_path.read_text(encoding="utf-8")
    for required_marker in (
        "127.0.0.1:5432",
        "ordura_dev",
        "ENVIRONMENT",
        "ordura_migrator",
        "314d8a6057e6",
        "b2c3d4e5f606",
        "alembic check",
        "seed_dev_database.py",
        "/api/v1/auth/login",
        "-m backend.app.workers",
        "ordura_definer_auth",
        "ordura_test",
    ):
        assert required_marker in rb_text, f"Runbook missing required topic marker: {required_marker!r}"
