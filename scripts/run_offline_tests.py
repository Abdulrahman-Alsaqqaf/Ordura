"""
ORDURA Unified Offline Test Suite Runner (`EXPLICIT_OFFLINE_TESTS_BY_PATH`).

Runs strictly the exact 200 allowlisted offline base test functions registered in
`tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH` — including the 34 functions
that do not carry `@pytest.mark.structural` — with ZERO PostgreSQL connections and
ZERO database DSN environment variables.

Safety & Integrity Guarantees:
- Reads `EXPLICIT_OFFLINE_TESTS_BY_PATH` directly from `tests.conftest` as the
  single source of truth (zero duplicated lists, zero modifications to frozen tests).
- Rejects subsetting flags (`-k`, `-m`, positional test paths) so it can never
  silently run a partial subset instead of the full 200-function suite.
- Fails closed (exit code 2) if the registered base-function count drifts from
  `EXPECTED_OFFLINE_BASE_TEST_COUNT` (200), if any entry overlaps live/PoC/module
  registries, or if any referenced test file is missing.
- Spawns a clean child process with `ENVIRONMENT=testing` and ALL database DSN
  and destructive/migration gate environment variables stripped, leaving any
  developer `.env` file on disk untouched.
- Enforces via a strict pytest plugin that:
  1. Every collected item classifies as `("structural", ())` and belongs to the
     exact allowlist.
  2. All 200 allowlisted base functions are collected (zero missing, zero leaked).
  3. Zero tests are skipped, failed, or errored.
  4. `backend.app.core.database.engine.is_initialized` remains `False`.
- Uses zero bare `assert` statements (`python -O` safe).

Usage:
    python scripts/run_offline_tests.py
    python scripts/run_offline_tests.py -v
    python scripts/run_offline_tests.py --collect-only
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

EXPECTED_OFFLINE_BASE_TEST_COUNT: int = 200

_DB_ENV_VARS_TO_STRIP: tuple[str, ...] = (
    "APP_DATABASE_URL",
    "ALEMBIC_DATABASE_URL",
    "WORKER_QUEUE_DATABASE_URL",
    "WORKER_PARSE_DATABASE_URL",
    "WORKER_APPLY_DATABASE_URL",
    "DATABASE_URL",
    "ORDURA_BOOTSTRAP_ADMIN_URL",
    "ORDURA_POC_DATABASE_URL",
    "ORDURA_TEST_DATABASE_URL",
    "ORDURA_ALLOW_SLICE4_003_TESTS",
    "ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS",
)

_ALLOWED_FLAGS_EXACT: frozenset[str] = frozenset(
    {
        "-v",
        "-vv",
        "-vvv",
        "-q",
        "-s",
        "-x",
        "--collect-only",
        "--no-header",
        "--disable-warnings",
    }
)

_ALLOWED_FLAG_PREFIXES: tuple[str, ...] = (
    "--tb=",
    "--maxfail=",
)

_ALLOWED_FLAG_WITH_VALUE: frozenset[str] = frozenset(
    {
        "--tb",
        "--maxfail",
    }
)


def _validate_and_normalize_cli_args(raw_args: Sequence[str]) -> tuple[bool, list[str]]:
    """
    Validates CLI flags so subsetting flags (`-k`, `-m`, positional paths) are rejected.
    Returns `(is_child, pytest_args)`.
    """
    is_child = False
    pytest_args: list[str] = []
    idx = 0
    while idx < len(raw_args):
        arg = raw_args[idx]
        if arg == "--_exec-child":
            is_child = True
            idx += 1
            continue
        if arg in {"-h", "--help"}:
            print(__doc__.strip())
            raise SystemExit(0)
        if arg in _ALLOWED_FLAGS_EXACT:
            pytest_args.append(arg)
            idx += 1
            continue
        if any(arg.startswith(prefix) for prefix in _ALLOWED_FLAG_PREFIXES):
            pytest_args.append(arg)
            idx += 1
            continue
        if arg in _ALLOWED_FLAG_WITH_VALUE:
            if idx + 1 >= len(raw_args):
                raise ValueError(f"Flag '{arg}' requires a value.")
            pytest_args.extend((arg, raw_args[idx + 1]))
            idx += 2
            continue
        raise ValueError(
            f"Unsupported argument '{arg}'. Subsetting flags (-k, -m, positional paths) "
            "are forbidden to guarantee the full 200-function offline allowlist executes."
        )
    return is_child, pytest_args


def _load_and_validate_registry() -> tuple[dict[str, frozenset[str]], frozenset[tuple[str, str]]]:
    """
    Loads `EXPLICIT_OFFLINE_TESTS_BY_PATH` from `tests.conftest` and fails closed if
    the count drifts from 200, files are missing, or any entry overlaps live/PoC suites.
    """
    from tests import conftest as conftest_module

    offline_map: dict[str, frozenset[str]] = conftest_module.EXPLICIT_OFFLINE_TESTS_BY_PATH
    per_test_live: dict[tuple[str, str], Any] = conftest_module.PER_TEST_REQUIRED_DSNS
    per_module_live: dict[str, Any] = conftest_module.PER_MODULE_REQUIRED_DSNS
    poc_paths: frozenset[str] = conftest_module.POC_DB_INTEGRATION_TEST_PATHS

    expected_pairs: set[tuple[str, str]] = set()
    overlaps: list[str] = []
    missing_files: list[str] = []

    for rel_path, fn_names in sorted(offline_map.items()):
        file_path = REPO_ROOT / rel_path
        if not file_path.is_file():
            missing_files.append(rel_path)
            continue
        if rel_path in poc_paths:
            overlaps.append(f"{rel_path} (in POC_DB_INTEGRATION_TEST_PATHS)")
        if rel_path in per_module_live:
            overlaps.append(f"{rel_path} (in PER_MODULE_REQUIRED_DSNS)")
        for fn_name in sorted(fn_names):
            pair = (rel_path, fn_name)
            if pair in per_test_live:
                overlaps.append(f"{rel_path}::{fn_name} (in PER_TEST_REQUIRED_DSNS)")
            expected_pairs.add(pair)

    if missing_files:
        raise RuntimeError(
            f"FAIL-CLOSED OFFLINE RUNNER: Missing allowlisted test file(s): {missing_files}"
        )
    if overlaps:
        raise RuntimeError(
            f"FAIL-CLOSED OFFLINE RUNNER: Offline allowlist overlaps live/PoC registry: {overlaps}"
        )
    if len(expected_pairs) != EXPECTED_OFFLINE_BASE_TEST_COUNT:
        raise RuntimeError(
            "FAIL-CLOSED OFFLINE RUNNER: Expected exactly "
            f"{EXPECTED_OFFLINE_BASE_TEST_COUNT} offline base test functions in "
            f"EXPLICIT_OFFLINE_TESTS_BY_PATH, found {len(expected_pairs)}."
        )

    return offline_map, frozenset(expected_pairs)


def _build_node_ids(offline_map: dict[str, frozenset[str]]) -> list[str]:
    node_ids: list[str] = []
    for rel_path in sorted(offline_map.keys()):
        for fn_name in sorted(offline_map[rel_path]):
            node_ids.append(f"{rel_path}::{fn_name}")
    return node_ids


class _StrictOfflineGatePlugin:
    """Pytest plugin enforcing exact 200-function allowlist parity and zero DB engine init."""

    def __init__(
        self,
        expected_pairs: frozenset[tuple[str, str]],
        *,
        collect_only: bool,
    ) -> None:
        self._expected_pairs = expected_pairs
        self._collect_only = collect_only
        self.collected_items_count = 0
        self.collected_pairs: set[tuple[str, str]] = set()
        self.gate_errors: list[str] = []
        self.passed = 0
        self.failed = 0
        self.skipped = 0
        self.errors = 0
        self.engine_initialized: Optional[bool] = None

    def pytest_collection_modifyitems(self, session: Any, config: Any, items: list[Any]) -> None:
        from tests.conftest import (
            _item_base_test_name,
            _item_repo_relative_path,
            classify_test_item,
        )

        self.collected_items_count = len(items)
        for item in items:
            rel_path = _item_repo_relative_path(item)
            base_name = _item_base_test_name(item)
            pair = (rel_path, base_name)
            self.collected_pairs.add(pair)

            try:
                category, required_dsns = classify_test_item(item)
            except Exception as exc:
                self.gate_errors.append(
                    f"Classification error on {rel_path}::{base_name}: {exc}"
                )
                continue

            if category != "structural" or required_dsns != ():
                self.gate_errors.append(
                    f"Non-offline test leaked into collection: {rel_path}::{base_name} "
                    f"(category={category}, required_dsns={required_dsns})"
                )
            if pair not in self._expected_pairs:
                self.gate_errors.append(
                    f"Unexpected test outside EXPLICIT_OFFLINE_TESTS_BY_PATH: {rel_path}::{base_name}"
                )

        missing = sorted(self._expected_pairs - self.collected_pairs)
        extra = sorted(self.collected_pairs - self._expected_pairs)
        if missing:
            self.gate_errors.append(
                f"Missing {len(missing)} allowlisted offline base function(s): {missing[:10]}"
            )
        if extra:
            self.gate_errors.append(
                f"Collected {len(extra)} unexpected base function(s): {extra[:10]}"
            )

        if self.gate_errors:
            import pytest

            pytest.exit(
                "FAIL-CLOSED OFFLINE GATE VIOLATION:\n- " + "\n- ".join(self.gate_errors),
                returncode=2,
            )

    def pytest_runtest_logreport(self, report: Any) -> None:
        if report.when == "call":
            if report.passed:
                self.passed += 1
            elif report.failed:
                self.failed += 1
            elif report.skipped:
                self.skipped += 1
        elif report.when in {"setup", "teardown"}:
            if report.failed:
                self.errors += 1
            elif report.skipped:
                self.skipped += 1

    def pytest_sessionfinish(self, session: Any, exitstatus: int) -> None:
        try:
            from backend.app.core.database import engine as app_engine_proxy

            self.engine_initialized = bool(app_engine_proxy.is_initialized)
        except Exception as exc:
            self.gate_errors.append(
                f"Could not inspect app_engine_proxy.is_initialized: {exc}"
            )
            self.engine_initialized = None

        if self.engine_initialized is not False:
            self.gate_errors.append(
                f"Database engine initialization invariant violated: "
                f"app_engine_proxy.is_initialized={self.engine_initialized!r} (expected False)"
            )
        if not self._collect_only and self.skipped > 0:
            self.gate_errors.append(
                f"Offline gate forbids skipped tests: skipped={self.skipped}"
            )

        print(
            "OFFLINE GATE SUMMARY: "
            f"base_functions={len(self.collected_pairs)}/{EXPECTED_OFFLINE_BASE_TEST_COUNT} "
            f"collected_items={self.collected_items_count} "
            f"passed={self.passed} failed={self.failed} "
            f"skipped={self.skipped} errors={self.errors} "
            f"app_engine_initialized={self.engine_initialized}"
        )


def _run_child(pytest_args: list[str]) -> int:
    os.environ["ENVIRONMENT"] = "testing"
    os.environ["DEBUG"] = "true"
    for var_name in _DB_ENV_VARS_TO_STRIP:
        os.environ.pop(var_name, None)

    import pytest

    offline_map, expected_pairs = _load_and_validate_registry()
    node_ids = _build_node_ids(offline_map)
    collect_only = "--collect-only" in pytest_args
    plugin = _StrictOfflineGatePlugin(expected_pairs, collect_only=collect_only)

    exit_code = int(pytest.main([*pytest_args, *node_ids], plugins=[plugin]))
    if plugin.gate_errors:
        print("FAIL-CLOSED OFFLINE GATE ERRORS:", file=sys.stderr)
        for err in plugin.gate_errors:
            print(f"  - {err}", file=sys.stderr)
        return 2
    if exit_code != 0:
        return exit_code
    if not collect_only and (plugin.failed > 0 or plugin.errors > 0 or plugin.skipped > 0):
        return 1
    if len(plugin.collected_pairs) != EXPECTED_OFFLINE_BASE_TEST_COUNT:
        return 2
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    try:
        is_child, pytest_args = _validate_and_normalize_cli_args(raw_args)
    except ValueError as exc:
        print(f"FAIL-CLOSED OFFLINE RUNNER: {exc}", file=sys.stderr)
        return 2

    if is_child:
        try:
            return _run_child(pytest_args)
        except Exception as exc:
            print(f"FAIL-CLOSED OFFLINE RUNNER: {exc}", file=sys.stderr)
            return 2

    # Parent process: spawn a clean child with ENVIRONMENT=testing and ALL DB DSNs stripped,
    # leaving any local developer `.env` file untouched on disk.
    clean_env = os.environ.copy()
    for var_name in _DB_ENV_VARS_TO_STRIP:
        clean_env.pop(var_name, None)
    clean_env["ENVIRONMENT"] = "testing"
    clean_env["DEBUG"] = "true"

    cmd = [sys.executable, str(Path(__file__).resolve()), "--_exec-child", *pytest_args]
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), env=clean_env)
    return int(proc.returncode)


if __name__ == "__main__":
    sys.exit(main())
