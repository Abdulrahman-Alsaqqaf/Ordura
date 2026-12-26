"""
`REV_006` CSV Exporter & Ground-Truth Manifest Writer (`WS-4A`, Python Standard Library Only).

Exports:
- 10 UTF-8 LF-terminated CSV files matching physical `REV_006` table schemas column-for-column,
  with all monetary CSV columns formatted strictly as whole-integer Yemeni Rials (`YER`) without
  decimal points (`5500`, `0`, `800`).
- `synthetic_anomaly_labels.csv` (sidecar evaluation labels for injected operational anomalies).
- `ground_truth_manifest.json` (seed, date range, archetypes, co-occurrence rules, anomaly labels,
  exact row counts, file sizes, and deterministic SHA-256 checksums for every generated CSV).

Zero external dependencies and zero bare `assert` statements.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
from typing import Any, Sequence

from backend.app.ml.synthetic.domain_generator import SyntheticDataset
from backend.app.ml.synthetic.generator_config import (
    format_utc_ms_iso,
    validate_whole_yer_amount,
)

# Exact physical `REV_006` column names & ordering per SQLAlchemy models / Migrations 001–006
CSV_FILE_SPECS: dict[str, tuple[str, ...]] = {
    "tenants.csv": (
        "id",
        "name",
        "slug",
        "commercial_registration",
        "is_active",
        "created_at",
        "updated_at",
    ),
    "branches.csv": (
        "id",
        "tenant_id",
        "name",
        "code",
        "city",
        "district",
        "latitude",
        "longitude",
        "phone",
        "is_active",
        "created_at",
        "updated_at",
    ),
    "delivery_partners.csv": (
        "id",
        "name",
        "code",
        "adapter_name",
        "is_active",
        "created_at",
        "updated_at",
    ),
    "integrations.csv": (
        "id",
        "tenant_id",
        "source_id",
        "is_active",
        "clock_skew_suspected",
        "created_at",
        "updated_at",
    ),
    "branch_partner_mappings.csv": (
        "id",
        "tenant_id",
        "branch_id",
        "integration_id",
        "external_store_id",
        "is_active",
        "created_at",
        "updated_at",
    ),
    "menu_items.csv": (
        "id",
        "tenant_id",
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
        "is_active",
        "created_at",
        "updated_at",
    ),
    "partner_menu_item_mappings.csv": (
        "id",
        "tenant_id",
        "integration_id",
        "external_store_id",
        "external_item_id",
        "normalized_name_key",
        "menu_item_id",
        "match_method",
        "is_active",
        "created_at",
        "updated_at",
    ),
    "orders.csv": (
        "id",
        "tenant_id",
        "branch_id",
        "source_id",
        "integration_id",
        "external_order_id",
        "placed_at",
        "source_version",
        "source_updated_at",
        "received_at",
        "updated_at",
        "status",
        "source_status_raw",
        "status_event_time",
        "status_received_at",
        "status_origin",
        "status_conflict",
        "currency",
        "total_amount",
        "subtotal_amount",
        "discount_total",
        "delivery_fee",
        "tax_total",
        "cancelled_at",
        "cancel_reason_raw",
        "content_hash",
        "content_hash_version",
        "has_quality_warning",
        "source_extras",
    ),
    "order_items.csv": (
        "id",
        "tenant_id",
        "order_id",
        "line_no",
        "external_item_id",
        "item_name",
        "item_description",
        "unit_price",
        "quantity",
        "line_total",
        "options",
        "menu_item_id",
    ),
    "order_status_history.csv": (
        "id",
        "tenant_id",
        "order_id",
        "origin",
        "actor_user_id",
        "status",
        "previous_status",
        "source_status_raw",
        "mapping_version",
        "external_event_id",
        "dedup_key",
        "dedup_key_type",
        "event_time",
        "received_at",
        "clock_skew_ms",
        "applied",
        "transition_kind",
        "ignored_reason",
        "raw_event_id",
        "job_id",
    ),
    "synthetic_anomaly_labels.csv": (
        "anomaly_id",
        "anomaly_type",
        "severity",
        "tenant_id",
        "branch_id",
        "branch_code",
        "source_code",
        "target_sku",
        "start_local_date",
        "end_local_date",
        "expected_metric_impact",
        "description_ar",
    ),
}


@dataclass(frozen=True)
class ExportedCsvArtifact:
    filename: str
    path: Path
    row_count: int
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class ExportedDatasetSummary:
    output_dir: Path
    manifest_path: Path
    csv_artifacts: tuple[ExportedCsvArtifact, ...]
    manifest_data: dict[str, Any]


def _fmt_bool(value: bool) -> str:
    if not isinstance(value, bool):
        raise ValueError(f"Expected boolean, got {type(value).__name__}.")
    return "true" if value else "false"


def _fmt_opt_ts(value: datetime | None) -> str:
    if value is None:
        return ""
    return format_utc_ms_iso(value)


def _fmt_opt_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _fmt_yer_int_csv(value: int | None, *, field_name: str) -> str:
    """Formats a monetary CSV column strictly as whole-integer digits (`5500`, `0` — NO decimals)."""
    if value is None:
        return ""
    validated = validate_whole_yer_amount(value, field_name=field_name)
    return str(validated)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _write_lf_csv(
    path: Path,
    *,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> ExportedCsvArtifact:
    """Writes a deterministic UTF-8 CSV with `\n` (`LF`) line endings across Windows & Linux."""
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
        writer.writerow(headers)
        writer.writerows(rows)
    size_bytes = path.stat().st_size
    return ExportedCsvArtifact(
        filename=path.name,
        path=path,
        row_count=len(rows),
        size_bytes=size_bytes,
        sha256=_sha256_file(path),
    )


def export_synthetic_dataset_to_csv(
    dataset: SyntheticDataset,
    output_dir: Path | str,
) -> ExportedDatasetSummary:
    """
    Exports all 10 `REV_006` CSV tables plus `synthetic_anomaly_labels.csv` and
    `ground_truth_manifest.json` into `output_dir`.
    """
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    artifacts: list[ExportedCsvArtifact] = []

    # 1. tenants.csv
    artifacts.append(
        _write_lf_csv(
            target_dir / "tenants.csv",
            headers=CSV_FILE_SPECS["tenants.csv"],
            rows=[
                (
                    str(r.id),
                    r.name,
                    r.slug,
                    _fmt_opt_str(r.commercial_registration),
                    _fmt_bool(r.is_active),
                    format_utc_ms_iso(r.created_at),
                    format_utc_ms_iso(r.updated_at),
                )
                for r in dataset.tenants
            ],
        )
    )

    # 2. branches.csv
    artifacts.append(
        _write_lf_csv(
            target_dir / "branches.csv",
            headers=CSV_FILE_SPECS["branches.csv"],
            rows=[
                (
                    str(r.id),
                    str(r.tenant_id),
                    r.name,
                    r.code,
                    r.city,
                    _fmt_opt_str(r.district),
                    _fmt_opt_str(r.latitude),
                    _fmt_opt_str(r.longitude),
                    _fmt_opt_str(r.phone),
                    _fmt_bool(r.is_active),
                    format_utc_ms_iso(r.created_at),
                    format_utc_ms_iso(r.updated_at),
                )
                for r in dataset.branches
            ],
        )
    )

    # 3. delivery_partners.csv
    artifacts.append(
        _write_lf_csv(
            target_dir / "delivery_partners.csv",
            headers=CSV_FILE_SPECS["delivery_partners.csv"],
            rows=[
                (
                    str(r.id),
                    r.name,
                    r.code,
                    r.adapter_name,
                    _fmt_bool(r.is_active),
                    format_utc_ms_iso(r.created_at),
                    format_utc_ms_iso(r.updated_at),
                )
                for r in dataset.delivery_partners
            ],
        )
    )

    # 4. integrations.csv
    artifacts.append(
        _write_lf_csv(
            target_dir / "integrations.csv",
            headers=CSV_FILE_SPECS["integrations.csv"],
            rows=[
                (
                    str(r.id),
                    str(r.tenant_id),
                    str(r.source_id),
                    _fmt_bool(r.is_active),
                    _fmt_bool(r.clock_skew_suspected),
                    format_utc_ms_iso(r.created_at),
                    format_utc_ms_iso(r.updated_at),
                )
                for r in dataset.integrations
            ],
        )
    )

    # 5. branch_partner_mappings.csv
    artifacts.append(
        _write_lf_csv(
            target_dir / "branch_partner_mappings.csv",
            headers=CSV_FILE_SPECS["branch_partner_mappings.csv"],
            rows=[
                (
                    str(r.id),
                    str(r.tenant_id),
                    str(r.branch_id),
                    str(r.integration_id),
                    r.external_store_id,
                    _fmt_bool(r.is_active),
                    format_utc_ms_iso(r.created_at),
                    format_utc_ms_iso(r.updated_at),
                )
                for r in dataset.branch_partner_mappings
            ],
        )
    )

    # 6. menu_items.csv
    artifacts.append(
        _write_lf_csv(
            target_dir / "menu_items.csv",
            headers=CSV_FILE_SPECS["menu_items.csv"],
            rows=[
                (
                    str(r.id),
                    str(r.tenant_id),
                    r.internal_sku,
                    r.canonical_name_ar,
                    _fmt_opt_str(r.canonical_name_en),
                    _fmt_opt_str(r.category),
                    _fmt_bool(r.is_active),
                    format_utc_ms_iso(r.created_at),
                    format_utc_ms_iso(r.updated_at),
                )
                for r in dataset.menu_items
            ],
        )
    )

    # 7. partner_menu_item_mappings.csv
    artifacts.append(
        _write_lf_csv(
            target_dir / "partner_menu_item_mappings.csv",
            headers=CSV_FILE_SPECS["partner_menu_item_mappings.csv"],
            rows=[
                (
                    str(r.id),
                    str(r.tenant_id),
                    str(r.integration_id),
                    r.external_store_id,
                    _fmt_opt_str(r.external_item_id),
                    _fmt_opt_str(r.normalized_name_key),
                    str(r.menu_item_id),
                    r.match_method,
                    _fmt_bool(r.is_active),
                    format_utc_ms_iso(r.created_at),
                    format_utc_ms_iso(r.updated_at),
                )
                for r in dataset.partner_menu_item_mappings
            ],
        )
    )

    # 8. orders.csv (29 columns — monetary columns formatted strictly as whole-integer YER)
    artifacts.append(
        _write_lf_csv(
            target_dir / "orders.csv",
            headers=CSV_FILE_SPECS["orders.csv"],
            rows=[
                (
                    str(r.id),
                    str(r.tenant_id),
                    str(r.branch_id),
                    str(r.source_id),
                    str(r.integration_id),
                    r.external_order_id,
                    format_utc_ms_iso(r.placed_at),
                    _fmt_opt_str(r.source_version),
                    _fmt_opt_ts(r.source_updated_at),
                    format_utc_ms_iso(r.received_at),
                    format_utc_ms_iso(r.updated_at),
                    r.status,
                    _fmt_opt_str(r.source_status_raw),
                    format_utc_ms_iso(r.status_event_time),
                    format_utc_ms_iso(r.status_received_at),
                    r.status_origin,
                    _fmt_bool(r.status_conflict),
                    r.currency,
                    _fmt_yer_int_csv(r.total_amount, field_name="orders.total_amount"),
                    _fmt_yer_int_csv(r.subtotal_amount, field_name="orders.subtotal_amount"),
                    _fmt_yer_int_csv(r.discount_total, field_name="orders.discount_total"),
                    _fmt_yer_int_csv(r.delivery_fee, field_name="orders.delivery_fee"),
                    _fmt_yer_int_csv(r.tax_total, field_name="orders.tax_total"),
                    _fmt_opt_ts(r.cancelled_at),
                    _fmt_opt_str(r.cancel_reason_raw),
                    r.content_hash,
                    str(r.content_hash_version),
                    _fmt_bool(r.has_quality_warning),
                    (
                        ""
                        if r.source_extras is None
                        else json.dumps(
                            r.source_extras,
                            sort_keys=True,
                            separators=(",", ":"),
                            ensure_ascii=False,
                        )
                    ),
                )
                for r in dataset.orders
            ],
        )
    )

    # 9. order_items.csv (12 columns — unit_price & line_total strictly whole-integer YER;
    #    options JSONB matches OrderManagementService gateway format)
    artifacts.append(
        _write_lf_csv(
            target_dir / "order_items.csv",
            headers=CSV_FILE_SPECS["order_items.csv"],
            rows=[
                (
                    str(r.id),
                    str(r.tenant_id),
                    str(r.order_id),
                    str(r.line_no),
                    _fmt_opt_str(r.external_item_id),
                    r.item_name,
                    "" if r.item_description is None else r.item_description,
                    _fmt_yer_int_csv(r.unit_price, field_name="order_items.unit_price"),
                    str(r.quantity),
                    _fmt_yer_int_csv(r.line_total, field_name="order_items.line_total"),
                    (
                        ""
                        if r.options is None
                        else json.dumps(
                            [opt.to_order_core_json_dict() for opt in r.options],
                            separators=(",", ":"),
                            ensure_ascii=False,
                        )
                    ),
                    _fmt_opt_str(r.menu_item_id),
                )
                for r in dataset.order_items
            ],
        )
    )

    # 10. order_status_history.csv (20 columns)
    artifacts.append(
        _write_lf_csv(
            target_dir / "order_status_history.csv",
            headers=CSV_FILE_SPECS["order_status_history.csv"],
            rows=[
                (
                    str(r.id),
                    str(r.tenant_id),
                    str(r.order_id),
                    r.origin,
                    _fmt_opt_str(r.actor_user_id),
                    r.status,
                    _fmt_opt_str(r.previous_status),
                    _fmt_opt_str(r.source_status_raw),
                    _fmt_opt_str(r.mapping_version),
                    _fmt_opt_str(r.external_event_id),
                    r.dedup_key,
                    r.dedup_key_type,
                    format_utc_ms_iso(r.event_time),
                    format_utc_ms_iso(r.received_at),
                    str(r.clock_skew_ms),
                    _fmt_bool(r.applied),
                    _fmt_opt_str(r.transition_kind),
                    _fmt_opt_str(r.ignored_reason),
                    _fmt_opt_str(r.raw_event_id),
                    _fmt_opt_str(r.job_id),
                )
                for r in dataset.order_status_history
            ],
        )
    )

    # 11. synthetic_anomaly_labels.csv (Sidecar evaluation ground truth)
    artifacts.append(
        _write_lf_csv(
            target_dir / "synthetic_anomaly_labels.csv",
            headers=CSV_FILE_SPECS["synthetic_anomaly_labels.csv"],
            rows=[
                (
                    r.anomaly_id,
                    r.anomaly_type,
                    r.severity,
                    str(r.tenant_id),
                    str(r.branch_id),
                    r.branch_code,
                    r.source_code,
                    r.target_sku,
                    r.start_local_date,
                    r.end_local_date,
                    r.expected_metric_impact,
                    r.description_ar,
                )
                for r in dataset.anomaly_labels
            ],
        )
    )

    min_placed = min((o.placed_at for o in dataset.orders), default=None)
    max_placed = max((o.placed_at for o in dataset.orders), default=None)

    manifest_data: dict[str, Any] = {
        "schema_baseline": "REV_006 (b2c3d4e5f606)",
        "platform_classification": "Multi-Tenant Cloud-Based Platform",
        "generator_config": {
            "seed": dataset.config.seed,
            "days": dataset.config.days,
            "start_local_date_asia_aden": dataset.config.start_local_date.isoformat(),
            "end_local_date_asia_aden": dataset.config.end_local_date.isoformat(),
            "currency": dataset.config.currency,
            "local_timezone": dataset.config.local_timezone,
            "monetary_csv_format": "whole_integer_yer_no_decimals",
            "options_jsonb_price_delta_format": "fixed_3dp_whole_yer_string (e.g. '600.000' per OrderManagementService)",
        },
        "placed_at_utc_bounds": {
            "min_placed_at_utc": _fmt_opt_ts(min_placed),
            "max_placed_at_utc": _fmt_opt_ts(max_placed),
        },
        "files": {
            art.filename: {
                "row_count": art.row_count,
                "size_bytes": art.size_bytes,
                "sha256": art.sha256,
            }
            for art in artifacts
        },
        "item_archetypes": [
            {
                "menu_item_id": str(a.menu_item_id),
                "tenant_id": str(a.tenant_id),
                "internal_sku": a.internal_sku,
                "canonical_name_ar": a.canonical_name_ar,
                "category": a.category,
                "archetype": a.archetype,
                "reference_unit_price_yer": a.reference_unit_price_yer,
                "expected_signal_summary": a.expected_signal_summary,
            }
            for a in dataset.item_archetypes
        ],
        "co_occurrence_pairs": [
            {
                "pair_id": p.pair_id,
                "tenant_id": str(p.tenant_id),
                "anchor_sku": p.anchor_sku,
                "anchor_name_ar": p.anchor_name_ar,
                "companion_sku": p.companion_sku,
                "companion_name_ar": p.companion_name_ar,
                "conditional_attach_probability": p.conditional_attach_probability,
                "rationale": p.rationale,
            }
            for p in dataset.co_occurrence_pairs
        ],
        "injected_anomalies": [
            {
                "anomaly_id": an.anomaly_id,
                "anomaly_type": an.anomaly_type,
                "severity": an.severity,
                "tenant_id": str(an.tenant_id),
                "branch_id": str(an.branch_id),
                "branch_code": an.branch_code,
                "source_code": an.source_code,
                "target_sku": an.target_sku,
                "start_local_date": an.start_local_date,
                "end_local_date": an.end_local_date,
                "expected_metric_impact": an.expected_metric_impact,
                "description_ar": an.description_ar,
            }
            for an in dataset.anomaly_labels
        ],
    }

    manifest_path = target_dir / "ground_truth_manifest.json"
    with manifest_path.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest_data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    return ExportedDatasetSummary(
        output_dir=target_dir,
        manifest_path=manifest_path,
        csv_artifacts=tuple(artifacts),
        manifest_data=manifest_data,
    )


__all__ = [
    "CSV_FILE_SPECS",
    "ExportedCsvArtifact",
    "ExportedDatasetSummary",
    "export_synthetic_dataset_to_csv",
]
