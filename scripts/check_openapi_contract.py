"""
ORDURA Canonical OpenAPI 3.1 Snapshot Exporter & Drift Validator (`IE-GOV-002`).

Uses FastAPI's live generated OpenAPI schema (`backend.app.main:app.openapi()`) as the
single source of truth to:
1. Export a deterministic, LF-only, sorted-key JSON snapshot to
   `frontend/openapi/ordura_api_v2.4.0.json` (`--write`).
2. Verify strict parity between the live FastAPI OpenAPI schema (`paths`, HTTP methods,
   operation contracts, and `components.schemas`) and the committed snapshot (`--check`,
   default mode), failing closed with actionable diagnostics on any drift.

Guarantees:
- Opens ZERO database connections (`backend.app.core.database.engine.is_initialized` stays `False`).
- Emits deterministic JSON (`sort_keys=True`, `indent=2`, UTF-8, pure LF line endings, trailing newline)
  with zero timestamps or nondeterministic fields.
- Zero bare `assert` statements (`python -O` safe).

Usage:
    python scripts/check_openapi_contract.py --check
    python scripts/check_openapi_contract.py --write
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Optional

from fastapi import FastAPI

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT_PATH = REPO_ROOT / "frontend" / "openapi" / "ordura_api_v2.4.0.json"

_HTTP_METHODS: frozenset[str] = frozenset(
    {"get", "post", "put", "patch", "delete", "options", "head"}
)


def extract_canonical_openapi_schema(fastapi_app: FastAPI) -> dict[str, Any]:
    """Returns a fresh, deep-copied canonical OpenAPI 3.1 dict from FastAPI."""
    # Clear cached schema if modified in tests so schema always reflects current routes.
    fastapi_app.openapi_schema = None
    raw_schema = fastapi_app.openapi()
    # Round-trip through JSON with sorted keys so tuples/sets/enums normalize identically.
    return json.loads(json.dumps(raw_schema, ensure_ascii=False, sort_keys=True))


def serialize_openapi_schema(schema: dict[str, Any]) -> str:
    """Serializes an OpenAPI dict deterministically with LF line endings and trailing newline."""
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _extract_operations(schema: dict[str, Any]) -> dict[tuple[str, str], Any]:
    ops: dict[tuple[str, str], Any] = {}
    paths = schema.get("paths", {})
    if not isinstance(paths, dict):
        return ops
    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        for method, operation in path_item.items():
            method_lower = str(method).lower()
            if method_lower in _HTTP_METHODS:
                ops[(method_lower.upper(), str(path))] = operation
    return ops


def validate_openapi_contract(
    fastapi_app: FastAPI,
    *,
    snapshot_path: Path = DEFAULT_SNAPSHOT_PATH,
    snapshot_bytes: Optional[bytes] = None,
) -> list[str]:
    """
    Validates strict parity between FastAPI's live OpenAPI schema and the saved snapshot.
    Returns a list of drift errors (`[]` = exact parity).
    """
    errors: list[str] = []
    live_schema = extract_canonical_openapi_schema(fastapi_app)
    expected_text = serialize_openapi_schema(live_schema)

    if snapshot_bytes is None:
        if not snapshot_path.is_file():
            return [
                f"OpenAPI snapshot not found: {snapshot_path}. "
                "Run `python scripts/check_openapi_contract.py --write` to generate it."
            ]
        snapshot_bytes = snapshot_path.read_bytes()

    if b"\r\n" in snapshot_bytes:
        errors.append(
            f"OpenAPI snapshot uses CRLF line endings instead of LF: {snapshot_path}"
        )

    try:
        actual_text = snapshot_bytes.decode("utf-8")
        actual_schema = json.loads(actual_text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [f"Invalid UTF-8/JSON in OpenAPI snapshot {snapshot_path}: {exc}"]

    if not isinstance(actual_schema, dict):
        return [f"OpenAPI snapshot root must be a JSON object: {snapshot_path}"]

    # 1. Version / top-level metadata parity
    if actual_schema.get("openapi") != live_schema.get("openapi"):
        errors.append(
            f"OpenAPI version drift: snapshot={actual_schema.get('openapi')!r}, "
            f"live={live_schema.get('openapi')!r}"
        )
    if actual_schema.get("info") != live_schema.get("info"):
        errors.append("OpenAPI `info` metadata drift detected between live app and snapshot.")

    # 2. Path + HTTP method parity
    live_ops = _extract_operations(live_schema)
    actual_ops = _extract_operations(actual_schema)
    missing_ops = sorted(set(live_ops) - set(actual_ops))
    extra_ops = sorted(set(actual_ops) - set(live_ops))
    if missing_ops:
        errors.append(
            f"OpenAPI operation(s) present in FastAPI but missing from snapshot ({len(missing_ops)}): "
            f"{missing_ops}"
        )
    if extra_ops:
        errors.append(
            f"Stale OpenAPI operation(s) in snapshot not registered in FastAPI ({len(extra_ops)}): "
            f"{extra_ops}"
        )

    # 3. Operation contract drift (parameters, requestBody, responses, tags, etc.)
    changed_ops = [
        op_key
        for op_key in sorted(set(live_ops) & set(actual_ops))
        if live_ops[op_key] != actual_ops[op_key]
    ]
    if changed_ops:
        errors.append(
            f"OpenAPI operation schema drift for {len(changed_ops)} operation(s): {changed_ops}"
        )

    # 4. Component schema parity (`components.schemas`)
    live_schemas = live_schema.get("components", {}).get("schemas", {})
    actual_schemas = actual_schema.get("components", {}).get("schemas", {})
    if isinstance(live_schemas, dict) and isinstance(actual_schemas, dict):
        missing_schemas = sorted(set(live_schemas) - set(actual_schemas))
        extra_schemas = sorted(set(actual_schemas) - set(live_schemas))
        changed_schemas = [
            name
            for name in sorted(set(live_schemas) & set(actual_schemas))
            if live_schemas[name] != actual_schemas[name]
        ]
        if missing_schemas:
            errors.append(
                f"Component schema(s) missing from snapshot ({len(missing_schemas)}): "
                f"{missing_schemas}"
            )
        if extra_schemas:
            errors.append(
                f"Stale component schema(s) in snapshot ({len(extra_schemas)}): {extra_schemas}"
            )
        if changed_schemas:
            errors.append(
                f"Component schema definition drift ({len(changed_schemas)}): {changed_schemas}"
            )

    # 5. Full structural & canonical serialization parity
    if not errors and actual_schema != live_schema:
        errors.append("OpenAPI snapshot differs from live FastAPI schema in auxiliary fields.")
    elif not errors and actual_text != expected_text:
        errors.append(
            "OpenAPI snapshot formatting/key-ordering drift detected; regenerate with "
            "`python scripts/check_openapi_contract.py --write`."
        )

    return errors


def write_openapi_snapshot(
    fastapi_app: FastAPI,
    *,
    snapshot_path: Path = DEFAULT_SNAPSHOT_PATH,
) -> tuple[int, int]:
    """Exports the canonical OpenAPI schema deterministically with LF line endings."""
    live_schema = extract_canonical_openapi_schema(fastapi_app)
    serialized = serialize_openapi_schema(live_schema)
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_bytes(serialized.encode("utf-8"))
    op_count = len(_extract_operations(live_schema))
    schema_count = len(live_schema.get("components", {}).get("schemas", {}))
    return op_count, schema_count


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Export or verify deterministic parity between FastAPI's live OpenAPI 3.1 schema "
            "and frontend/openapi/ordura_api_v2.4.0.json."
        )
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--check",
        action="store_true",
        default=True,
        help="Verify that the committed OpenAPI snapshot matches live FastAPI (default).",
    )
    mode_group.add_argument(
        "--write",
        action="store_true",
        help="Export the canonical deterministic OpenAPI snapshot (LF, sorted keys).",
    )
    parser.add_argument(
        "--snapshot-path",
        type=Path,
        default=DEFAULT_SNAPSHOT_PATH,
        help="Path to the OpenAPI JSON snapshot file.",
    )
    args = parser.parse_args(argv)

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    # Ensure OpenAPI schema is enabled offline with zero DB initialization
    os.environ.setdefault("ENVIRONMENT", "testing")
    from backend.app.core.database import engine as app_engine_proxy
    from backend.app.main import app as fastapi_app

    if args.write:
        op_count, schema_count = write_openapi_snapshot(
            fastapi_app, snapshot_path=args.snapshot_path
        )
        if app_engine_proxy.is_initialized:
            print(
                "ERROR: OpenAPI export unexpectedly initialized database engine.",
                file=sys.stderr,
            )
            return 2
        print(
            f"WROTE: {args.snapshot_path} "
            f"(operations={op_count}, component_schemas={schema_count}, lf=true)."
        )
        return 0

    errors = validate_openapi_contract(fastapi_app, snapshot_path=args.snapshot_path)
    if app_engine_proxy.is_initialized:
        errors.append("OpenAPI parity check unexpectedly initialized database engine.")

    if errors:
        print("OPENAPI CONTRACT DRIFT DETECTED:", file=sys.stderr)
        for err in errors:
            print(f" - {err}", file=sys.stderr)
        return 1

    live_schema = extract_canonical_openapi_schema(fastapi_app)
    op_count = len(_extract_operations(live_schema))
    schema_count = len(live_schema.get("components", {}).get("schemas", {}))
    print(
        f"OK: OpenAPI snapshot matches live FastAPI schema "
        f"(snapshot={args.snapshot_path.name}, operations={op_count}, "
        f"component_schemas={schema_count})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
