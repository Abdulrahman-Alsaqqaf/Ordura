"""
CLI Entrypoint & Comprehensive `REV_006` Verification Suite for the ORDURA 180-Day Synthetic Dataset.

Usage:
    python scripts/generate_synthetic_dataset.py --seed 20261225 --days 180 --output scratch/synthetic_rev006_180d --verify

Architectural Guardrails:
- `backend/app/ml/**` remains 100% pure Python stdlib with zero imports from `intake_service`,
  `workers/*`, `order_management_service`, `FastAPI`, `SQLAlchemy`, or `Pydantic`.
- Cross-checking against `compute_order_content_hash_v1`, `compute_fallback_status_fingerprint`,
  `normalize_catalog_item_name`, `normalize_optional_external_item_id`, and `T53` hygiene rules
  occurs EXCLUSIVELY inside `--verify` in this CLI script.
"""

from __future__ import annotations

import argparse
import ast
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Callable
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.ml.synthetic import (  # noqa: E402
    CSV_FILE_SPECS,
    DEFAULT_DAYS,
    DEFAULT_SEED,
    ExportedDatasetSummary,
    SyntheticGeneratorConfig,
    export_synthetic_dataset_to_csv,
    generate_synthetic_dataset,
)
from backend.app.ml.synthetic.domain_generator import (  # noqa: E402
    FORBIDDEN_T53_MARKERS,
    PARTNER_A_RAW_STATUS_BY_CANONICAL,
    PARTNER_B_RAW_STATUS_BY_CANONICAL,
)

DEFAULT_OUTPUT_DIR = Path("scratch/synthetic_rev006_180d")

_WHOLE_INT_RE = re.compile(r"^\d+$")
_WHOLE_3DP_RE = re.compile(r"^\d+\.000$")
_UTC_MS_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_EMAIL_LIKE_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")

_PARTNER_A_ALLOWED_EXTRAS_KEYS: frozenset[str] = frozenset(
    {
        "batch_id",
        "channel",
        "schema_hint",
        "locale",
        "brand_tag",
        "platform_region",
        "fulfillment_mode",
        "is_scheduled",
        "payment_method_category",
        "platform_tags",
        "partner_meta",
    }
)
_PARTNER_B_ALLOWED_EXTRAS_KEYS: frozenset[str] = frozenset(
    {
        "service_channel",
        "pos_terminal_type",
        "order_origin_code",
        "dispatch_meta",
    }
)

_FORBIDDEN_ML_IMPORT_PREFIXES: tuple[str, ...] = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "asyncpg",
    "pydantic",
    "alembic",
    "backend.app.services.intake_service",
    "backend.app.services.order_management_service",
    "backend.app.workers",
    "backend.app.models",
    "backend.app.api",
)


class SyntheticDatasetVerificationError(RuntimeError):
    """Raised when any `--verify` check detects schema, hash, arithmetic, or hygiene drift."""


@dataclass(frozen=True)
class _ProductionVerificationOracles:
    mode: str
    compute_content_hash_from_csv_order: Callable[[dict[str, str], list[dict[str, str]]], str]
    compute_fallback_fingerprint_from_csv: Callable[
        [uuid.UUID, uuid.UUID, uuid.UUID, str, str, datetime], str
    ]
    normalize_catalog_item_name: Callable[[str], str]
    normalize_optional_external_item_id: Callable[[str | None], str | None]
    t53_forbidden_brands: tuple[str, ...]
    t53_synthetic_email_domain: str


def _parse_utc_ms_iso(ts_str: str, *, context: str) -> datetime:
    if not _UTC_MS_ISO_RE.match(ts_str):
        raise SyntheticDatasetVerificationError(
            f"Invalid UTC millisecond timestamp at {context}: {ts_str!r}"
        )
    dt = datetime.fromisoformat(ts_str[:-1] + "+00:00").astimezone(timezone.utc)
    if dt.microsecond % 1000 != 0:
        raise SyntheticDatasetVerificationError(
            f"Sub-millisecond drift detected at {context}: {ts_str!r}"
        )
    return dt


def _parse_uuid_strict(raw: str, *, context: str) -> uuid.UUID:
    try:
        parsed = uuid.UUID(raw)
    except ValueError as exc:
        raise SyntheticDatasetVerificationError(
            f"Invalid UUID format at {context}: {raw!r}"
        ) from exc
    if str(parsed) != raw:
        raise SyntheticDatasetVerificationError(
            f"Non-canonical UUID casing/formatting at {context}: {raw!r}"
        )
    return parsed


