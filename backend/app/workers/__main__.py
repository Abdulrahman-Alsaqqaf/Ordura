"""
ORDURA Standalone Worker Runtime CLI (`python -m backend.app.workers` — `DEF-04`).

Single authoritative command-line entrypoint for running `WorkerRuntime` independently
of FastAPI:
- Import-safe: importing this module NEVER starts `WorkerRuntime`, NEVER constructs any
  SQLAlchemy engine, and NEVER imports FastAPI/Starlette.
- Configures structured logging and validates `Settings` + `LK-8` + all 3 dedicated worker
  DSNs (`F-14`) fail-closed before entering the runtime loop.
- Installs cross-platform `SIGINT` / `SIGTERM` graceful shutdown handlers and unconditionally
  disposes all owned `AsyncEngine` instances once on exit.
- Redacts any DSN/credential patterns from error diagnostics and returns explicit exit codes:
  * `0`: clean startup/help/graceful shutdown
  * `2`: configuration, CLI argument, or fail-closed guard error
  * `1`: fatal unrecoverable runtime startup/execution error
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import socket
import sys
from typing import TYPE_CHECKING, Any, Callable, Optional, Sequence

from pydantic import ValidationError

if TYPE_CHECKING:
    from backend.app.core.config import Settings
    from backend.app.workers.runtime import WorkerRuntime

logger = logging.getLogger("ordura.worker.cli")

EXIT_OK: int = 0
EXIT_FATAL_RUNTIME: int = 1
EXIT_CONFIG_ERROR: int = 2

_PG_URI_CRED_RE = re.compile(
    r"(postgres(?:ql)?(?:\+asyncpg)?://[^:\s]+:)([^@\s]+)(@)",
    re.IGNORECASE,
)


def _redact_cli_error(exc: BaseException) -> str:
    raw = str(exc)
    redacted = _PG_URI_CRED_RE.sub(r"\1<REDACTED>\3", raw)
    if len(redacted) > 300:
        redacted = redacted[:297] + "..."
    return f"{type(exc).__name__}: {redacted}" if redacted else type(exc).__name__


def default_worker_id() -> str:
    """Generates a deterministic host/PID worker identifier (length <= 128)."""
    host = (socket.gethostname() or "localhost").strip()
    raw = f"ordura-worker-{host}-{os.getpid()}"
    return raw[:128]


def _positive_float(raw: str) -> float:
    try:
        val = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Expected a positive number, got {raw!r}.") from exc
    if val <= 0:
        raise argparse.ArgumentTypeError(f"Value must be > 0, got {val!r}.")
    return val


def build_arg_parser() -> argparse.ArgumentParser:
    """Constructs the standalone CLI argument parser for `python -m backend.app.workers`."""
    parser = argparse.ArgumentParser(
        prog="python -m backend.app.workers",
        description=(
            "Run the standalone ORDURA durable PostgreSQL WorkerRuntime "
            "(PARSE_RAW + APPLY_EVENT + Reaper/Releaser/Sweeper) independently of FastAPI."
        ),
    )
    parser.add_argument(
        "--worker-id",
        type=str,
        default=None,
        help="Unique worker identifier (<= 128 chars; defaults to host + PID).",
    )
    parser.add_argument(
        "--poll-interval",
        type=_positive_float,
        default=0.25,
        help="Idle queue polling interval in seconds (default: 0.25).",
    )
    parser.add_argument(
        "--shutdown-timeout",
        type=_positive_float,
        default=30.0,
        help="Maximum seconds to wait for an in-flight cycle during graceful shutdown (default: 30.0).",
    )
    parser.add_argument(
        "--error-backoff-base",
        type=_positive_float,
        default=1.0,
        help="Initial loop backoff seconds after an unexpected cycle error (default: 1.0).",
    )
    parser.add_argument(
        "--error-backoff-max",
        type=_positive_float,
        default=30.0,
        help="Maximum loop backoff seconds after repeated unexpected errors (default: 30.0).",
    )
    parser.add_argument(
        "--no-maintenance",
        action="store_true",
        help="Disable background Reaper/Releaser/Sweeper loops on this worker process.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single deterministic worker cycle, dispose owned engines, and exit.",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default="INFO",
        help="Logging verbosity level (default: INFO).",
    )
    return parser


def configure_worker_logging(level_name: str = "INFO") -> None:
    """Configures structured stdlib logging for standalone worker execution."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        force=False,
    )
    logging.getLogger("ordura").setLevel(level)


