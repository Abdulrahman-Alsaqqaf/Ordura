"""
ORDURA `T2` Ingestion Pipeline Steps Before `L1` (Phase 2 — Slice 5).

Implements the pre-`L1` ingestion processing stages executed inside `T2` (`ordura_worker_apply`)
strictly aligned with:
- `ORDURA – Ingestion Pipeline v0.3.1.1` (§5.2, §11.1, §11.2, §11.3, `MP-3`, `MP-5`, `D2`, `D11`)
- `ORDURA – Canonical Order Model v1.1` (§§4, 5, 6, 8, 9, 10, 12)
- `ORDURA Phase 2 Execution Plan v1.7.0-draft` (Slice 5)
- Architect-approved `S5-D5` (`NFC` + trim once in `Contract Validator`, preserving `None` vs `""`
  on `item_description`, and preserving `options` as `None` / `()` / original element order).

Architectural & Security Guardrails:
- NEVER computes final `content_hash v1` (owned exclusively by `Order Management` after `Branch
  Resolver` and `L1`, `Pipeline §11.1`).
- NEVER accesses any of the 5 `Order Core` tables directly (`T45`).
- NEVER executes `SET ROLE`, `SET LOCAL ROLE`, `commit()`, or `rollback()`.
- `validate_and_normalize_canonical_event()` and `map_source_status()` are 100% pure functions
  (ZERO SQL, ZERO DB session, ZERO network, ZERO env reads, ZERO wall-clock access — `T37`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional
import unicodedata
import uuid

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.exceptions import (
    ContractValidationError,
    SourceConfigNotReadyError,
)
from backend.app.schemas.common import CanonicalOrderStatus
from backend.app.schemas.ingestion import (
    CanonicalEvent,
    CanonicalItemOption,
    CanonicalOrderItem,
    NormalizedCanonicalEvent,
    ResolvedEvent,
    SourceConfigSnapshot,
    build_ordering_key,
    resolve_source_timestamp_to_utc,
)

# =============================================================================
# 1. Immutable Step Result Value Objects
# =============================================================================


@dataclass(frozen=True)
class BranchResolutionResult:
    """Structured result of `resolve_branch()` (`Branch Resolver`, `D2`, `P3-BP-3`)."""

    resolved: bool
    branch_id: Optional[uuid.UUID] = None
    reason_code: Optional[str] = None
    trusted_external_store_id: Optional[str] = None


@dataclass(frozen=True)
class StatusMappingResult:
    """Structured result of `map_source_status()` (`Status Mapper`, `MP-3`, `D11`)."""

    mapped: bool
    canonical_status: Optional[CanonicalOrderStatus] = None
    mapping_version: Optional[int] = None
    reason_code: Optional[str] = None


# =============================================================================
# 2. Consistent Single-Query `SourceConfigSnapshot` Loader (`MP-3`, `D11`)
# =============================================================================

_LOAD_SOURCE_CONFIG_SNAPSHOT_SQL = text(
    """
    SELECT
        sc.source_id,
        sc.freshness_mode,
        sc.require_freshness_token,
        sc.latest_snapshot_guaranteed,
        sc.declared_timezone,
        sc.max_future_skew_seconds,
        sc.max_past_placed_skew_seconds,
        sc.late_arrival_warn_seconds,
        sc.skew_monitor_window_size,
        sc.skew_alert_upper_ms,
        sc.skew_alert_lower_ms,
        sc.active_mapping_version,
        ssme.source_status_raw,
        ssme.canonical_status
    FROM public.source_configs sc
    LEFT JOIN public.source_status_mapping_versions ssmv
      ON ssmv.source_id = sc.source_id
     AND ssmv.mapping_version = sc.active_mapping_version
    LEFT JOIN public.source_status_mapping_entries ssme
      ON ssme.source_id = ssmv.source_id
     AND ssme.mapping_version = ssmv.mapping_version
    WHERE sc.source_id = :source_id
    ORDER BY ssme.source_status_raw ASC NULLS LAST
    """
)


async def load_source_config_snapshot(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
) -> SourceConfigSnapshot:
    """
    Loads `public.source_configs` together with its active status mapping version and entries
    in ONE consistent SQL query inside `T2` (`MP-3`, `D11`).

    Fails closed with `SourceConfigNotReadyError` if no `source_configs` row exists for
    `source_id`.
    """
    rows = (
        await session.execute(
            _LOAD_SOURCE_CONFIG_SNAPSHOT_SQL,
            {"source_id": source_id},
        )
    ).mappings().all()

    if not rows:
        raise SourceConfigNotReadyError(
            f"Source configuration row is missing for source_id={source_id}.",
            reason_code="SOURCE_CONFIG_NOT_READY",
            details={"source_id": str(source_id)},
        )

    first = rows[0]
    active_version_raw = first["active_mapping_version"]
    active_version: Optional[int] = (
        int(active_version_raw) if active_version_raw is not None else None
    )

    status_mappings: dict[str, CanonicalOrderStatus] = {}
    if active_version is not None:
        for row in rows:
            raw_status = row["source_status_raw"]
            canonical_status = row["canonical_status"]
            if raw_status is not None and canonical_status is not None:
                status_mappings[str(raw_status).strip()] = canonical_status

    return SourceConfigSnapshot(
        source_id=uuid.UUID(str(first["source_id"])),
        freshness_mode=first["freshness_mode"],
        require_freshness_token=bool(first["require_freshness_token"]),
        latest_snapshot_guaranteed=bool(first["latest_snapshot_guaranteed"]),
        declared_timezone=first["declared_timezone"],
        max_future_skew_seconds=int(first["max_future_skew_seconds"]),
        max_past_placed_skew_seconds=int(first["max_past_placed_skew_seconds"]),
        late_arrival_warn_seconds=int(first["late_arrival_warn_seconds"]),
        skew_monitor_window_size=int(first["skew_monitor_window_size"]),
        skew_alert_upper_ms=int(first["skew_alert_upper_ms"]),
        skew_alert_lower_ms=int(first["skew_alert_lower_ms"]),
        active_mapping_version=active_version,
        status_mappings=status_mappings,
    )


# =============================================================================
# 3. Pure `Contract Validator` (`MP-5`, `T37`, `S5-D5` — ZERO final content_hash)
# =============================================================================


def _normalize_nfc_trimmed(value: str) -> str:
    """Normalizes Unicode to canonical NFC form and trims surrounding whitespace once."""
    return unicodedata.normalize("NFC", value).strip()


def _normalize_optional_nfc_nonempty(value: Optional[str], *, field_name: str) -> Optional[str]:
    if value is None:
        return None
    normalized = _normalize_nfc_trimmed(value)
    if not normalized:
        raise ContractValidationError(
            f"Field '{field_name}' cannot be empty after NFC normalization and trimming.",
            reason_code="INVALID_CONTRACT",
            details={"field": field_name},
        )
    return normalized


def _normalize_canonical_item(item: CanonicalOrderItem) -> CanonicalOrderItem:
    """
    Applies single-pass Unicode NFC + whitespace trimming (`S5-D5`) to a `CanonicalOrderItem`:
    - `external_item_id` (if present): NFC + trim (non-empty).
    - `item_name`: NFC + trim (non-empty).
    - `item_description` (`S5-D5` reservation):
      * `None` stays `None`.
      * Non-`None` string undergoes `unicodedata.normalize('NFC', value).strip()`.
      * Empty string `""` (including whitespace-only input trimmed to `""`) is preserved as `""`
        and is NEVER automatically coerced to `None`.
    - `options` (`S5-D5`):
      * `None` stays `None`.
      * Empty tuple `()` stays `()`.
      * Non-empty tuple preserves exact incoming element order (NO sorting) while normalizing
        each option's `name` via NFC + trim.
    """
    norm_ext_id = _normalize_optional_nfc_nonempty(
        item.external_item_id,
        field_name="items[].external_item_id",
    )
    norm_name = _normalize_nfc_trimmed(item.item_name)
    if not norm_name:
        raise ContractValidationError(
            "Order item 'item_name' cannot be empty.",
            reason_code="INVALID_CONTRACT",
            details={"line_no": item.line_no},
        )

    # S5-D5 strict distinction: preserve None vs "" without coercing empty string to None
    if item.item_description is None:
        norm_description: Optional[str] = None
    else:
        norm_description = _normalize_nfc_trimmed(item.item_description)

    if item.options is None:
        norm_options: Optional[tuple[CanonicalItemOption, ...]] = None
    elif len(item.options) == 0:
        norm_options = ()
    else:
        normalized_opt_list: list[CanonicalItemOption] = []
        for opt in item.options:
            opt_name = _normalize_nfc_trimmed(opt.name)
            if not opt_name:
                raise ContractValidationError(
                    "Order item option 'name' cannot be empty.",
                    reason_code="INVALID_CONTRACT",
                    details={"line_no": item.line_no},
                )
            normalized_opt_list.append(
                CanonicalItemOption(
                    name=opt_name,
                    price_delta=opt.price_delta,
                    quantity=opt.quantity,
                )
            )
        norm_options = tuple(normalized_opt_list)

    try:
        return CanonicalOrderItem(
            line_no=item.line_no,
            external_item_id=norm_ext_id,
            item_name=norm_name,
            item_description=norm_description,
            unit_price=item.unit_price,
            quantity=item.quantity,
            line_total=item.line_total,
            options=norm_options,
        )
    except (ValidationError, ValueError) as exc:
        raise ContractValidationError(
            f"Invalid canonical order item at line_no={item.line_no}: {exc}",
            reason_code="INVALID_CONTRACT",
            details={"line_no": item.line_no},
        ) from exc


def validate_and_normalize_canonical_event(
    event: CanonicalEvent,
    config_snapshot: SourceConfigSnapshot,
) -> NormalizedCanonicalEvent:
    """
    Pure `Contract Validator` (`Ingestion Pipeline v0.3.1.1 §5.2`, `MP-5`, `T37`, `S5-D5`).

    Guarantees:
    1. 100% pure: ZERO SQL, ZERO DB session, ZERO network, ZERO env vars, ZERO system clock.
    2. NEVER computes final `content_hash v1` (computed downstream in `Order Management` after
       `Branch Resolver` resolves trusted `branch_id` and after `L1`).
    3. Enforces mandatory `source_status_raw` on `STATUS_CHANGE` with
       `ContractValidationError(reason_code='MISSING_REQUIRED_STATUS')`.
    4. Resolves all `SourceTimestampValue` fields strictly to UTC via
       `config_snapshot.declared_timezone` (failing closed with `MISSING_DECLARED_TIMEZONE`,
       `INVALID_DECLARED_TIMEZONE`, `NONEXISTENT_LOCAL_TIMESTAMP`, or `AMBIGUOUS_LOCAL_TIMESTAMP`).
    5. Performs single-pass Unicode `NFC` + trim normalization (`S5-D5`) on canonical strings,
       strictly preserving `None` vs `""` on `item_description` and preserving `options` as
       `None` / `()` / original element order.
    """
    if not isinstance(event, CanonicalEvent):
        raise ContractValidationError(
            f"Expected CanonicalEvent instance, got {type(event).__name__}.",
            reason_code="INVALID_CONTRACT",
        )
    if not isinstance(config_snapshot, SourceConfigSnapshot):
        raise ContractValidationError(
            f"Expected SourceConfigSnapshot instance, got {type(config_snapshot).__name__}.",
            reason_code="INVALID_CONTRACT",
        )

    # Freshness token mutual exclusivity check
    if event.source_version is not None and event.source_updated_at is not None:
        raise ContractValidationError(
            "Event cannot carry both 'source_version' and 'source_updated_at'.",
            reason_code="CONFLICTING_FRESHNESS_TOKENS",
        )

    # Normalize optional source_status_raw via NFC + trim
    norm_source_status_raw: Optional[str]
    if event.source_status_raw is None:
        norm_source_status_raw = None
    else:
        cleaned_status = _normalize_nfc_trimmed(event.source_status_raw)
        norm_source_status_raw = cleaned_status if cleaned_status else None

    # Mandatory status rule for STATUS_CHANGE (v1.1 §§5, 8, 12; Pipeline §5.2)
    if event.kind == "STATUS_CHANGE" and norm_source_status_raw is None:
        raise ContractValidationError(
            "STATUS_CHANGE event requires a non-empty 'source_status_raw'.",
            reason_code="MISSING_REQUIRED_STATUS",
        )

    # ORDER_UPSERT structural completeness checks before timestamp conversion
    if event.kind == "ORDER_UPSERT":
        if event.placed_at is None:
            raise ContractValidationError(
                "ORDER_UPSERT requires 'placed_at'.",
                reason_code="INVALID_CONTRACT",
                details={"field": "placed_at"},
            )
        if event.currency is None:
            raise ContractValidationError(
                "ORDER_UPSERT requires ISO-4217 'currency'.",
                reason_code="INVALID_CONTRACT",
                details={"field": "currency"},
            )
        if event.total_amount is None:
            raise ContractValidationError(
                "ORDER_UPSERT requires 'total_amount'.",
                reason_code="INVALID_CONTRACT",
                details={"field": "total_amount"},
            )
        if len(event.items) < 1:
            raise ContractValidationError(
                "ORDER_UPSERT requires at least one order item.",
                reason_code="INVALID_CONTRACT",
                details={"field": "items"},
            )

    declared_tz = config_snapshot.declared_timezone

    # Resolve all source timestamps strictly to UTC
    event_time_utc = resolve_source_timestamp_to_utc(event.event_time, declared_tz)
    placed_at_utc: Optional[datetime] = (
        resolve_source_timestamp_to_utc(event.placed_at, declared_tz)
        if event.placed_at is not None
        else None
    )
    source_updated_at_utc: Optional[datetime] = (
        resolve_source_timestamp_to_utc(event.source_updated_at, declared_tz)
        if event.source_updated_at is not None
        else None
    )
    cancelled_at_utc: Optional[datetime] = (
        resolve_source_timestamp_to_utc(event.cancelled_at, declared_tz)
        if event.cancelled_at is not None
        else None
    )

    # Single-pass NFC + trim normalization for canonical text fields
    norm_source_code = _normalize_nfc_trimmed(event.source_code)
    norm_external_store_id = _normalize_nfc_trimmed(event.external_store_id)
    norm_external_order_id = _normalize_nfc_trimmed(event.external_order_id)
    norm_external_event_id = _normalize_optional_nfc_nonempty(
        event.external_event_id,
        field_name="external_event_id",
    )
    norm_cancel_reason_raw: Optional[str] = (
        _normalize_nfc_trimmed(event.cancel_reason_raw)
        if event.cancel_reason_raw is not None
        else None
    )

    norm_items = tuple(_normalize_canonical_item(item) for item in event.items)

    try:
        return NormalizedCanonicalEvent(
            schema_version=event.schema_version,
            kind=event.kind,
            source_code=norm_source_code,
            external_store_id=norm_external_store_id,
            external_order_id=norm_external_order_id,
            external_event_id=norm_external_event_id,
            event_time=event_time_utc,
            source_status_raw=norm_source_status_raw,
            source_version=event.source_version,
            source_updated_at=source_updated_at_utc,
            placed_at=placed_at_utc,
            currency=event.currency,
            total_amount=event.total_amount,
            subtotal_amount=event.subtotal_amount,
            discount_total=event.discount_total,
            delivery_fee=event.delivery_fee,
            tax_total=event.tax_total,
            items=norm_items,
            cancelled_at=cancelled_at_utc,
            cancel_reason_raw=norm_cancel_reason_raw,
            has_quality_warning=event.has_quality_warning,
            source_extras=event.source_extras,
        )
    except (ValidationError, ValueError) as exc:
        raise ContractValidationError(
            f"Normalized canonical event contract violation: {exc}",
            reason_code="INVALID_CONTRACT",
        ) from exc


# =============================================================================
# 4. `Branch Resolver` (`resolve_branch` — `D2`, `tenant_id` RLS)
# =============================================================================

_RESOLVE_BRANCH_SQL = text(
    """
    SELECT bpm.branch_id, bpm.external_store_id
    FROM public.branch_partner_mappings bpm
    JOIN public.branches b
      ON b.tenant_id = bpm.tenant_id
     AND b.id = bpm.branch_id
    WHERE bpm.tenant_id = :tenant_id
      AND bpm.integration_id = :integration_id
      AND bpm.external_store_id = :external_store_id
      AND bpm.is_active = true
      AND b.is_active = true
    LIMIT 1
    """
)


async def resolve_branch(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    integration_id: uuid.UUID,
    external_store_id: str,
) -> BranchResolutionResult:
    """
    Resolves trusted `branch_id` and DB-authoritative `trusted_external_store_id`
    (`bpm.external_store_id`) for `(tenant_id, integration_id, external_store_id)` using
    `public.branch_partner_mappings` joined with `public.branches` under active tenant RLS.

    Requires BOTH `bpm.is_active = true` AND `b.is_active = true`. Returns
    `BranchResolutionResult(resolved=False, reason_code='UNMAPPED_STORE')` on absence or
    deactivation (`D2`). NEVER falls back to an unverified raw `external_store_id` value.
    """
    cleaned_store_id = _normalize_nfc_trimmed(external_store_id)
    if not cleaned_store_id:
        return BranchResolutionResult(
            resolved=False,
            branch_id=None,
            reason_code="UNMAPPED_STORE",
            trusted_external_store_id=None,
        )

    row = (
        await session.execute(
            _RESOLVE_BRANCH_SQL,
            {
                "tenant_id": tenant_id,
                "integration_id": integration_id,
                "external_store_id": cleaned_store_id,
            },
        )
    ).mappings().first()

    if row is None or row["branch_id"] is None:
        return BranchResolutionResult(
            resolved=False,
            branch_id=None,
            reason_code="UNMAPPED_STORE",
            trusted_external_store_id=None,
        )

    # Extract trusted_external_store_id strictly from matched `bpm.external_store_id` column
    # (never falls back to unverified input; remains None if absent in legacy test doubles).
    raw_trusted_store = row.get("external_store_id")
    trusted_store_id: Optional[str] = None
    if raw_trusted_store is not None:
        cleaned_trusted = str(raw_trusted_store).strip()
        if cleaned_trusted:
            trusted_store_id = cleaned_trusted

    return BranchResolutionResult(
        resolved=True,
        branch_id=uuid.UUID(str(row["branch_id"])),
        reason_code=None,
        trusted_external_store_id=trusted_store_id,
    )


# =============================================================================
# 5. Pure `Status Mapper` (`map_source_status` — `MP-3`, `D11`, Event-Kind Aware)
# =============================================================================


def map_source_status(
    event: NormalizedCanonicalEvent,
    config_snapshot: SourceConfigSnapshot,
) -> StatusMappingResult:
    """
    Pure event-kind-aware `Status Mapper` (`MP-3`, `D11`, `Canonical Order Model v1.1 §6`).

    Rules:
    1. `ORDER_UPSERT` with `source_status_raw is None`:
       Valid (NOT `UNMAPPED_STATUS`); returns `(mapped=True, canonical_status=None,
       mapping_version=None)` so `Order Management` defaults to `'NEW'` on order creation or
       preserves existing order status on updates.
    2. `STATUS_CHANGE` with `source_status_raw is None`:
       Defense-in-depth `ContractValidationError(reason_code='MISSING_REQUIRED_STATUS')`.
    3. Present `source_status_raw` (either `ORDER_UPSERT` or `STATUS_CHANGE`):
       Looks up `source_status_raw` in `config_snapshot.status_mappings` for
       `config_snapshot.active_mapping_version`. If missing (or `active_mapping_version is None`),
       returns `(mapped=False, reason_code='UNMAPPED_STATUS')` for `NEEDS_REVIEW`.
    """
    if event.kind == "ORDER_UPSERT" and event.source_status_raw is None:
        return StatusMappingResult(
            mapped=True,
            canonical_status=None,
            mapping_version=None,
            reason_code=None,
        )

    if event.kind == "STATUS_CHANGE" and event.source_status_raw is None:
        raise ContractValidationError(
            "STATUS_CHANGE requires a non-empty 'source_status_raw'.",
            reason_code="MISSING_REQUIRED_STATUS",
        )

    raw_status = event.source_status_raw
    if raw_status is None:
        return StatusMappingResult(
            mapped=False,
            canonical_status=None,
            mapping_version=None,
            reason_code="UNMAPPED_STATUS",
        )

    if config_snapshot.active_mapping_version is None:
        return StatusMappingResult(
            mapped=False,
            canonical_status=None,
            mapping_version=None,
            reason_code="UNMAPPED_STATUS",
        )

    mapped_status = config_snapshot.status_mappings.get(raw_status)
    if mapped_status is None:
        # Check NFC-normalized dictionary keys in case DB stored non-NFC equivalent raw text
        for db_key, canonical_val in config_snapshot.status_mappings.items():
            if _normalize_nfc_trimmed(db_key) == raw_status:
                mapped_status = canonical_val
                break

    if mapped_status is None:
        return StatusMappingResult(
            mapped=False,
            canonical_status=None,
            mapping_version=None,
            reason_code="UNMAPPED_STATUS",
        )

    return StatusMappingResult(
        mapped=True,
        canonical_status=mapped_status,
        mapping_version=config_snapshot.active_mapping_version,
        reason_code=None,
    )


# =============================================================================
# 6. Complete `ResolvedEvent` Builder
# =============================================================================


def build_resolved_event(
    *,
    tenant_id: uuid.UUID,
    branch_id: uuid.UUID,
    source_id: uuid.UUID,
    integration_id: uuid.UUID,
    normalized_event: NormalizedCanonicalEvent,
    config_snapshot: SourceConfigSnapshot,
    status_mapping: StatusMappingResult,
    raw_event_id: uuid.UUID,
    job_id: uuid.UUID,
    event_ordinal: int,
    received_at: datetime,
    ordering_key: Optional[str] = None,
    trusted_external_store_id: Optional[str] = None,
) -> ResolvedEvent:
    """
    Constructs the immutable `ResolvedEvent` delivered from `T2` pre-`L1` steps to
    `Order Management` (`Pipeline §11.2`, `P3-BP-3`).
    """
    if not status_mapping.mapped:
        raise ValueError(
            f"Cannot build ResolvedEvent from unmapped status result (reason={status_mapping.reason_code!r})."
        )

    canonical_key = build_ordering_key(
        tenant_id,
        source_id,
        integration_id,
        normalized_event.external_order_id,
    )
    effective_key = canonical_key if ordering_key is None else ordering_key

    return ResolvedEvent(
        tenant_id=tenant_id,
        branch_id=branch_id,
        source_id=source_id,
        integration_id=integration_id,
        trusted_external_store_id=trusted_external_store_id,
        event=normalized_event,
        source_config=config_snapshot,
        canonical_status=status_mapping.canonical_status,
        mapping_version=status_mapping.mapping_version,
        raw_event_id=raw_event_id,
        job_id=job_id,
        event_ordinal=event_ordinal,
        received_at=received_at,
        ordering_key=effective_key,
    )


__all__ = [
    "BranchResolutionResult",
    "StatusMappingResult",
    "load_source_config_snapshot",
    "validate_and_normalize_canonical_event",
    "resolve_branch",
    "map_source_status",
    "build_resolved_event",
]
