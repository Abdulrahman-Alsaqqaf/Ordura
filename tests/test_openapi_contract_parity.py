"""
Offline unit tests for ORDURA OpenAPI 3.1 contract snapshot parity (`IE-GOV-002`).

Verifies that:
- `frontend/openapi/ordura_api_v2.4.0.json` matches FastAPI's live OpenAPI schema
  across all operations and component schemas with LF line endings and zero DB access.
- `scripts/check_openapi_contract.py` fails closed when a route is added/removed,
  an operation contract or component schema drifts, or CRLF/formatting drift occurs.
- `write_openapi_snapshot` produces byte-identical deterministic output across repeated runs.
- Legacy `frontend/openapi/ordura_api_v2.3.0.json` remains preserved untouched.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.core.database import engine as app_engine_proxy
from backend.app.main import app as fastapi_app
from scripts.check_api_inventory import extract_registered_routes
from scripts.check_openapi_contract import (
    DEFAULT_SNAPSHOT_PATH,
    extract_canonical_openapi_schema,
    main as check_openapi_main,
    serialize_openapi_schema,
    validate_openapi_contract,
    write_openapi_snapshot,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_committed_openapi_snapshot_matches_live_fastapi_zero_drift() -> None:
    """Committed v2.4.0 OpenAPI snapshot matches live FastAPI with the same operations and zero DB init."""
    assert DEFAULT_SNAPSHOT_PATH.is_file()
    raw_bytes = DEFAULT_SNAPSHOT_PATH.read_bytes()
    assert b"\r\n" not in raw_bytes

    errors = validate_openapi_contract(fastapi_app, snapshot_path=DEFAULT_SNAPSHOT_PATH)
    assert errors == [], f"Unexpected OpenAPI drift: {errors}"

    snapshot_schema = json.loads(raw_bytes.decode("utf-8"))
    http_methods = {"get", "post", "put", "patch", "delete", "options", "head"}
    snapshot_ops = sum(
        1
        for path_item in snapshot_schema["paths"].values()
        if isinstance(path_item, dict)
        for method in path_item
        if method.lower() in http_methods
    )
    registered = extract_registered_routes(fastapi_app)
    assert snapshot_ops == registered.openapi_total == 86
    assert len(registered.operational_routes) == 2
    assert len(registered.functional_routes) == 84

    # Historical v2.3.0 snapshot remains preserved
    assert (REPO_ROOT / "frontend" / "openapi" / "ordura_api_v2.3.0.json").is_file()
    assert app_engine_proxy.is_initialized is False


def test_openapi_drift_detected_when_route_added_or_removed() -> None:
    """Validator detects missing live operations and stale phantom operations."""
    tampered = copy.deepcopy(extract_canonical_openapi_schema(fastapi_app))
    tampered["paths"].pop("/api/v1/orders", None)
    tampered["paths"]["/api/v1/phantom-endpoint"] = {
        "get": {"responses": {"200": {"description": "Phantom"}}}
    }

    tampered_bytes = serialize_openapi_schema(tampered).encode("utf-8")
    errors = validate_openapi_contract(fastapi_app, snapshot_bytes=tampered_bytes)

    assert any("missing from snapshot" in err and "/api/v1/orders" in err for err in errors), errors
    assert any(
        "Stale OpenAPI operation" in err and "/api/v1/phantom-endpoint" in err for err in errors
    ), errors


def test_openapi_drift_detected_when_component_schema_or_operation_changes() -> None:
    """Validator detects schema mutations in both operation definitions and components.schemas."""
    tampered = copy.deepcopy(extract_canonical_openapi_schema(fastapi_app))
    tampered["paths"]["/api/v1/health"]["get"]["summary"] = "Mutated Health Summary"
    tampered["components"]["schemas"]["HealthResponse"]["properties"]["injected_field"] = {
        "type": "string"
    }

    tampered_bytes = serialize_openapi_schema(tampered).encode("utf-8")
    errors = validate_openapi_contract(fastapi_app, snapshot_bytes=tampered_bytes)

    assert any("operation schema drift" in err and "/api/v1/health" in err for err in errors), errors
    assert any(
        "Component schema definition drift" in err and "HealthResponse" in err for err in errors
    ), errors


def test_openapi_drift_detected_on_crlf_and_write_is_deterministic(tmp_path: Path) -> None:
    """CRLF line endings fail closed, and repeated writes produce byte-identical LF output."""
    out_a = tmp_path / "a.json"
    out_b = tmp_path / "b.json"

    ops_a, schemas_a = write_openapi_snapshot(fastapi_app, snapshot_path=out_a)
    ops_b, schemas_b = write_openapi_snapshot(fastapi_app, snapshot_path=out_b)
    assert (ops_a, schemas_a) == (ops_b, schemas_b)
    assert ops_a == 86

    bytes_a = out_a.read_bytes()
    bytes_b = out_b.read_bytes()
    assert b"\r\n" not in bytes_a
    assert hashlib.sha256(bytes_a).hexdigest() == hashlib.sha256(bytes_b).hexdigest()
    assert validate_openapi_contract(fastapi_app, snapshot_path=out_a) == []

    # Converting LF to CRLF must be flagged by validator
    crlf_bytes = bytes_a.replace(b"\n", b"\r\n")
    crlf_errors = validate_openapi_contract(fastapi_app, snapshot_bytes=crlf_bytes)
    assert any("CRLF" in err for err in crlf_errors), crlf_errors


def test_openapi_cli_main_check_returns_zero() -> None:
    """CLI entrypoint `--check` passes with exit code 0 on committed snapshot."""
    assert check_openapi_main(["--check"]) == 0
    assert app_engine_proxy.is_initialized is False