def _load_catalog_normalization_module_direct() -> Any:
    """Loads `backend/app/services/catalog_normalization.py` directly without `services/__init__.py`."""
    mod_path = REPO_ROOT / "backend" / "app" / "services" / "catalog_normalization.py"
    spec = importlib.util.spec_from_file_location("_verify_catalog_normalization", mod_path)
    if spec is None or spec.loader is None:
        raise SyntheticDatasetVerificationError(f"Cannot load {mod_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _extract_t53_constants_from_seed_script() -> tuple[tuple[str, ...], str]:
    """Extracts `_FORBIDDEN_REAL_BRANDS` and `SYNTHETIC_EMAIL_DOMAIN` from `seed_phase2_mvp_fixtures.py`."""
    seed_path = REPO_ROOT / "scripts" / "seed_phase2_mvp_fixtures.py"
    tree = ast.parse(seed_path.read_text(encoding="utf-8"), filename=str(seed_path))
    forbidden_brands: tuple[str, ...] | None = None
    email_domain: str | None = None

    for node in tree.body:
        target_name: str | None = None
        value_node: ast.AST | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_name = node.targets[0].id
            value_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            value_node = node.value

        if target_name == "_FORBIDDEN_REAL_BRANDS" and value_node is not None:
            evaluated = ast.literal_eval(value_node)
            forbidden_brands = tuple(str(x) for x in evaluated)
        elif target_name == "SYNTHETIC_EMAIL_DOMAIN" and value_node is not None:
            email_domain = str(ast.literal_eval(value_node))

    if not forbidden_brands or not email_domain:
        raise SyntheticDatasetVerificationError(
            "Could not extract T53 hygiene constants from scripts/seed_phase2_mvp_fixtures.py."
        )
    return forbidden_brands, email_domain


def _load_production_verification_oracles() -> _ProductionVerificationOracles:
    """
    Loads the production hash & normalization functions from `order_management_service.py` and
    `catalog_normalization.py` ONLY inside `--verify`.

    - Uses direct module imports when third-party backend dependencies (`pydantic`, `sqlalchemy`)
      are installed in the active Python environment (e.g., CI / developer virtualenv).
    - Falls back cleanly on bare stdlib Python machines by loading `catalog_normalization.py`
      directly via `importlib.util` and compiling the exact pure AST function definitions
      (`format_utc_ms_iso`, `format_decimal_3dp`, `_serialize_options_for_canonical_json`,
      `compute_order_content_hash_v1`, `compute_fallback_status_fingerprint`) directly from
      `backend/app/services/order_management_service.py`.
    """
    t53_brands, t53_domain = _extract_t53_constants_from_seed_script()

    try:
        from backend.app.schemas.ingestion import (
            CanonicalItemOption,
            CanonicalOrderItem,
            NormalizedCanonicalEvent,
            ResolvedEvent,
            SourceConfigSnapshot,
            build_ordering_key,
        )
        from backend.app.services.catalog_normalization import (
            normalize_catalog_item_name,
            normalize_optional_external_item_id,
        )
        from backend.app.services.order_management_service import (
            compute_fallback_status_fingerprint,
            compute_order_content_hash_v1,
        )
        from scripts.seed_phase2_mvp_fixtures import validate_synthetic_fixture_hygiene

        # Execute T53 seed fixture hygiene validator directly when dependencies are present
        validate_synthetic_fixture_hygiene()

        def _hash_via_direct_service(
            order_row: dict[str, str],
            item_rows: list[dict[str, str]],
        ) -> str:
            canonical_items: list[CanonicalOrderItem] = []
            for ir in sorted(item_rows, key=lambda r: int(r["line_no"])):
                opts_raw = ir["options"]
                if opts_raw == "":
                    opts_tuple = None
                else:
                    parsed_opts = json.loads(opts_raw)
                    opts_tuple = tuple(
                        CanonicalItemOption(
                            name=o["name"],
                            price_delta=Decimal(o["price_delta"]),
                            quantity=int(o["quantity"]),
                        )
                        for o in parsed_opts
                    )
                canonical_items.append(
                    CanonicalOrderItem(
                        line_no=int(ir["line_no"]),
                        external_item_id=ir["external_item_id"] or None,
                        item_name=ir["item_name"],
                        item_description=ir["item_description"] or None,
                        unit_price=Decimal(ir["unit_price"]),
                        quantity=int(ir["quantity"]),
                        line_total=Decimal(ir["line_total"]),
                        options=opts_tuple,
                    )
                )

            placed_dt = _parse_utc_ms_iso(order_row["placed_at"], context="orders.placed_at")
            status_ev_dt = _parse_utc_ms_iso(
                order_row["status_event_time"], context="orders.status_event_time"
            )
            has_ver = order_row["source_version"] != ""
            src_code = "mock_partner_a" if has_ver else "mock_partner_b"
            fresh_mode = "VERSION" if has_ver else "UPDATED_AT"
            raw_st = order_row["source_status_raw"] or "ORDER_CREATED"
            can_st = order_row["status"]

            norm_ev = NormalizedCanonicalEvent(
                schema_version=1,
                kind="ORDER_UPSERT",
                source_code=src_code,
                external_store_id="VERIFY-STORE",
                external_order_id=order_row["external_order_id"],
                external_event_id="verify-evt",
                event_time=status_ev_dt,
                source_status_raw=raw_st,
                source_version=int(order_row["source_version"]) if has_ver else None,
                source_updated_at=(
                    _parse_utc_ms_iso(
                        order_row["source_updated_at"], context="orders.source_updated_at"
                    )
                    if order_row["source_updated_at"] != ""
                    else None
                ),
                placed_at=placed_dt,
                currency=order_row["currency"],
                total_amount=Decimal(order_row["total_amount"]),
                subtotal_amount=(
                    Decimal(order_row["subtotal_amount"])
                    if order_row["subtotal_amount"] != ""
                    else None
                ),
                discount_total=(
                    Decimal(order_row["discount_total"])
                    if order_row["discount_total"] != ""
                    else None
                ),
                delivery_fee=(
                    Decimal(order_row["delivery_fee"])
                    if order_row["delivery_fee"] != ""
                    else None
                ),
                tax_total=(
                    Decimal(order_row["tax_total"]) if order_row["tax_total"] != "" else None
                ),
                items=tuple(canonical_items),
                cancelled_at=(
                    _parse_utc_ms_iso(order_row["cancelled_at"], context="orders.cancelled_at")
                    if order_row["cancelled_at"] != ""
                    else None
                ),
                cancel_reason_raw=order_row["cancel_reason_raw"] or None,
                has_quality_warning=order_row["has_quality_warning"] == "true",
                source_extras=(
                    json.loads(order_row["source_extras"])
                    if order_row["source_extras"] != ""
                    else None
                ),
            )
            snap = SourceConfigSnapshot(
                source_id=uuid.UUID(order_row["source_id"]),
                freshness_mode=fresh_mode,
                require_freshness_token=has_ver,
                latest_snapshot_guaranteed=True,
                declared_timezone=None if has_ver else "Asia/Aden",
                active_mapping_version=1,
                status_mappings={raw_st: can_st},
            )
            resolved = ResolvedEvent(
                tenant_id=uuid.UUID(order_row["tenant_id"]),
                branch_id=uuid.UUID(order_row["branch_id"]),
                source_id=uuid.UUID(order_row["source_id"]),
                integration_id=uuid.UUID(order_row["integration_id"]),
                raw_event_id=uuid.UUID("00000000-0000-4000-8000-000000000001"),
                job_id=uuid.UUID("00000000-0000-4000-8000-000000000002"),
                event_ordinal=0,
                received_at=_parse_utc_ms_iso(
                    order_row["received_at"], context="orders.received_at"
                ),
                event=norm_ev,
                source_config=snap,
                ordering_key=build_ordering_key(
                    order_row["tenant_id"],
                    order_row["source_id"],
                    order_row["integration_id"],
                    norm_ev.external_order_id,
                ),
                canonical_status=can_st,
                mapping_version=1,
            )
            return compute_order_content_hash_v1(resolved)

        def _fallback_via_direct_service(
            tenant_id: uuid.UUID,
            source_id: uuid.UUID,
            integration_id: uuid.UUID,
            external_order_id: str,
            canonical_status: str,
            event_time: datetime,
        ) -> str:
            return compute_fallback_status_fingerprint(
                tenant_id=tenant_id,
                source_id=source_id,
                integration_id=integration_id,
                external_order_id=external_order_id,
                canonical_status=canonical_status,  # type: ignore[arg-type]
                event_time=event_time,
            )

        return _ProductionVerificationOracles(
            mode="direct_runtime_import",
            compute_content_hash_from_csv_order=_hash_via_direct_service,
            compute_fallback_fingerprint_from_csv=_fallback_via_direct_service,
            normalize_catalog_item_name=normalize_catalog_item_name,
            normalize_optional_external_item_id=normalize_optional_external_item_id,
            t53_forbidden_brands=t53_brands,
            t53_synthetic_email_domain=t53_domain,
        )

    except ImportError:
        # Bare stdlib / partial Python environment: load `catalog_normalization.py` directly via importlib
        # and compile the exact AST function definitions from `order_management_service.py`.
        cat_mod = _load_catalog_normalization_module_direct()

        oms_path = REPO_ROOT / "backend" / "app" / "services" / "order_management_service.py"
        oms_source = oms_path.read_text(encoding="utf-8")
        oms_tree = ast.parse(oms_source, filename=str(oms_path))

        target_fn_names = {
            "format_utc_ms_iso",
            "format_decimal_3dp",
            "_serialize_options_for_canonical_json",
            "compute_order_content_hash_v1",
            "compute_fallback_status_fingerprint",
        }
        extracted_fns = [
            node
            for node in oms_tree.body
            if isinstance(node, ast.FunctionDef) and node.name in target_fn_names
        ]
        if len(extracted_fns) != len(target_fn_names):
            found = {n.name for n in extracted_fns}
            missing = sorted(target_fn_names - found)
            raise SyntheticDatasetVerificationError(
                f"Failed to extract functions {missing} from order_management_service.py"
            )

        future_import = ast.ImportFrom(
            module="__future__",
            names=[ast.alias(name="annotations", asname=None)],
            level=0,
        )
        isolated_module_ast = ast.Module(body=[future_import, *extracted_fns], type_ignores=[])
        ast.fix_missing_locations(isolated_module_ast)

        @dataclass(frozen=True)
        class _StdlibOptStub:
            name: str
            price_delta: Decimal
            quantity: int

        @dataclass(frozen=True)
        class _StdlibItemStub:
            line_no: int
            external_item_id: str | None
            item_name: str
            item_description: str | None
            unit_price: Decimal
            quantity: int
            line_total: Decimal
            options: tuple[_StdlibOptStub, ...] | None

        @dataclass(frozen=True)
        class _StdlibEventStub:
            kind: str
            external_order_id: str
            placed_at: datetime
            currency: str
            total_amount: Decimal
            subtotal_amount: Decimal | None
            discount_total: Decimal | None
            delivery_fee: Decimal | None
            tax_total: Decimal | None
            items: tuple[_StdlibItemStub, ...]

        @dataclass(frozen=True)
        class _StdlibResolvedEventStub:
            tenant_id: uuid.UUID
            branch_id: uuid.UUID
            source_id: uuid.UUID
            integration_id: uuid.UUID
            event: _StdlibEventStub

        exec_ns: dict[str, Any] = {
            "__builtins__": __builtins__,
            "Decimal": Decimal,
            "MONEY_QUANTIZE_UNIT": Decimal("0.001"),
            "ResolvedEvent": _StdlibResolvedEventStub,
            "datetime": datetime,
            "timezone": timezone,
            "hashlib": hashlib,
            "json": json,
            "uuid": uuid,
        }
        exec(compile(isolated_module_ast, filename=str(oms_path), mode="exec"), exec_ns)

        oms_content_hash_fn = exec_ns["compute_order_content_hash_v1"]
        oms_fallback_fn = exec_ns["compute_fallback_status_fingerprint"]

        def _hash_via_oms_ast(
            order_row: dict[str, str],
            item_rows: list[dict[str, str]],
        ) -> str:
            stub_items: list[_StdlibItemStub] = []
            for ir in sorted(item_rows, key=lambda r: int(r["line_no"])):
                opts_raw = ir["options"]
                if opts_raw == "":
                    opts_tuple = None
                else:
                    parsed_opts = json.loads(opts_raw)
                    opts_tuple = tuple(
                        _StdlibOptStub(
                            name=o["name"],
                            price_delta=Decimal(o["price_delta"]),
                            quantity=int(o["quantity"]),
                        )
                        for o in parsed_opts
                    )
                stub_items.append(
                    _StdlibItemStub(
                        line_no=int(ir["line_no"]),
                        external_item_id=ir["external_item_id"] or None,
                        item_name=ir["item_name"],
                        item_description=ir["item_description"] or None,
                        unit_price=Decimal(ir["unit_price"]),
                        quantity=int(ir["quantity"]),
                        line_total=Decimal(ir["line_total"]),
                        options=opts_tuple,
                    )
                )
            ev_stub = _StdlibEventStub(
                kind="ORDER_UPSERT",
                external_order_id=order_row["external_order_id"],
                placed_at=_parse_utc_ms_iso(order_row["placed_at"], context="orders.placed_at"),
                currency=order_row["currency"],
                total_amount=Decimal(order_row["total_amount"]),
                subtotal_amount=(
                    Decimal(order_row["subtotal_amount"])
                    if order_row["subtotal_amount"] != ""
                    else None
                ),
                discount_total=(
                    Decimal(order_row["discount_total"])
                    if order_row["discount_total"] != ""
                    else None
                ),
                delivery_fee=(
                    Decimal(order_row["delivery_fee"])
                    if order_row["delivery_fee"] != ""
                    else None
                ),
                tax_total=(
                    Decimal(order_row["tax_total"]) if order_row["tax_total"] != "" else None
                ),
                items=tuple(stub_items),
            )
            resolved_stub = _StdlibResolvedEventStub(
                tenant_id=uuid.UUID(order_row["tenant_id"]),
                branch_id=uuid.UUID(order_row["branch_id"]),
                source_id=uuid.UUID(order_row["source_id"]),
                integration_id=uuid.UUID(order_row["integration_id"]),
                event=ev_stub,
            )
            return str(oms_content_hash_fn(resolved_stub))

        def _fallback_via_oms_ast(
            tenant_id: uuid.UUID,
            source_id: uuid.UUID,
            integration_id: uuid.UUID,
            external_order_id: str,
            canonical_status: str,
            event_time: datetime,
        ) -> str:
            return str(
                oms_fallback_fn(
                    tenant_id=tenant_id,
                    source_id=source_id,
                    integration_id=integration_id,
                    external_order_id=external_order_id,
                    canonical_status=canonical_status,
                    event_time=event_time,
                )
            )

        return _ProductionVerificationOracles(
            mode="stdlib_ast_and_direct_importlib_oracle",
            compute_content_hash_from_csv_order=_hash_via_oms_ast,
            compute_fallback_fingerprint_from_csv=_fallback_via_oms_ast,
            normalize_catalog_item_name=cat_mod.normalize_catalog_item_name,
            normalize_optional_external_item_id=cat_mod.normalize_optional_external_item_id,
            t53_forbidden_brands=t53_brands,
            t53_synthetic_email_domain=t53_domain,
        )


def _read_csv_strict(path: Path, *, expected_headers: tuple[str, ...]) -> list[dict[str, str]]:
    if not path.is_file():
        raise SyntheticDatasetVerificationError(f"Missing expected CSV artifact: {path}")
    raw_bytes = path.read_bytes()
    if b"\r\n" in raw_bytes:
        raise SyntheticDatasetVerificationError(
            f"CRLF line endings detected in {path.name}; strict LF ('\\n') required."
        )
    text = raw_bytes.decode("utf-8")
    reader = csv.reader(text.splitlines())
    try:
        actual_headers = tuple(next(reader))
    except StopIteration as exc:
        raise SyntheticDatasetVerificationError(f"CSV file {path.name} is empty.") from exc

    if actual_headers != expected_headers:
        raise SyntheticDatasetVerificationError(
            f"Header mismatch in {path.name}: expected {expected_headers}, got {actual_headers}"
        )

    rows: list[dict[str, str]] = []
    for line_idx, raw_row in enumerate(reader, start=2):
        if len(raw_row) != len(expected_headers):
            raise SyntheticDatasetVerificationError(
                f"Column count mismatch in {path.name}:{line_idx}: "
                f"expected {len(expected_headers)}, got {len(raw_row)}"
            )
        rows.append(dict(zip(expected_headers, raw_row)))
    return rows


def _verify_ml_package_ast_boundaries() -> int:
    """Verifies that `backend/app/ml/**/*.py` contains ZERO forbidden imports and ZERO bare `assert`."""
    ml_root = REPO_ROOT / "backend" / "app" / "ml"
    py_files = sorted(ml_root.rglob("*.py"))
    if not py_files:
        raise SyntheticDatasetVerificationError("No Python files found under backend/app/ml.")

    for py_path in py_files:
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assert):
                raise SyntheticDatasetVerificationError(
                    f"Bare 'assert' forbidden in {py_path.relative_to(REPO_ROOT)}:{node.lineno}"
                )
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if any(
                        alias.name == p or alias.name.startswith(f"{p}.")
                        for p in _FORBIDDEN_ML_IMPORT_PREFIXES
                    ):
                        raise SyntheticDatasetVerificationError(
                            f"Forbidden WS-4 import '{alias.name}' in "
                            f"{py_path.relative_to(REPO_ROOT)}:{node.lineno}"
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                mod = node.module
                if any(
                    mod == p or mod.startswith(f"{p}.")
                    for p in _FORBIDDEN_ML_IMPORT_PREFIXES
                ):
                    raise SyntheticDatasetVerificationError(
                        f"Forbidden WS-4 import from '{mod}' in "
                        f"{py_path.relative_to(REPO_ROOT)}:{node.lineno}"
                    )
    return len(py_files)


def run_comprehensive_verification(
    summary: ExportedDatasetSummary,
    *,
    config: SyntheticGeneratorConfig,
) -> dict[str, Any]:
    """
    Executes all 6 mandatory verification categories directly against the exported CSV files
    on disk and returns a structured verification report.
    """
    out_dir = summary.output_dir
    oracles = _load_production_verification_oracles()
    checked_ml_files = _verify_ml_package_ast_boundaries()

    tables: dict[str, list[dict[str, str]]] = {
        filename: _read_csv_strict(out_dir / filename, expected_headers=headers)
        for filename, headers in CSV_FILE_SPECS.items()
    }

    # Verify manifest checksums & row counts match actual files on disk
    if not summary.manifest_path.is_file():
        raise SyntheticDatasetVerificationError("Missing ground_truth_manifest.json.")
    manifest_raw = summary.manifest_path.read_bytes()
    if b"\r\n" in manifest_raw:
        raise SyntheticDatasetVerificationError("CRLF detected in ground_truth_manifest.json.")
    manifest = json.loads(manifest_raw.decode("utf-8"))

    for filename, rows in tables.items():
        file_info = manifest["files"].get(filename)
        if file_info is None:
            raise SyntheticDatasetVerificationError(f"Manifest missing entry for {filename}.")
        actual_sha = hashlib.sha256((out_dir / filename).read_bytes()).hexdigest()
        if actual_sha != file_info["sha256"]:
            raise SyntheticDatasetVerificationError(f"SHA-256 mismatch in manifest for {filename}.")
        if len(rows) != file_info["row_count"]:
            raise SyntheticDatasetVerificationError(f"Row count mismatch in manifest for {filename}.")

    # =========================================================================
    # Check 4A: Primary Keys, Unique Constraints, and Dimension Table Integrity
    # =========================================================================
    tenants_by_id: dict[str, dict[str, str]] = {}
    tenant_slugs: set[str] = set()
    for r in tables["tenants.csv"]:
        _parse_uuid_strict(r["id"], context="tenants.id")
        _parse_utc_ms_iso(r["created_at"], context="tenants.created_at")
        _parse_utc_ms_iso(r["updated_at"], context="tenants.updated_at")
        if r["id"] in tenants_by_id:
            raise SyntheticDatasetVerificationError(f"Duplicate tenant id: {r['id']}")
        if r["slug"] in tenant_slugs:
            raise SyntheticDatasetVerificationError(f"Duplicate tenant slug: {r['slug']}")
        tenants_by_id[r["id"]] = r
        tenant_slugs.add(r["slug"])
    if len(tenants_by_id) != 2:
        raise SyntheticDatasetVerificationError(f"Expected 2 tenants, got {len(tenants_by_id)}.")

    branches_by_id: dict[str, dict[str, str]] = {}
    branch_tenant_codes: set[tuple[str, str]] = set()
    for r in tables["branches.csv"]:
        _parse_uuid_strict(r["id"], context="branches.id")
        _parse_uuid_strict(r["tenant_id"], context="branches.tenant_id")
        _parse_utc_ms_iso(r["created_at"], context="branches.created_at")
        _parse_utc_ms_iso(r["updated_at"], context="branches.updated_at")
        if r["tenant_id"] not in tenants_by_id:
            raise SyntheticDatasetVerificationError(f"Orphan branch.tenant_id: {r['tenant_id']}")
        if r["id"] in branches_by_id:
            raise SyntheticDatasetVerificationError(f"Duplicate branch id: {r['id']}")
        key = (r["tenant_id"], r["code"])
        if key in branch_tenant_codes:
            raise SyntheticDatasetVerificationError(f"Duplicate (tenant_id, branch.code): {key}")
        branches_by_id[r["id"]] = r
        branch_tenant_codes.add(key)
    if len(branches_by_id) != 3:
        raise SyntheticDatasetVerificationError(f"Expected 3 branches, got {len(branches_by_id)}.")

    partners_by_id: dict[str, dict[str, str]] = {}
    partner_codes: set[str] = set()
    for r in tables["delivery_partners.csv"]:
        _parse_uuid_strict(r["id"], context="delivery_partners.id")
        _parse_utc_ms_iso(r["created_at"], context="delivery_partners.created_at")
        _parse_utc_ms_iso(r["updated_at"], context="delivery_partners.updated_at")
        if r["id"] in partners_by_id or r["code"] in partner_codes:
            raise SyntheticDatasetVerificationError(f"Duplicate delivery_partner: {r}")
        partners_by_id[r["id"]] = r
        partner_codes.add(r["code"])
    if partner_codes != {"mock_partner_a", "mock_partner_b"}:
        raise SyntheticDatasetVerificationError(f"Unexpected partner codes: {partner_codes}")

    integrations_by_id: dict[str, dict[str, str]] = {}
    int_tenant_source: set[tuple[str, str]] = set()
    for r in tables["integrations.csv"]:
        _parse_uuid_strict(r["id"], context="integrations.id")
        _parse_uuid_strict(r["tenant_id"], context="integrations.tenant_id")
        _parse_uuid_strict(r["source_id"], context="integrations.source_id")
        _parse_utc_ms_iso(r["created_at"], context="integrations.created_at")
        _parse_utc_ms_iso(r["updated_at"], context="integrations.updated_at")
        if r["tenant_id"] not in tenants_by_id or r["source_id"] not in partners_by_id:
            raise SyntheticDatasetVerificationError(f"Invalid FK in integrations.csv: {r}")
        if r["id"] in integrations_by_id:
            raise SyntheticDatasetVerificationError(f"Duplicate integration id: {r['id']}")
        ts_key = (r["tenant_id"], r["source_id"])
        if ts_key in int_tenant_source:
            raise SyntheticDatasetVerificationError(f"Duplicate (tenant_id, source_id): {ts_key}")
        integrations_by_id[r["id"]] = r
        int_tenant_source.add(ts_key)

    bpm_by_id: dict[str, dict[str, str]] = {}
    bpm_by_int_store: dict[tuple[str, str], dict[str, str]] = {}
    bpm_by_tenant_int_branch: dict[tuple[str, str, str], str] = {}
    for r in tables["branch_partner_mappings.csv"]:
        _parse_uuid_strict(r["id"], context="bpm.id")
        _parse_uuid_strict(r["tenant_id"], context="bpm.tenant_id")
        _parse_uuid_strict(r["branch_id"], context="bpm.branch_id")
        _parse_uuid_strict(r["integration_id"], context="bpm.integration_id")
        _parse_utc_ms_iso(r["created_at"], context="bpm.created_at")
        _parse_utc_ms_iso(r["updated_at"], context="bpm.updated_at")
        branch = branches_by_id.get(r["branch_id"])
        integ = integrations_by_id.get(r["integration_id"])
        if branch is None or integ is None:
            raise SyntheticDatasetVerificationError(f"Orphan FK in branch_partner_mappings: {r}")
        if branch["tenant_id"] != r["tenant_id"] or integ["tenant_id"] != r["tenant_id"]:
            raise SyntheticDatasetVerificationError(
                f"Composite FK tenant mismatch in branch_partner_mappings: {r}"
            )
        is_key = (r["integration_id"], r["external_store_id"])
        if r["id"] in bpm_by_id or is_key in bpm_by_int_store:
            raise SyntheticDatasetVerificationError(f"Duplicate store mapping key: {is_key}")
        bpm_by_id[r["id"]] = r
        bpm_by_int_store[is_key] = r
        bpm_by_tenant_int_branch[(r["tenant_id"], r["integration_id"], r["branch_id"])] = (
            r["external_store_id"]
        )

    menu_items_by_id: dict[str, dict[str, str]] = {}
    menu_tenant_skus: set[tuple[str, str]] = set()
    for r in tables["menu_items.csv"]:
        _parse_uuid_strict(r["id"], context="menu_items.id")
        _parse_uuid_strict(r["tenant_id"], context="menu_items.tenant_id")
        _parse_utc_ms_iso(r["created_at"], context="menu_items.created_at")
        _parse_utc_ms_iso(r["updated_at"], context="menu_items.updated_at")
        if r["tenant_id"] not in tenants_by_id:
            raise SyntheticDatasetVerificationError(f"Orphan menu_item tenant: {r}")
        sku_key = (r["tenant_id"], r["internal_sku"])
        if r["id"] in menu_items_by_id or sku_key in menu_tenant_skus:
            raise SyntheticDatasetVerificationError(f"Duplicate menu_item key: {sku_key}")
        # Verify display name passes OAD-01 normalization cleanly
        _ = oracles.normalize_catalog_item_name(r["canonical_name_ar"])
        menu_items_by_id[r["id"]] = r
        menu_tenant_skus.add(sku_key)

    # Partner Menu Item Mappings (`OAD-01` & `Migration 005` constraints)
    pmim_ext_index: dict[tuple[str, str, str, str], str] = {}
    pmim_name_index: dict[tuple[str, str, str, str], str] = {}
    pmim_ids: set[str] = set()
    for r in tables["partner_menu_item_mappings.csv"]:
        _parse_uuid_strict(r["id"], context="pmim.id")
        _parse_uuid_strict(r["tenant_id"], context="pmim.tenant_id")
        _parse_uuid_strict(r["integration_id"], context="pmim.integration_id")
        _parse_uuid_strict(r["menu_item_id"], context="pmim.menu_item_id")
        _parse_utc_ms_iso(r["created_at"], context="pmim.created_at")
        _parse_utc_ms_iso(r["updated_at"], context="pmim.updated_at")
        if r["id"] in pmim_ids:
            raise SyntheticDatasetVerificationError(f"Duplicate pmim.id: {r['id']}")
        pmim_ids.add(r["id"])

        integ = integrations_by_id.get(r["integration_id"])
        m_item = menu_items_by_id.get(r["menu_item_id"])
        if integ is None or m_item is None:
            raise SyntheticDatasetVerificationError(f"Orphan FK in pmim: {r}")
        if integ["tenant_id"] != r["tenant_id"] or m_item["tenant_id"] != r["tenant_id"]:
            raise SyntheticDatasetVerificationError(f"Cross-tenant FK violation in pmim: {r}")
        if r["external_store_id"] != "" and (r["integration_id"], r["external_store_id"]) not in bpm_by_int_store:
            raise SyntheticDatasetVerificationError(
                f"pmim.external_store_id does not match an active branch_partner_mapping: {r}"
            )

        method = r["match_method"]
        if method == "EXTERNAL_ID":
            if r["external_item_id"] == "" or r["normalized_name_key"] != "":
                raise SyntheticDatasetVerificationError(
                    f"ck_pmim_method_key_exclusivity violated for EXTERNAL_ID: {r}"
                )
            norm_ext = oracles.normalize_optional_external_item_id(r["external_item_id"])
            if norm_ext != r["external_item_id"]:
                raise SyntheticDatasetVerificationError(
                    f"Non-normalized external_item_id in pmim: {r['external_item_id']!r}"
                )
            ekey = (r["tenant_id"], r["integration_id"], r["external_store_id"], norm_ext)
            if ekey in pmim_ext_index:
                raise SyntheticDatasetVerificationError(f"Duplicate EXTERNAL_ID pmim scope: {ekey}")
            pmim_ext_index[ekey] = r["menu_item_id"]
        elif method == "NORMALIZED_NAME":
            if r["normalized_name_key"] == "" or r["external_item_id"] != "":
                raise SyntheticDatasetVerificationError(
                    f"ck_pmim_method_key_exclusivity violated for NORMALIZED_NAME: {r}"
                )
            norm_name = oracles.normalize_catalog_item_name(r["normalized_name_key"])
            if norm_name != r["normalized_name_key"]:
                raise SyntheticDatasetVerificationError(
                    f"normalized_name_key drift vs catalog_normalization.py: "
                    f"{r['normalized_name_key']!r} != {norm_name!r}"
                )
            nkey = (r["tenant_id"], r["integration_id"], r["external_store_id"], norm_name)
            if nkey in pmim_name_index:
                raise SyntheticDatasetVerificationError(
                    f"Duplicate NORMALIZED_NAME pmim scope: {nkey}"
                )
            pmim_name_index[nkey] = r["menu_item_id"]
        else:
            raise SyntheticDatasetVerificationError(f"Invalid pmim.match_method: {method!r}")

    # =========================================================================
    # Checks 1, 2, 3 & 4B: Orders, Order Items, Monetary Rules, Arithmetic & Hashes
    # =========================================================================
    orders_by_id: dict[str, dict[str, str]] = {}
    canonical_order_keys: set[tuple[str, str, str, str]] = set()
    for r in tables["orders.csv"]:
        _parse_uuid_strict(r["id"], context="orders.id")
        _parse_uuid_strict(r["tenant_id"], context="orders.tenant_id")
        _parse_uuid_strict(r["branch_id"], context="orders.branch_id")
        _parse_uuid_strict(r["source_id"], context="orders.source_id")
        _parse_uuid_strict(r["integration_id"], context="orders.integration_id")
        if r["id"] in orders_by_id:
            raise SyntheticDatasetVerificationError(f"Duplicate order.id: {r['id']}")

        branch = branches_by_id.get(r["branch_id"])
        integ = integrations_by_id.get(r["integration_id"])
        partner = partners_by_id.get(r["source_id"])
        if branch is None or integ is None or partner is None:
            raise SyntheticDatasetVerificationError(f"Orphan FK in orders.csv: {r['id']}")
        if (
            branch["tenant_id"] != r["tenant_id"]
            or integ["tenant_id"] != r["tenant_id"]
            or integ["source_id"] != r["source_id"]
        ):
            raise SyntheticDatasetVerificationError(
                f"Composite FK mismatch in orders.csv for order {r['id']}"
            )

        ck = (r["tenant_id"], r["source_id"], r["integration_id"], r["external_order_id"])
        if ck in canonical_order_keys:
            raise SyntheticDatasetVerificationError(f"uq_orders_canonical_key violation: {ck}")
        canonical_order_keys.add(ck)

        # Freshness token exclusivity (`ck_orders_freshness_exclusive`)
        p_code = partner["code"]
        if p_code == "mock_partner_a":
            if not _WHOLE_INT_RE.match(r["source_version"]) or int(r["source_version"]) < 1:
                raise SyntheticDatasetVerificationError(
                    f"Partner A order missing valid source_version >= 1: {r['id']}"
                )
            if r["source_updated_at"] != "":
                raise SyntheticDatasetVerificationError(
                    f"ck_orders_freshness_exclusive violated on Partner A order: {r['id']}"
                )
        else:
            if r["source_version"] != "" or r["source_updated_at"] == "":
                raise SyntheticDatasetVerificationError(
                    f"ck_orders_freshness_exclusive violated on Partner B order: {r['id']}"
                )
            _parse_utc_ms_iso(r["source_updated_at"], context="orders.source_updated_at")

        for ts_col in ("placed_at", "received_at", "updated_at", "status_event_time", "status_received_at"):
            _parse_utc_ms_iso(r[ts_col], context=f"orders.{ts_col}")

        if r["currency"] != "YER":
            raise SyntheticDatasetVerificationError(f"Expected YER currency, got {r['currency']!r}")
        if r["status_origin"] != "SOURCE" or r["status_conflict"] != "false":
            raise SyntheticDatasetVerificationError(f"Unexpected status_origin/conflict on {r['id']}")
        if r["status"] not in {"DELIVERED", "CANCELLED"}:
            raise SyntheticDatasetVerificationError(f"Unexpected terminal status {r['status']!r}")
        if r["status"] == "CANCELLED":
            _parse_utc_ms_iso(r["cancelled_at"], context="orders.cancelled_at")
            if not r["cancel_reason_raw"].strip():
                raise SyntheticDatasetVerificationError(f"Cancelled order missing reason: {r['id']}")
        else:
            if r["cancelled_at"] != "" or r["cancel_reason_raw"] != "":
                raise SyntheticDatasetVerificationError(
                    f"Non-cancelled order has cancellation fields set: {r['id']}"
                )

        # Check 1 (Orders): STRICT whole-integer YER with ZERO decimals in CSV columns
        for money_col in (
            "total_amount",
            "subtotal_amount",
            "discount_total",
            "delivery_fee",
            "tax_total",
        ):
            cell = r[money_col]
            if not _WHOLE_INT_RE.match(cell):
                raise SyntheticDatasetVerificationError(
                    f"Monetary CSV column orders.{money_col} is not a clean whole integer: {cell!r}"
                )

        if r["content_hash_version"] != "1" or not _HEX64_RE.match(r["content_hash"]):
            raise SyntheticDatasetVerificationError(f"Invalid content_hash metadata on {r['id']}")

        # Validate source_extras size & adapter allowlists
        if r["source_extras"] != "":
            raw_extras_bytes = r["source_extras"].encode("utf-8")
            if len(raw_extras_bytes) > 16384:
                raise SyntheticDatasetVerificationError(
                    f"ck_orders_extras_obj_size exceeded on {r['id']}"
                )
            extras_obj = json.loads(r["source_extras"])
            if not isinstance(extras_obj, dict):
                raise SyntheticDatasetVerificationError("orders.source_extras must be a JSON object.")
            allowed_keys = (
                _PARTNER_A_ALLOWED_EXTRAS_KEYS
                if p_code == "mock_partner_a"
                else _PARTNER_B_ALLOWED_EXTRAS_KEYS
            )
            unknown_keys = set(extras_obj.keys()) - allowed_keys
            if unknown_keys:
                raise SyntheticDatasetVerificationError(
                    f"Non-allowlisted source_extras keys {unknown_keys} on {r['id']}"
                )

        orders_by_id[r["id"]] = r

    items_by_order_id: dict[str, list[dict[str, str]]] = {oid: [] for oid in orders_by_id}
    item_ids: set[str] = set()
    order_line_keys: set[tuple[str, int]] = set()
    checked_option_entries = 0

    for ir in tables["order_items.csv"]:
        _parse_uuid_strict(ir["id"], context="order_items.id")
        _parse_uuid_strict(ir["tenant_id"], context="order_items.tenant_id")
        _parse_uuid_strict(ir["order_id"], context="order_items.order_id")
        if ir["id"] in item_ids:
            raise SyntheticDatasetVerificationError(f"Duplicate order_item.id: {ir['id']}")
        item_ids.add(ir["id"])

        parent_order = orders_by_id.get(ir["order_id"])
        if parent_order is None or parent_order["tenant_id"] != ir["tenant_id"]:
            raise SyntheticDatasetVerificationError(
                f"Composite FK mismatch on order_items -> orders: {ir['id']}"
            )

        if not _WHOLE_INT_RE.match(ir["line_no"]) or int(ir["line_no"]) < 1:
            raise SyntheticDatasetVerificationError(f"Invalid line_no on {ir['id']}")
        line_no = int(ir["line_no"])
        ol_key = (ir["order_id"], line_no)
        if ol_key in order_line_keys:
            raise SyntheticDatasetVerificationError(f"Duplicate (order_id, line_no): {ol_key}")
        order_line_keys.add(ol_key)

        # Check 1 (Order Items): STRICT whole-integer YER in CSV monetary columns
        for money_col in ("unit_price", "line_total"):
            if not _WHOLE_INT_RE.match(ir[money_col]):
                raise SyntheticDatasetVerificationError(
                    f"Monetary CSV column order_items.{money_col} is not a whole integer: {ir[money_col]!r}"
                )
        if not _WHOLE_INT_RE.match(ir["quantity"]) or int(ir["quantity"]) < 1:
            raise SyntheticDatasetVerificationError(f"Invalid quantity on {ir['id']}")

        unit_price_int = int(ir["unit_price"])
        qty_int = int(ir["quantity"])
        line_total_int = int(ir["line_total"])

        options_delta_sum = 0
        if ir["options"] != "":
            parsed_opts = json.loads(ir["options"])
            if not isinstance(parsed_opts, list):
                raise SyntheticDatasetVerificationError(f"options must be JSON array on {ir['id']}")
            for opt in parsed_opts:
                if set(opt.keys()) != {"name", "price_delta", "quantity"}:
                    raise SyntheticDatasetVerificationError(f"Invalid option schema on {ir['id']}: {opt}")
                p_delta_str = opt["price_delta"]
                if not isinstance(p_delta_str, str) or not _WHOLE_3DP_RE.match(p_delta_str):
                    raise SyntheticDatasetVerificationError(
                        f"Option price_delta must be whole-YER 3dp string ('600.000'), got {p_delta_str!r}"
                    )
                opt_qty = opt["quantity"]
                if isinstance(opt_qty, bool) or not isinstance(opt_qty, int) or opt_qty < 1:
                    raise SyntheticDatasetVerificationError(f"Invalid option quantity on {ir['id']}")
                options_delta_sum += int(Decimal(p_delta_str)) * opt_qty
                checked_option_entries += 1

        # Check 2A: Exact line_total arithmetic equality
        expected_line_total = unit_price_int * qty_int + options_delta_sum
        if line_total_int != expected_line_total:
            raise SyntheticDatasetVerificationError(
                f"Line arithmetic mismatch on {ir['id']}: "
                f"line_total={line_total_int} != expected={expected_line_total}"
            )

        # Composite FK & P3-BP-3 Catalog Resolution Parity (`EXTERNAL_ID` -> `NORMALIZED_NAME` -> `NULL`)
        ext_store_id = bpm_by_tenant_int_branch[
            (parent_order["tenant_id"], parent_order["integration_id"], parent_order["branch_id"])
        ]
        resolved_menu_id: str = ""
        if ir["external_item_id"] != "":
            norm_ext_id = oracles.normalize_optional_external_item_id(ir["external_item_id"])
            if norm_ext_id is not None:
                resolved_menu_id = pmim_ext_index.get(
                    (parent_order["tenant_id"], parent_order["integration_id"], ext_store_id, norm_ext_id),
                    "",
                )
        else:
            norm_item_name = oracles.normalize_catalog_item_name(ir["item_name"])
            resolved_menu_id = pmim_name_index.get(
                (parent_order["tenant_id"], parent_order["integration_id"], ext_store_id, norm_item_name),
                "",
            )

        if ir["menu_item_id"] != "":
            _parse_uuid_strict(ir["menu_item_id"], context="order_items.menu_item_id")
            m_row = menu_items_by_id.get(ir["menu_item_id"])
            if m_row is None or m_row["tenant_id"] != ir["tenant_id"]:
                raise SyntheticDatasetVerificationError(
                    f"Cross-tenant or orphan menu_item_id on order_item {ir['id']}"
                )
        if ir["menu_item_id"] != resolved_menu_id:
            raise SyntheticDatasetVerificationError(
                f"P3-BP-3 catalog resolution mismatch on order_item {ir['id']}: "
                f"csv={ir['menu_item_id']!r} != expected={resolved_menu_id!r}"
            )

        items_by_order_id[ir["order_id"]].append(ir)

    # Check 2B & Check 3A: Order totals arithmetic & 100% `content_hash v1` parity against service
    verified_content_hashes = 0
    for oid, order_row in orders_by_id.items():
        o_items = items_by_order_id[oid]
        if not o_items:
            raise SyntheticDatasetVerificationError(f"Order {oid} has 0 order_items.")
        sorted_line_nos = sorted(int(x["line_no"]) for x in o_items)
        if sorted_line_nos != list(range(1, len(o_items) + 1)):
            raise SyntheticDatasetVerificationError(
                f"Non-contiguous line_no sequence on order {oid}: {sorted_line_nos}"
            )

        calc_subtotal = sum(int(x["line_total"]) for x in o_items)
        subtotal_int = int(order_row["subtotal_amount"])
        discount_int = int(order_row["discount_total"])
        fee_int = int(order_row["delivery_fee"])
        tax_int = int(order_row["tax_total"])
        total_int = int(order_row["total_amount"])

        if subtotal_int != calc_subtotal:
            raise SyntheticDatasetVerificationError(
                f"Order subtotal mismatch on {oid}: {subtotal_int} != {calc_subtotal}"
            )
        if discount_int > subtotal_int:
            raise SyntheticDatasetVerificationError(
                f"Discount exceeds subtotal on {oid}: {discount_int} > {subtotal_int}"
            )
        expected_total = subtotal_int - discount_int + fee_int + tax_int
        if total_int != expected_total:
            raise SyntheticDatasetVerificationError(
                f"Order total arithmetic mismatch on {oid}: {total_int} != {expected_total}"
            )

        expected_hash = oracles.compute_content_hash_from_csv_order(order_row, o_items)
        if order_row["content_hash"] != expected_hash:
            raise SyntheticDatasetVerificationError(
                f"content_hash v1 drift on order {oid}: "
                f"csv={order_row['content_hash']} != service={expected_hash}"
            )
        verified_content_hashes += 1

    # =========================================================================
    # Check 3B & Check 4C: `order_status_history.csv` Constraints & Fingerprint Parity
    # =========================================================================
    osh_by_order: dict[str, list[dict[str, str]]] = {oid: [] for oid in orders_by_id}
    osh_ids: set[str] = set()
    osh_dedup_keys: set[tuple[str, str, str, str]] = set()
    verified_fallback_fingerprints = 0

    for sr in tables["order_status_history.csv"]:
        _parse_uuid_strict(sr["id"], context="osh.id")
        _parse_uuid_strict(sr["tenant_id"], context="osh.tenant_id")
        _parse_uuid_strict(sr["order_id"], context="osh.order_id")
        if sr["id"] in osh_ids:
            raise SyntheticDatasetVerificationError(f"Duplicate osh.id: {sr['id']}")
        osh_ids.add(sr["id"])

        parent_order = orders_by_id.get(sr["order_id"])
        if parent_order is None or parent_order["tenant_id"] != sr["tenant_id"]:
            raise SyntheticDatasetVerificationError(f"Composite FK mismatch in osh: {sr['id']}")

        partner_code = partners_by_id[parent_order["source_id"]]["code"]
        expected_raw_map = (
            PARTNER_A_RAW_STATUS_BY_CANONICAL
            if partner_code == "mock_partner_a"
            else PARTNER_B_RAW_STATUS_BY_CANONICAL
        )

        # `ck_osh_source_raw_mapping`
        if (
            sr["origin"] != "SOURCE"
            or sr["actor_user_id"] != ""
            or sr["mapping_version"] != "1"
            or sr["source_status_raw"] != expected_raw_map.get(sr["status"])
        ):
            raise SyntheticDatasetVerificationError(
                f"ck_osh_source_raw_mapping violation on osh {sr['id']}"
            )

        ev_dt = _parse_utc_ms_iso(sr["event_time"], context="osh.event_time")
        rec_dt = _parse_utc_ms_iso(sr["received_at"], context="osh.received_at")
        skew_ms = int(sr["clock_skew_ms"])
        expected_skew_ms = int(round((rec_dt - ev_dt).total_seconds() * 1000))
        if skew_ms != expected_skew_ms or skew_ms <= 0 or skew_ms >= 300_000:
            raise SyntheticDatasetVerificationError(
                f"Invalid clock_skew_ms on osh {sr['id']}: {skew_ms} (expected {expected_skew_ms}, < 300000)"
            )

        # `ck_osh_ext_event_id_coupling` & `FALLBACK_FINGERPRINT` service parity
        dk_type = sr["dedup_key_type"]
        if dk_type == "EXTERNAL_EVENT_ID":
            if sr["external_event_id"] == "" or sr["dedup_key"] != sr["external_event_id"]:
                raise SyntheticDatasetVerificationError(
                    f"ck_osh_ext_event_id_coupling violated for EXTERNAL_EVENT_ID on {sr['id']}"
                )
        elif dk_type == "FALLBACK_FINGERPRINT":
            if partner_code != "mock_partner_b" or sr["external_event_id"] != "":
                raise SyntheticDatasetVerificationError(
                    f"ck_osh_ext_event_id_coupling violated for FALLBACK_FINGERPRINT on {sr['id']}"
                )
            expected_fp = oracles.compute_fallback_fingerprint_from_csv(
                uuid.UUID(parent_order["tenant_id"]),
                uuid.UUID(parent_order["source_id"]),
                uuid.UUID(parent_order["integration_id"]),
                parent_order["external_order_id"],
                sr["status"],
                ev_dt,
            )
            if sr["dedup_key"] != expected_fp:
                raise SyntheticDatasetVerificationError(
                    f"FALLBACK_FINGERPRINT drift on osh {sr['id']}: "
                    f"csv={sr['dedup_key']} != service={expected_fp}"
                )
            verified_fallback_fingerprints += 1
        else:
            raise SyntheticDatasetVerificationError(f"Invalid dedup_key_type: {dk_type!r}")

        dedup_tuple = (sr["tenant_id"], sr["order_id"], dk_type, sr["dedup_key"])
        if dedup_tuple in osh_dedup_keys:
            raise SyntheticDatasetVerificationError(
                f"uq_osh_tenant_order_dedup violation: {dedup_tuple}"
            )
        osh_dedup_keys.add(dedup_tuple)

        # `ck_osh_applied_outcome_consistency`
        if sr["applied"] == "true":
            if sr["transition_kind"] not in {"NORMAL", "SKIPPED_STATES"} or sr["ignored_reason"] != "":
                raise SyntheticDatasetVerificationError(
                    f"Invalid applied=true outcome columns on osh {sr['id']}"
                )
        elif sr["applied"] == "false":
            if sr["transition_kind"] != "" or sr["ignored_reason"] not in {
                "SAME_STATUS",
                "ALREADY_FINAL",
                "OLDER_EVENT",
                "BACKWARD_TRANSITION",
            }:
                raise SyntheticDatasetVerificationError(
                    f"Invalid applied=false outcome columns on osh {sr['id']}"
                )
        else:
            raise SyntheticDatasetVerificationError(f"Invalid boolean applied: {sr['applied']!r}")

        osh_by_order[sr["order_id"]].append(sr)

    # Per-order state transition chain & `SKIPPED_STATES` <-> `has_quality_warning`
    for oid, order_row in orders_by_id.items():
        history = osh_by_order[oid]
        applied_rows = [r for r in history if r["applied"] == "true"]
        if len(applied_rows) < 2:
            raise SyntheticDatasetVerificationError(
                f"Order {oid} must have >= 2 applied status transitions."
            )
        if applied_rows[0]["status"] != "NEW" or applied_rows[0]["previous_status"] != "":
            raise SyntheticDatasetVerificationError(
                f"Initial applied status row for {oid} must be NEW with NULL previous_status."
            )
        prev_st = applied_rows[0]["status"]
        prev_ev_dt = _parse_utc_ms_iso(applied_rows[0]["event_time"], context="osh.event_time")
        saw_skipped = applied_rows[0]["transition_kind"] == "SKIPPED_STATES"

        for step_row in applied_rows[1:]:
            cur_ev_dt = _parse_utc_ms_iso(step_row["event_time"], context="osh.event_time")
            if step_row["previous_status"] != prev_st or cur_ev_dt <= prev_ev_dt:
                raise SyntheticDatasetVerificationError(
                    f"Broken status chain or non-monotonic event_time on order {oid}"
                )
            if step_row["transition_kind"] == "SKIPPED_STATES":
                saw_skipped = True
            prev_st = step_row["status"]
            prev_ev_dt = cur_ev_dt

        last_applied = applied_rows[-1]
        if (
            last_applied["status"] != order_row["status"]
            or last_applied["source_status_raw"] != order_row["source_status_raw"]
            or last_applied["event_time"] != order_row["status_event_time"]
            or last_applied["received_at"] != order_row["status_received_at"]
            or applied_rows[0]["received_at"] != order_row["received_at"]
        ):
            raise SyntheticDatasetVerificationError(
                f"Order snapshot vs final applied status history mismatch on {oid}"
            )

        expected_qw = "true" if saw_skipped else "false"
        if order_row["has_quality_warning"] != expected_qw:
            raise SyntheticDatasetVerificationError(
                f"SKIPPED_STATES <-> has_quality_warning mismatch on {oid}: "
                f"has_quality_warning={order_row['has_quality_warning']} vs saw_skipped={saw_skipped}"
            )

    # =========================================================================
    # Check 5: `T53` Hygiene Check across ALL Generated CSVs & Manifest JSON
    # =========================================================================
    combined_forbidden = tuple(
        sorted({m.lower() for m in (*FORBIDDEN_T53_MARKERS, *oracles.t53_forbidden_brands)})
    )
    files_to_scan = [*(out_dir / fn for fn in CSV_FILE_SPECS), summary.manifest_path]
    for fpath in files_to_scan:
        content_text = fpath.read_text(encoding="utf-8")
        lowered = content_text.lower()
        for marker in combined_forbidden:
            if marker in lowered:
                raise SyntheticDatasetVerificationError(
                    f"T53 hygiene violation: forbidden marker '{marker}' found in {fpath.name}"
                )
        for match in _EMAIL_LIKE_RE.finditer(content_text):
            domain = match.group(1).lower()
            if domain != oracles.t53_synthetic_email_domain.lower():
                raise SyntheticDatasetVerificationError(
                    f"T53 email domain violation in {fpath.name}: found @{domain}"
                )

    # =========================================================================
    # Check 6: Determinism Check (Re-run with identical seed -> identical SHA-256)
    # =========================================================================
    with tempfile.TemporaryDirectory(prefix="ordura_synth_det_check_") as tmp_dir:
        rerun_dataset = generate_synthetic_dataset(config)
        rerun_summary = export_synthetic_dataset_to_csv(rerun_dataset, Path(tmp_dir))
        orig_shas = {a.filename: a.sha256 for a in summary.csv_artifacts}
        rerun_shas = {a.filename: a.sha256 for a in rerun_summary.csv_artifacts}
        if orig_shas != rerun_shas:
            raise SyntheticDatasetVerificationError(
                f"Determinism check FAILED: SHA-256 mismatch across identical seed={config.seed}."
            )
        orig_manifest_sha = hashlib.sha256(summary.manifest_path.read_bytes()).hexdigest()
        rerun_manifest_sha = hashlib.sha256(rerun_summary.manifest_path.read_bytes()).hexdigest()
        if orig_manifest_sha != rerun_manifest_sha:
            raise SyntheticDatasetVerificationError(
                "Determinism check FAILED: ground_truth_manifest.json SHA-256 drifted."
            )

    return {
        "oracle_mode": oracles.mode,
        "checked_ml_python_files": checked_ml_files,
        "verified_orders_count": verified_content_hashes,
        "verified_order_items_count": len(tables["order_items.csv"]),
        "verified_option_entries_count": checked_option_entries,
        "verified_status_history_count": len(tables["order_status_history.csv"]),
        "verified_fallback_fingerprints_count": verified_fallback_fingerprints,
        "t53_forbidden_markers_checked": len(combined_forbidden),
        "determinism_verified": True,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generate deterministic 180-day ORDURA synthetic CSV dataset "
            "with strict REV_006 parity and Yemeni whole-integer YER pricing."
        )
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Deterministic PRNG seed (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help=f"Number of calendar days in Asia/Aden local window (default: {DEFAULT_DAYS}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory for generated CSVs & manifest (default: {DEFAULT_OUTPUT_DIR.as_posix()}).",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run comprehensive REV_006, hash, arithmetic, T53 hygiene, and determinism verification.",
    )
    parser.add_argument(
        "--target",
        choices=("csv", "postgres", "both"),
        default="csv",
        help="Output target: 'csv' (default, zero-dependency stdlib), 'postgres' (load into ordura_dev via T45), or 'both'.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="When --target includes 'postgres', validate DB guard & plan without connecting to PostgreSQL.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    config = SyntheticGeneratorConfig(seed=args.seed, days=args.days)

    dataset = generate_synthetic_dataset(config)

    if args.target == "postgres":
        with tempfile.TemporaryDirectory(prefix="ordura_synth_pg_stage_") as stage_dir:
            summary = export_synthetic_dataset_to_csv(dataset, Path(stage_dir))
            if args.verify:
                run_comprehensive_verification(summary, config=config)
            from scripts.load_synthetic_to_postgres import load_csv_dataset_to_postgres

            pg_report = load_csv_dataset_to_postgres(summary.output_dir, dry_run=args.dry_run)
            print(json.dumps(pg_report, indent=2, ensure_ascii=False))
        return 0

    summary = export_synthetic_dataset_to_csv(dataset, args.output)

    total_bytes = sum(a.size_bytes for a in summary.csv_artifacts) + summary.manifest_path.stat().st_size
    print(
        f"[OK] Generated ORDURA synthetic dataset (seed={config.seed}, days={config.days}, "
        f"window={config.start_local_date}..{config.end_local_date} Asia/Aden)"
    )
    print(f"     Output directory : {summary.output_dir}")
    for art in summary.csv_artifacts:
        print(
            f"     - {art.filename:<34} rows={art.row_count:<7} "
            f"bytes={art.size_bytes:<10} sha256={art.sha256[:16]}..."
        )
    print(f"     - {'ground_truth_manifest.json':<34} bytes={summary.manifest_path.stat().st_size}")
    print(f"     Total artifact bytes : {total_bytes:,} bytes")

    if args.verify:
        report = run_comprehensive_verification(summary, config=config)
        print("[VERIFY PASS] All 6 REV_006 verification suites passed 100%:")
        print(f"     1. Whole-integer YER monetary format : PASS (0 fractional values; {report['verified_option_entries_count']} option price_deltas checked)")
        print(f"     2. Exact order & line arithmetic     : PASS ({report['verified_orders_count']} orders, {report['verified_order_items_count']} items)")
        print(
            f"     3. Service hash & normalization      : PASS (oracle={report['oracle_mode']}, "
            f"{report['verified_orders_count']} content_hash v1, "
            f"{report['verified_fallback_fingerprints_count']} FALLBACK_FINGERPRINTs)"
        )
        print(
            f"     4. REV_006 constraints & composite FK: PASS ({report['verified_status_history_count']} status history rows, "
            f"{report['checked_ml_python_files']} WS-4 AST-pure modules)"
        )
        print(f"     5. T53 synthetic hygiene & PII guard : PASS ({report['t53_forbidden_markers_checked']} forbidden markers scanned)")
        print("     6. Byte-for-byte seed determinism    : PASS (identical SHA-256 across independent re-run)")

    if args.target == "both":
        from scripts.load_synthetic_to_postgres import load_csv_dataset_to_postgres

        pg_report = load_csv_dataset_to_postgres(summary.output_dir, dry_run=args.dry_run)
        print("[POSTGRES LOAD]", json.dumps(pg_report, indent=2, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
