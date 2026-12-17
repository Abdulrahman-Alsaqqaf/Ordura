"""
ORDURA `APPLY_EVENT` Catalog Resolution Service (Phase 3 Backend Prep — P3-BP-3, Option 1A).

Executes a single batched, read-only SQLAlchemy Core `SELECT` against
`public.partner_menu_item_mappings` under `ordura_worker_apply` and active tenant RLS
(`pmim_worker_apply_select_rls`, Migration 005) strictly AFTER Steps 1-6 (`resolve_branch()`
and `ResolvedEvent`) and strictly BEFORE `L1`, `content_hash v1`, and `SAVEPOINT` (`OAD-03 Option 1A`).

Authoritative Resolution Semantics (`ordura_phase3_backend_prep_plan_v1.0.3.md §3.1, §3.3, §6 P3-BP-3`):
1. Active mappings only: filters `partner_menu_item_mappings.is_active IS TRUE` within
   `(tenant_id, integration_id, trusted_external_store_id)`. Does NOT filter `menu_items.is_active`
   (preserving the explicit separation between resolution eligibility and catalog availability).
2. `EXTERNAL_ID` exclusivity & NO fallback: when an incoming order item carries
   `external_item_id IS NOT NULL`, resolves EXCLUSIVELY against `match_method = 'EXTERNAL_ID'`
   via `normalize_optional_external_item_id()`. If `external_item_id` does not match an active
   mapping OR fails strict `OAD-01` catalog identifier validation (e.g., `ZWJ`/`ZWNJ`/`Bidi`/non-NUL
   `Cc` accepted by the unchanged inbound contract), skips catalog resolution for that item ONLY
   (`menu_item_id = None`), NEVER falls back to `NORMALIZED_NAME`, NEVER rejects the order, and
   NEVER mutates the inbound `external_item_id` persisted in `Order Core`.
3. `NORMALIZED_NAME` fallback ONLY when `external_item_id IS NULL`: computes the deterministic key
   using the exact same pure `normalize_catalog_item_name()` function (`OAD-01`) used during
   mapping creation. If name normalization fails, leaves `menu_item_id = None` without rejecting
   the order.
4. Safe skip when optional `trusted_external_store_id` is absent/empty (post-branch-resolution
   compatibility case): executes ZERO SQL queries, maps every item to `None`, and lets order
   processing continue normally without searching across other stores or rejecting the order.

Security & Architectural Guardrails:
- Pure read-only service: ZERO `fastapi`/`starlette` imports, ZERO imports from `api`, `adapters`,
  `workers`, `intake_service`, or `order_management_service`.
- ZERO access to any of the 5 `Order Core` tables (`T45` preserved).
- ZERO ORM writes/hydrated instances (`session.new/dirty/deleted` stay empty before `SAVEPOINT`).
- ZERO `commit()`, `rollback()`, `SET ROLE`, `SET LOCAL ROLE`, `INSERT`, `UPDATE`, or `DELETE`.
- ZERO bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Mapping, Optional, Sequence
import uuid

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.menu_models import PartnerMenuItemMapping
from backend.app.schemas.ingestion import CanonicalOrderItem
from backend.app.services.catalog_normalization import (
    CatalogNormalizationError,
    normalize_catalog_item_name,
    normalize_optional_external_item_id,
)

_PMIM_RESOLUTION_PROJECTION = (
    PartnerMenuItemMapping.match_method.label("match_method"),
    PartnerMenuItemMapping.external_item_id.label("external_item_id"),
    PartnerMenuItemMapping.normalized_name_key.label("normalized_name_key"),
    PartnerMenuItemMapping.menu_item_id.label("menu_item_id"),
)


class CatalogResolutionService:
    """
    Batched, read-only catalog resolver for `APPLY_EVENT` (`ORDER_UPSERT`) under
    `ordura_worker_apply` and active tenant RLS (`OAD-03 Option 1A`).
    """

    async def resolve_order_items_catalog(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        integration_id: uuid.UUID,
        trusted_external_store_id: Optional[str],
        items: Sequence[CanonicalOrderItem],
    ) -> Mapping[int, Optional[uuid.UUID]]:
        """
        Resolves canonical `menu_item_id` values indexed by `item.line_no` in a single batched
        `SELECT` on `public.partner_menu_item_mappings` for `(tenant_id, integration_id,
        trusted_external_store_id, is_active = true)`.

        Returns an immutable `Mapping[int, Optional[uuid.UUID]]` covering every incoming `line_no`.
        """
        result: dict[int, Optional[uuid.UUID]] = {int(item.line_no): None for item in items}

        # Safe skip (Case 2 — post-branch-resolution compatibility): absent/empty
        # `trusted_external_store_id` or empty items -> 0 catalog queries, all None.
        if not items or trusted_external_store_id is None:
            return MappingProxyType(result)

        cleaned_store_id = trusted_external_store_id.strip()
        if not cleaned_store_id:
            return MappingProxyType(result)

        item_lookup_plan: dict[int, tuple[str, str]] = {}
        ext_keys: set[str] = set()
        name_keys: set[str] = set()

        for item in items:
            line_no = int(item.line_no)
            if item.external_item_id is not None:
                # Strict EXTERNAL_ID exclusivity: NEVER fall back to NORMALIZED_NAME when
                # external_item_id is present (even if rejected by strict OAD-01 catalog policy).
                try:
                    normalized_ext_id = normalize_optional_external_item_id(item.external_item_id)
                except CatalogNormalizationError:
                    continue
                if normalized_ext_id is not None:
                    item_lookup_plan[line_no] = ("EXTERNAL_ID", normalized_ext_id)
                    ext_keys.add(normalized_ext_id)
            else:
                # NORMALIZED_NAME path ONLY when external_item_id IS NULL.
                try:
                    normalized_name = normalize_catalog_item_name(item.item_name)
                except CatalogNormalizationError:
                    continue
                item_lookup_plan[line_no] = ("NORMALIZED_NAME", normalized_name)
                name_keys.add(normalized_name)

        if not ext_keys and not name_keys:
            return MappingProxyType(result)

        key_clauses: list[Any] = []
        if ext_keys:
            key_clauses.append(
                and_(
                    PartnerMenuItemMapping.match_method == "EXTERNAL_ID",
                    PartnerMenuItemMapping.external_item_id.is_not(None),
                    PartnerMenuItemMapping.external_item_id.in_(tuple(sorted(ext_keys))),
                )
            )
        if name_keys:
            key_clauses.append(
                and_(
                    PartnerMenuItemMapping.match_method == "NORMALIZED_NAME",
                    PartnerMenuItemMapping.external_item_id.is_(None),
                    PartnerMenuItemMapping.normalized_name_key.in_(tuple(sorted(name_keys))),
                )
            )

        stmt = (
            select(*_PMIM_RESOLUTION_PROJECTION)
            .select_from(PartnerMenuItemMapping)
            .where(
                PartnerMenuItemMapping.tenant_id == tenant_id,
                PartnerMenuItemMapping.integration_id == integration_id,
                PartnerMenuItemMapping.external_store_id == cleaned_store_id,
                PartnerMenuItemMapping.is_active.is_(True),
                or_(*key_clauses),
            )
        )

        rows = (await session.execute(stmt)).mappings().all()

        ext_matches: dict[str, uuid.UUID] = {}
        name_matches: dict[str, uuid.UUID] = {}
        for row in rows:
            mid_raw = row.get("menu_item_id")
            if mid_raw is None:
                continue
            mid = mid_raw if isinstance(mid_raw, uuid.UUID) else uuid.UUID(str(mid_raw))
            method = row.get("match_method")
            row_ext_id = row.get("external_item_id")
            row_norm_name = row.get("normalized_name_key")
            if method == "EXTERNAL_ID" and row_ext_id is not None:
                ext_matches[str(row_ext_id)] = mid
            elif method == "NORMALIZED_NAME" and row_ext_id is None and row_norm_name is not None:
                name_matches[str(row_norm_name)] = mid

        for line_no, (method, key) in item_lookup_plan.items():
            if method == "EXTERNAL_ID":
                result[line_no] = ext_matches.get(key)
            else:
                result[line_no] = name_matches.get(key)

        return MappingProxyType(result)


default_catalog_resolution_service = CatalogResolutionService()


async def resolve_order_items_catalog(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    integration_id: uuid.UUID,
    trusted_external_store_id: Optional[str],
    items: Sequence[CanonicalOrderItem],
) -> Mapping[int, Optional[uuid.UUID]]:
    """Module-level convenience wrapper around `default_catalog_resolution_service`."""
    return await default_catalog_resolution_service.resolve_order_items_catalog(
        session,
        tenant_id=tenant_id,
        integration_id=integration_id,
        trusted_external_store_id=trusted_external_store_id,
        items=items,
    )


__all__ = [
    "CatalogResolutionService",
    "default_catalog_resolution_service",
    "resolve_order_items_catalog",
]
