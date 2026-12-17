"""
ORDURA Durable Worker Package (Phase 2 — Slice 4, lazy CLI-safe exports in Pre-Phase 3 Slice 3).

Exports worker lifecycle primitives, `PARSE_RAW` processor, queue maintenance loops,
dispatcher, and standalone runtime via PEP 562 lazy attribute resolution so importing
`backend.app.workers` or running `python -m backend.app.workers --help` NEVER requires
`ENVIRONMENT` or initializes any database engine at import time (`F-14`, `DEF-04`).
"""

from __future__ import annotations

import importlib
from typing import Any

_EXPORT_MAP: dict[str, str] = {
    # dispatcher
    "ApplyEventHandler": "backend.app.workers.dispatcher",
    "DispatchOutcome": "backend.app.workers.dispatcher",
    "DispatchResult": "backend.app.workers.dispatcher",
    "JobDispatcher": "backend.app.workers.dispatcher",
    "ParseRawHandler": "backend.app.workers.dispatcher",
    # lifecycle
    "DEFAULT_TRANSIENT_BACKOFF_SECONDS": "backend.app.workers.lifecycle",
    "MAX_TRANSIENT_FAILED_ATTEMPTS": "backend.app.workers.lifecycle",
    "ClaimedJob": "backend.app.workers.lifecycle",
    "DerivedRawEventState": "backend.app.workers.lifecycle",
    "HeartbeatLoop": "backend.app.workers.lifecycle",
    "JobStateSnapshot": "backend.app.workers.lifecycle",
    "TransientFailureOutcome": "backend.app.workers.lifecycle",
    "cas_transition_running_job": "backend.app.workers.lifecycle",
    "claim_next_job": "backend.app.workers.lifecycle",
    "classify_transient_db_reason": "backend.app.workers.lifecycle",
    "close_job_attempt": "backend.app.workers.lifecycle",
    "derive_raw_event_state": "backend.app.workers.lifecycle",
    "reconcile_raw_event_under_l4": "backend.app.workers.lifecycle",
    "record_transient_failure": "backend.app.workers.lifecycle",
    "resolve_backoff_seconds": "backend.app.workers.lifecycle",
    "send_heartbeat_once": "backend.app.workers.lifecycle",
    "validate_allowed_job_types": "backend.app.workers.lifecycle",
    "validate_backoff_schedule": "backend.app.workers.lifecycle",
    # maintenance
    "MAX_RELEASER_GATEWAY_BATCH_SIZE": "backend.app.workers.maintenance",
    "REAPER_ADVISORY_LOCK_KEY": "backend.app.workers.maintenance",
    "ReaperBatchResult": "backend.app.workers.maintenance",
    "ReleaserBatchResult": "backend.app.workers.maintenance",
    "ReleaserKeyCursor": "backend.app.workers.maintenance",
    "Slice4InvariantCounts": "backend.app.workers.maintenance",
    "SweeperBatchResult": "backend.app.workers.maintenance",
    "check_slice4_invariants": "backend.app.workers.maintenance",
    "run_reaper_batch": "backend.app.workers.maintenance",
    "run_releaser_batch": "backend.app.workers.maintenance",
    "run_sweeper_batch": "backend.app.workers.maintenance",
    # parse_raw_processor
    "ADAPTER_DRIFT_ERROR_CODE": "backend.app.workers.parse_raw_processor",
    "PAYLOAD_INTEGRITY_ERROR_CODE": "backend.app.workers.parse_raw_processor",
    "ExistingApplyJobSnapshot": "backend.app.workers.parse_raw_processor",
    "ParseRawResult": "backend.app.workers.parse_raw_processor",
    "detect_adapter_drift": "backend.app.workers.parse_raw_processor",
    "execute_parse_raw": "backend.app.workers.parse_raw_processor",
    "serialize_canonical_event_json": "backend.app.workers.parse_raw_processor",
    "verify_raw_payload_integrity": "backend.app.workers.parse_raw_processor",
    # runtime
    "MaintenanceTickResult": "backend.app.workers.runtime",
    "WorkerRuntime": "backend.app.workers.runtime",
    "build_worker_runtime": "backend.app.workers.runtime",
    "install_shutdown_signal_handlers": "backend.app.workers.runtime",
    "run_worker_forever": "backend.app.workers.runtime",
    "run_worker_once": "backend.app.workers.runtime",
    "sanitize_worker_error": "backend.app.workers.runtime",
}

__all__ = [
    "DEFAULT_TRANSIENT_BACKOFF_SECONDS",
    "MAX_TRANSIENT_FAILED_ATTEMPTS",
    "MAX_RELEASER_GATEWAY_BATCH_SIZE",
    "REAPER_ADVISORY_LOCK_KEY",
    "PAYLOAD_INTEGRITY_ERROR_CODE",
    "ADAPTER_DRIFT_ERROR_CODE",
    "JobStateSnapshot",
    "DerivedRawEventState",
    "ClaimedJob",
    "TransientFailureOutcome",
    "derive_raw_event_state",
    "validate_backoff_schedule",
    "resolve_backoff_seconds",
    "validate_allowed_job_types",
    "classify_transient_db_reason",
    "reconcile_raw_event_under_l4",
    "cas_transition_running_job",
    "close_job_attempt",
    "claim_next_job",
    "send_heartbeat_once",
    "HeartbeatLoop",
    "record_transient_failure",
    "ExistingApplyJobSnapshot",
    "ParseRawResult",
    "verify_raw_payload_integrity",
    "detect_adapter_drift",
    "serialize_canonical_event_json",
    "execute_parse_raw",
    "ReaperBatchResult",
    "ReleaserBatchResult",
    "ReleaserKeyCursor",
    "SweeperBatchResult",
    "Slice4InvariantCounts",
    "run_reaper_batch",
    "run_releaser_batch",
    "run_sweeper_batch",
    "check_slice4_invariants",
    "ParseRawHandler",
    "ApplyEventHandler",
    "DispatchOutcome",
    "DispatchResult",
    "JobDispatcher",
    "MaintenanceTickResult",
    "WorkerRuntime",
    "build_worker_runtime",
    "install_shutdown_signal_handlers",
    "run_worker_once",
    "run_worker_forever",
    "sanitize_worker_error",
]


def __getattr__(name: str) -> Any:
    mod_path = _EXPORT_MAP.get(name)
    if mod_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = importlib.import_module(mod_path)
    value = getattr(mod, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals().keys()) | set(__all__))