async def run_worker_cli_async(
    args: argparse.Namespace,
    *,
    runtime_factory: Optional[Callable[..., WorkerRuntime]] = None,
    settings_obj: Optional[Settings] = None,
    stop_event: Optional[asyncio.Event] = None,
    install_signals: bool = True,
) -> int:
    """
    Async lifecycle coordinator for the standalone WorkerRuntime CLI:
    1. Loads and validates `Settings` + `LK-8` + all 3 dedicated worker DSNs fail-closed.
    2. Registers idempotent `SIGINT`/`SIGTERM` handlers for graceful shutdown.
    3. Executes either `--once` or continuous `run_worker_forever()`.
    4. Unconditionally disposes all owned `AsyncEngine` instances once in `finally`.
    """
    if args.error_backoff_max < args.error_backoff_base:
        logger.error("Invalid configuration: --error-backoff-max must be >= --error-backoff-base.")
        return EXIT_CONFIG_ERROR

    worker_id = (args.worker_id or default_worker_id()).strip()
    if not worker_id or len(worker_id) > 128:
        logger.error("Invalid configuration: --worker-id must be 1..128 non-whitespace characters.")
        return EXIT_CONFIG_ERROR

    try:
        from backend.app.core.config import Settings as _SettingsCls
        from backend.app.core.exceptions import ConfigurationError
        from backend.app.workers.runtime import (
            build_worker_runtime,
            install_shutdown_signal_handlers,
            sanitize_worker_error,
        )

        active_settings = settings_obj if settings_obj is not None else _SettingsCls()
        factory = runtime_factory if runtime_factory is not None else build_worker_runtime
        runtime = factory(worker_id=worker_id, settings_obj=active_settings)
    except (ValidationError, ValueError, RuntimeError) as exc:
        logger.error(
            "Worker startup failed closed (configuration/guard): %s",
            _redact_cli_error(exc),
        )
        return EXIT_CONFIG_ERROR
    except Exception as exc:
        if type(exc).__name__ == "ConfigurationError":
            logger.error(
                "Worker startup failed closed (configuration/guard): %s",
                _redact_cli_error(exc),
            )
            return EXIT_CONFIG_ERROR
        logger.error(
            "Worker startup failed unexpectedly: %s",
            _redact_cli_error(exc),
        )
        return EXIT_FATAL_RUNTIME

    effective_stop = stop_event if stop_event is not None else asyncio.Event()
    restore_signals: Optional[Callable[[], None]] = None
    if install_signals:
        loop = asyncio.get_running_loop()
        restore_signals = install_shutdown_signal_handlers(loop, effective_stop)

    logger.info(
        "ORDURA WorkerRuntime starting (worker_id=%s, env=%s, maintenance=%s, mode=%s).",
        runtime.worker_id,
        runtime.settings.ENVIRONMENT,
        not args.no_maintenance,
        "once" if args.once else "forever",
    )

    try:
        if args.once:
            await runtime.run_worker_once()
        else:
            await runtime.run_worker_forever(
                stop_event=effective_stop,
                poll_interval_seconds=args.poll_interval,
                enable_maintenance_loops=not args.no_maintenance,
                shutdown_timeout_seconds=args.shutdown_timeout,
                error_backoff_base_seconds=args.error_backoff_base,
                error_backoff_max_seconds=args.error_backoff_max,
                dispose_on_exit=True,
            )
        return EXIT_OK
    except (ConfigurationError, ValueError) as exc:
        logger.error("Worker configuration error: %s", sanitize_worker_error(exc))
        return EXIT_CONFIG_ERROR
    except asyncio.CancelledError:
        logger.info("Worker cancelled cleanly (worker_id=%s).", runtime.worker_id)
        return EXIT_OK
    except Exception as exc:
        logger.error(
            "Worker fatal runtime error (worker_id=%s): %s",
            runtime.worker_id,
            sanitize_worker_error(exc),
        )
        return EXIT_FATAL_RUNTIME
    finally:
        if restore_signals is not None:
            restore_signals()
        disposed = await runtime.close()
        logger.info(
            "ORDURA WorkerRuntime stopped cleanly (worker_id=%s, engines_disposed=%d).",
            runtime.worker_id,
            disposed,
        )


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    runtime_factory: Optional[Callable[..., WorkerRuntime]] = None,
    settings_obj: Optional[Settings] = None,
    install_signals: bool = True,
) -> int:
    """Synchronous CLI entrypoint returning a standard POSIX/Windows exit code."""
    parser = build_arg_parser()
    try:
        parsed = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else EXIT_CONFIG_ERROR

    configure_worker_logging(parsed.log_level)
    try:
        return asyncio.run(
            run_worker_cli_async(
                parsed,
                runtime_factory=runtime_factory,
                settings_obj=settings_obj,
                install_signals=install_signals,
            )
        )
    except KeyboardInterrupt:
        return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
