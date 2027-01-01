"""
ORDURA Slice S6 Outbound Catalog Synchronization Service (`ADR-007`).

Guarantees:
1. Transactional Outbox: enqueue methods NEVER commit — they participate in the caller's
   exact database transaction so rollback prevents any orphaned outbound event.
2. Monotonic Version & Out-of-Order Protection: newer versions immediately mark older
   `PENDING`/`RETRYING` rows `SUPERSEDED`; workers never overwrite newer partner versions.
3. Unmapped Protection: unmapped integrations are persisted as `UNMAPPED` (never dispatched).
4. Retry + Exponential Backoff + Jitter: retries `Timeout`, connection errors, `429`, `5xx`;
   permanent `4xx` fail fast to Dead Letter (`FAILED`).
5. Durable Circuit Breaker (`CLOSED | OPEN | HALF_OPEN`) shared across concurrent workers.
6. Real Reconciliation against partner `/sync/reconcile` endpoints + manual retry/resync.
7. Exact `Decimal -> minor` conversion (ZERO `float`), ZERO discount-bearer assumptions,
   and ZERO secret leakage.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import random
from typing import Any, Collection, Optional
import uuid

import httpx
from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.adapters.outbound.base import (
    OutboundDispatchResult,
    PartnerEndpointConfig,
    decimal_to_minor,
    sanitize_sync_error,
)
from backend.app.adapters.outbound.registry import (
    DEFAULT_OUTBOUND_ADAPTER_REGISTRY,
    OutboundAdapterRegistry,
)
from backend.app.core.config import settings
from backend.app.models.catalog_pricing_models import (
    CatalogAuditEvent,
    MenuItemDisplayMetadata,
    MenuItemPartnerPrice,
    Promotion,
    PromotionIntegration,
    PromotionItem,
)
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.menu_models import MenuItem, PartnerMenuItemMapping
from backend.app.models.order_models import Order
from backend.app.models.outbound_sync_models import (
    OutboundSyncEvent,
    PartnerCircuitBreaker,
    PartnerSyncReconciliationRun,
    PartnerSyncState,
)
from backend.app.models.partner_integration import Integration
from backend.app.schemas.outbound_sync import (
    OutboundSyncEventDTO,
    PartnerCircuitBreakerDTO,
    PartnerSyncStateDTO,
    ReconciliationRunDTO,
)


class OutboundSyncError(Exception):
    """Domain error for S6 Outbound Sync."""


class OutboundSyncNotFoundError(OutboundSyncError):
    """Entity or event not found (`404`)."""


class OutboundSyncConflictError(OutboundSyncError):
    """Invalid retry/state conflict (`409`)."""


ITEM_SYNC_ENTITY_TYPES: tuple[str, ...] = ("MENU_ITEM", "PARTNER_PRICE", "AVAILABILITY")


def entity_version_family(entity_type: str) -> tuple[str, ...]:
    """
    Entity types sharing one monotonic version sequence on `(tenant_id, integration_id, entity_id)`.
    - `MENU_ITEM`, `PARTNER_PRICE`, and `AVAILABILITY` all advance `menu_items.catalog_version`.
    - `PROMOTION` uses its own `promotions.version` sequence.
    """
    if entity_type in ITEM_SYNC_ENTITY_TYPES:
        return ITEM_SYNC_ENTITY_TYPES
    return (entity_type,)


def entity_family_lock_key(
    tenant_id: uuid.UUID,
    integration_id: uuid.UUID,
    entity_id: uuid.UUID,
    entity_type: str,
) -> str:
    family_name = "ITEM" if entity_type in ITEM_SYNC_ENTITY_TYPES else entity_type
    return f"ordura:s6:{tenant_id}:{integration_id}:{entity_id}:{family_name}"


def should_overwrite_sync_state(
    *,
    existing_local_version: int,
    existing_confirmed_version: Optional[int],
    existing_status: str,
    incoming_version: int,
    incoming_status: str,
) -> bool:
    """
    Pure monotonic state-transition guard for `partner_sync_states`.
    Never allows older events to regress or overwrite a newer version's state, and never
    allows `SUPERSEDED`/non-`SYNCED` outcomes to downgrade `SYNCED` at the same or lower version.
    """
    if incoming_version < existing_local_version:
        return False
    if existing_confirmed_version is not None and incoming_version < existing_confirmed_version:
        return False
    if (
        incoming_version == existing_local_version
        and existing_status == "SYNCED"
        and incoming_status != "SYNCED"
    ):
        return False
    return True


def select_authoritative_item_sync_state(
    states: list[PartnerSyncState],
) -> tuple[Optional[PartnerSyncState], Optional[int]]:
    """
    Picks the single authoritative state across `MENU_ITEM`/`PARTNER_PRICE`/`AVAILABILITY`
    for an `(integration_id, menu_item_id)` pair, ordering strictly by version first
    (never letting an older row's later `updated_at` mask a newer version's `SYNCED` status).
    """
    if not states:
        return (None, None)
    confirmed_vals = [
        int(s.partner_confirmed_version)
        for s in states
        if s.partner_confirmed_version is not None
    ]
    max_confirmed = max(confirmed_vals) if confirmed_vals else None
    best = max(
        states,
        key=lambda s: (
            int(s.local_version),
            int(s.partner_confirmed_version or 0),
            1 if s.sync_status == "SYNCED" else 0,
            s.updated_at,
        ),
    )
    return (best, max_confirmed)


# A partner's version number is outside data: keep it well inside an INTEGER column.
_MAX_CAUGHT_UP_VERSION = 1_000_000_000


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def compute_retry_backoff_seconds(
    attempt_count: int,
    *,
    base_seconds: float = 2.0,
    max_seconds: float = 120.0,
    retry_after_seconds: Optional[int] = None,
    jitter_seconds: Optional[float] = None,
) -> float:
    """Exponential backoff with jitter, honoring Partner `Retry-After` when larger."""
    exp = max(0, attempt_count - 1)
    raw = min(max_seconds, base_seconds * (2**exp))
    if retry_after_seconds is not None and retry_after_seconds > raw:
        jitter = jitter_seconds if jitter_seconds is not None else random.uniform(0.0, 0.5)
        return min(max_seconds, float(retry_after_seconds) + jitter)
    jitter = jitter_seconds if jitter_seconds is not None else random.uniform(0.0, min(2.0, raw * 0.25))
    return min(max_seconds, raw + jitter)


def _as_int(value: Any) -> Optional[int]:
    """A number sent by a partner, or None when it is missing or unreadable."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def build_catalog_item_outbound_payload(
    *,
    tenant_id: uuid.UUID,
    idempotency_key: str,
    item: MenuItem,
    external_item_id: Optional[str],
    branch_ids: list[uuid.UUID],
    override_price: Optional[Decimal],
    is_partner_available: bool,
    sync_version: int,
    image_url: Optional[str] = None,
    is_popular: bool = False,
    modifiers: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Builds exact `Ordura-Partners` `CatalogSyncPayload` with integer minor units (1000 = 1.000)."""
    base_minor = decimal_to_minor(item.base_price)
    channel_minor = decimal_to_minor(override_price) if override_price is not None else None
    is_published = bool(item.is_active)
    effective_available = bool(item.is_active and item.is_available and is_partner_available)
    item_payload: dict[str, Any] = {
        "canonicalMenuItemId": str(item.id),
        "internalSku": item.internal_sku,
        "externalItemId": external_item_id,
        "nameAr": item.canonical_name_ar,
        "descriptionAr": item.description_ar,
        "categoryAr": item.category or "عام",
        "imageUrl": image_url,
        "isPopular": bool(is_popular),
        "basePriceMinor": base_minor,
        "channelPriceMinor": channel_minor,
        "isPublished": is_published,
        "isAvailable": effective_available,
        "branchIds": [str(b) for b in branch_ids],
        "modifiers": list(modifiers or []),
        "syncVersion": sync_version,
    }
    return {
        "idempotencyKey": idempotency_key,
        "syncVersion": sync_version,
        "tenantId": str(tenant_id),
        "items": [item_payload],
    }


def build_order_status_outbound_payload(
    *,
    idempotency_key: str,
    external_order_id: str,
    ordura_order_id: uuid.UUID,
    operational_status: str,
    version: int,
    reason: Optional[str],
    occurred_at: datetime,
) -> dict[str, Any]:
    """Builds exact `Ordura-Partners` `OrduraOrderStatusSyncPayload`."""
    return {
        "idempotencyKey": idempotency_key,
        "externalOrderId": external_order_id,
        "orduraOrderId": str(ordura_order_id),
        "operationalStatus": operational_status,
        "version": version,
        "reason": reason.strip() if reason and reason.strip() else None,
        "occurredAtIso": occurred_at.astimezone(timezone.utc).isoformat(),
    }


def build_promotion_outbound_payload(
    *,
    tenant_id: uuid.UUID,
    idempotency_key: str,
    promo: Promotion,
    item_ids: list[uuid.UUID],
    action: str,
) -> dict[str, Any]:
    """Builds exact `Ordura-Partners` `PromotionSyncPayload` (ZERO discount-bearer fields!)."""
    if promo.discount_type == "PERCENTAGE":
        disc_val: int = int(promo.discount_value.quantize(Decimal("1")))
        badge_ar = f"خصم {disc_val}%"
    else:
        disc_val = decimal_to_minor(promo.discount_value)
        curr = (promo.currency or "YER").strip().upper()
        badge_ar = f"خصم {promo.discount_value.quantize(Decimal('0.001'))} {curr}"
    return {
        "idempotencyKey": idempotency_key,
        "syncVersion": promo.version,
        "tenantId": str(tenant_id),
        "action": action,
        "promotion": {
            "promotionId": str(promo.id),
            "nameAr": promo.title_ar,
            "badgeAr": badge_ar,
            "discountType": promo.discount_type,
            "discountValue": disc_val,
            "targetItemIds": [str(i) for i in item_ids],
            "targetBranchIds": [],
            "startsAtIso": promo.starts_at.astimezone(timezone.utc).isoformat(),
            "endsAtIso": promo.ends_at.astimezone(timezone.utc).isoformat(),
            "isActive": bool(promo.is_active) if action == "UPSERT" else False,
            "syncVersion": promo.version,
        },
    }


def evaluate_circuit_breaker_transition(
    *,
    current_state: str,
    consecutive_failures: int,
    failure_threshold: int,
    recovery_timeout_seconds: int,
    succeeded: bool,
    retryable_failure: bool,
    now: datetime,
) -> tuple[str, int, Optional[datetime], Optional[datetime], bool]:
    """
    Pure deterministic Circuit Breaker state transition helper.
    Returns `(new_state, new_failures, opened_at, open_until, half_open_probe_in_flight)`.
    """
    if succeeded:
        return ("CLOSED", 0, None, None, False)

    if not retryable_failure:
        # Permanent 4xx indicates request/data error, NOT partner outage.
        if current_state == "HALF_OPEN":
            return ("CLOSED", 0, None, None, False)
        return (current_state, consecutive_failures, None, None, False)

    new_failures = consecutive_failures + 1
    if current_state == "HALF_OPEN" or new_failures >= failure_threshold:
        return (
            "OPEN",
            new_failures,
            now,
            now + timedelta(seconds=recovery_timeout_seconds),
            False,
        )
    return ("CLOSED", new_failures, None, None, False)


class OutboundSyncService:
    """Transactional outbox, worker coordination, circuit breaker, retry, and reconciliation service."""

    def __init__(self, registry: OutboundAdapterRegistry = DEFAULT_OUTBOUND_ADAPTER_REGISTRY) -> None:
        self._registry = registry

    async def _acquire_family_lock(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        integration_id: uuid.UUID,
        entity_id: uuid.UUID,
        entity_type: str,
    ) -> None:
        """Transaction-scoped PostgreSQL advisory lock (released on commit/rollback, never held during HTTP)."""
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": entity_family_lock_key(tenant_id, integration_id, entity_id, entity_type)},
        )

    async def _try_acquire_family_lock(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        integration_id: uuid.UUID,
        entity_id: uuid.UUID,
        entity_type: str,
    ) -> bool:
        """Non-blocking advisory lock to avoid row-lock <-> advisory-lock deadlocks in workers."""
        got = await db.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": entity_family_lock_key(tenant_id, integration_id, entity_id, entity_type)},
        )
        return bool(got)

    async def _get_family_version_high_water(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        integration_id: uuid.UUID,
        entity_id: uuid.UUID,
        entity_type: str,
        exclude_event_id: Optional[uuid.UUID] = None,
    ) -> tuple[Optional[int], Optional[int]]:
        """
        Returns `(max_confirmed_version, max_newer_event_version)` across the unified entity family.
        `max_newer_event_version` considers `PENDING`, `RETRYING`, `PROCESSING`, and `SYNCED` events.
        """
        family = entity_version_family(entity_type)
        max_confirmed = (
            await db.execute(
                select(func.max(PartnerSyncState.partner_confirmed_version)).where(
                    PartnerSyncState.tenant_id == tenant_id,
                    PartnerSyncState.integration_id == integration_id,
                    PartnerSyncState.entity_id == entity_id,
                    PartnerSyncState.entity_type.in_(family),
                )
            )
        ).scalar_one_or_none()
        ev_stmt = select(func.max(OutboundSyncEvent.catalog_version)).where(
            OutboundSyncEvent.tenant_id == tenant_id,
            OutboundSyncEvent.integration_id == integration_id,
            OutboundSyncEvent.entity_id == entity_id,
            OutboundSyncEvent.entity_type.in_(family),
            OutboundSyncEvent.sync_status.in_(("PENDING", "RETRYING", "PROCESSING", "SYNCED")),
        )
        if exclude_event_id is not None:
            ev_stmt = ev_stmt.where(OutboundSyncEvent.id != exclude_event_id)
        max_ev = (await db.execute(ev_stmt)).scalar_one_or_none()
        return (
            int(max_confirmed) if max_confirmed is not None else None,
            int(max_ev) if max_ev is not None else None,
        )

    async def _supersede_older_queued(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        integration_id: uuid.UUID,
        entity_type: str,
        entity_id: uuid.UUID,
        new_version: int,
        new_event_id: uuid.UUID,
    ) -> None:
        family = entity_version_family(entity_type)
        await db.execute(
            update(OutboundSyncEvent)
            .where(
                OutboundSyncEvent.tenant_id == tenant_id,
                OutboundSyncEvent.integration_id == integration_id,
                OutboundSyncEvent.entity_type.in_(family),
                OutboundSyncEvent.entity_id == entity_id,
                OutboundSyncEvent.id != new_event_id,
                OutboundSyncEvent.catalog_version < new_version,
                OutboundSyncEvent.sync_status.in_(("PENDING", "RETRYING")),
            )
            .values(
                sync_status="SUPERSEDED",
                superseded_by_event_id=new_event_id,
                locked_by=None,
                locked_until=None,
                updated_at=_utcnow(),
            )
        )

    async def _upsert_sync_state(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        integration_id: uuid.UUID,
        entity_type: str,
        entity_id: uuid.UUID,
        sync_status: str,
        local_version: int,
        last_event_id: uuid.UUID,
        clear_error: bool = False,
        partner_confirmed_version: Optional[int] = None,
        synced_at: Optional[datetime] = None,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        http_status: Optional[int] = None,
    ) -> None:
        now = _utcnow()
        row = (
            await db.execute(
                select(PartnerSyncState)
                .where(
                    PartnerSyncState.tenant_id == tenant_id,
                    PartnerSyncState.integration_id == integration_id,
                    PartnerSyncState.entity_type == entity_type,
                    PartnerSyncState.entity_id == entity_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            row = PartnerSyncState(
                tenant_id=tenant_id,
                integration_id=integration_id,
                entity_type=entity_type,
                entity_id=entity_id,
                sync_status=sync_status,
                local_version=local_version,
                partner_confirmed_version=partner_confirmed_version,
                last_event_id=last_event_id,
                last_synced_at=synced_at,
                last_error_at=now if error_code else None,
                last_http_status=http_status,
                last_error_code=error_code,
                last_error_message=error_message,
                updated_at=now,
            )
            db.add(row)
        else:
            # Always advance monotonic confirmed version when ACKed higher; never regress.
            if partner_confirmed_version is not None:
                prev = row.partner_confirmed_version or 0
                row.partner_confirmed_version = max(prev, partner_confirmed_version)
            if not should_overwrite_sync_state(
                existing_local_version=int(row.local_version),
                existing_confirmed_version=row.partner_confirmed_version,
                existing_status=row.sync_status,
                incoming_version=local_version,
                incoming_status=sync_status,
            ):
                row.local_version = max(int(row.local_version), local_version)
                return
            row.local_version = max(int(row.local_version), local_version)
            row.sync_status = sync_status
            row.last_event_id = last_event_id
            if synced_at is not None:
                row.last_synced_at = synced_at
            if clear_error:
                row.last_error_code = None
                row.last_error_message = None
                row.last_http_status = http_status
            elif error_code or error_message:
                row.last_error_at = now
                row.last_error_code = error_code
                row.last_error_message = error_message
                row.last_http_status = http_status
            row.updated_at = now

    async def enqueue_item_sync(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: Optional[uuid.UUID],
        item: MenuItem,
        operation: str,
        entity_type: str = "MENU_ITEM",
        target_integration_ids: Optional[list[uuid.UUID]] = None,
        respect_locked_overrides: bool = False,
        branch_id: Optional[uuid.UUID] = None,
        correlation_id: Optional[str] = None,
        skip_integrations_without_mapping: bool = False,
        override_version: Optional[int] = None,
    ) -> list[OutboundSyncEvent]:
        """
        Enqueues outbound sync events inside the CALLER's active DB transaction (NEVER commits).
        """
        corr = correlation_id or f"corr-{uuid.uuid4().hex[:16]}"
        version = override_version if override_version is not None else int(item.catalog_version)
        stmt = (
            select(Integration, DeliveryPartner)
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .where(Integration.tenant_id == tenant_id, Integration.is_active.is_(True))
            .order_by(DeliveryPartner.code.asc(), Integration.id.asc())
        )
        if target_integration_ids is not None:
            if not target_integration_ids:
                return []
            stmt = stmt.where(Integration.id.in_(list(dict.fromkeys(target_integration_ids))))
        integrations = [(i, dp) for i, dp in (await db.execute(stmt)).all()]
        if not integrations:
            return []

        mappings = (
            await db.execute(
                select(PartnerMenuItemMapping)
                .where(
                    PartnerMenuItemMapping.tenant_id == tenant_id,
                    PartnerMenuItemMapping.menu_item_id == item.id,
                    PartnerMenuItemMapping.is_active.is_(True),
                )
                .order_by(PartnerMenuItemMapping.external_item_id.asc().nulls_last())
            )
        ).scalars().all()
        ext_item_by_int: dict[uuid.UUID, Optional[str]] = {}
        for m in mappings:
            # The app's own number comes first; a link by name only stands in when there is none.
            ext_item_by_int.setdefault(m.integration_id, m.external_item_id)

        overrides_map = {
            r.integration_id: r
            for r in (
                await db.execute(
                    select(MenuItemPartnerPrice).where(
                        MenuItemPartnerPrice.tenant_id == tenant_id,
                        MenuItemPartnerPrice.menu_item_id == item.id,
                    )
                )
            ).scalars().all()
        }
        meta = (
            await db.execute(
                select(MenuItemDisplayMetadata).where(
                    MenuItemDisplayMetadata.tenant_id == tenant_id,
                    MenuItemDisplayMetadata.menu_item_id == item.id,
                )
            )
        ).scalar_one_or_none()
        meta_image_url = meta.image_url if meta is not None else None
        meta_is_popular = bool(meta.is_popular) if meta is not None else False
        meta_modifiers = list(meta.modifiers_json or []) if meta is not None else []

        created: list[OutboundSyncEvent] = []
        now = _utcnow()
        for integ, dp in integrations:
            ov = overrides_map.get(integ.id)
            # When base price changes, do NOT overwrite a partner with a locked custom override.
            if respect_locked_overrides and ov is not None and ov.is_override_locked:
                continue

            is_mapped = integ.id in ext_item_by_int
            if not is_mapped and skip_integrations_without_mapping:
                continue

            status_val = "PENDING" if is_mapped else "UNMAPPED"
            idem_key = f"s6:{entity_type}:{item.id}:{integ.id}:v{version}:{uuid.uuid4().hex[:8]}"
            payload = (
                build_catalog_item_outbound_payload(
                    tenant_id=tenant_id,
                    idempotency_key=idem_key,
                    item=item,
                    external_item_id=ext_item_by_int.get(integ.id),
                    branch_ids=[branch_id] if branch_id else [],
                    override_price=ov.override_price if ov is not None else None,
                    is_partner_available=bool(ov.is_available) if ov is not None else True,
                    sync_version=version,
                    image_url=meta_image_url,
                    is_popular=meta_is_popular,
                    modifiers=meta_modifiers,
                )
                if is_mapped
                else {}
            )
            ev_id = uuid.uuid4()
            if is_mapped:
                # Global lock order: advisory family lock -> event -> circuit breaker -> sync state
                await self._acquire_family_lock(
                    db,
                    tenant_id=tenant_id,
                    integration_id=integ.id,
                    entity_id=item.id,
                    entity_type=entity_type,
                )
            ev = OutboundSyncEvent(
                id=ev_id,
                tenant_id=tenant_id,
                branch_id=branch_id,
                integration_id=integ.id,
                source_code=dp.code,
                entity_type=entity_type,
                entity_id=item.id,
                operation=operation,
                catalog_version=version,
                idempotency_key=idem_key,
                correlation_id=corr,
                payload=payload,
                sync_status=status_val,
                attempt_count=0,
                max_attempts=settings.OUTBOUND_SYNC_MAX_ATTEMPTS,
                next_attempt_at=now,
                last_error_code=None if is_mapped else "UNMAPPED_ITEM",
                last_error_message=(
                    None if is_mapped else "الصنف غير مربوط في Catalog Mapping لهذا الشريك."
                ),
                created_by_user_id=actor_user_id,
                created_at=now,
                updated_at=now,
            )
            db.add(ev)
            await db.flush()
            if is_mapped:
                await self._supersede_older_queued(
                    db,
                    tenant_id=tenant_id,
                    integration_id=integ.id,
                    entity_type=entity_type,
                    entity_id=item.id,
                    new_version=version,
                    new_event_id=ev_id,
                )
            await self._upsert_sync_state(
                db,
                tenant_id=tenant_id,
                integration_id=integ.id,
                entity_type=entity_type,
                entity_id=item.id,
                sync_status=status_val,
                local_version=version,
                last_event_id=ev_id,
                clear_error=is_mapped,
                error_code=None if is_mapped else "UNMAPPED_ITEM",
                error_message=None if is_mapped else "الصنف غير مربوط في Catalog Mapping لهذا الشريك.",
            )
            if ov is not None:
                ov.sync_status = status_val
            created.append(ev)

        await db.flush()
        return created

    async def enqueue_promotion_sync(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: Optional[uuid.UUID],
        promo: Promotion,
        item_ids: list[uuid.UUID],
        integration_ids: list[uuid.UUID],
        action: str = "UPSERT",
        correlation_id: Optional[str] = None,
    ) -> list[OutboundSyncEvent]:
        """Enqueues targeted promotion sync events inside caller's DB transaction (NEVER commits)."""
        if not integration_ids:
            return []
        corr = correlation_id or f"promo-{uuid.uuid4().hex[:16]}"
        op = "PROMOTION_EXPIRE" if action == "EXPIRE" else "PROMOTION_UPSERT"
        rows = (
            await db.execute(
                select(Integration, DeliveryPartner)
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(
                    Integration.tenant_id == tenant_id,
                    Integration.id.in_(list(dict.fromkeys(integration_ids))),
                )
            )
        ).all()
        now = _utcnow()
        created: list[OutboundSyncEvent] = []
        for integ, dp in rows:
            idem_key = f"s6:PROMOTION:{promo.id}:{integ.id}:v{promo.version}:{uuid.uuid4().hex[:8]}"
            payload = build_promotion_outbound_payload(
                tenant_id=tenant_id,
                idempotency_key=idem_key,
                promo=promo,
                item_ids=item_ids,
                action=action,
            )
            ev_id = uuid.uuid4()
            await self._acquire_family_lock(
                db,
                tenant_id=tenant_id,
                integration_id=integ.id,
                entity_id=promo.id,
                entity_type="PROMOTION",
            )
            ev = OutboundSyncEvent(
                id=ev_id,
                tenant_id=tenant_id,
                branch_id=None,
                integration_id=integ.id,
                source_code=dp.code,
                entity_type="PROMOTION",
                entity_id=promo.id,
                operation=op,
                catalog_version=promo.version,
                idempotency_key=idem_key,
                correlation_id=corr,
                payload=payload,
                sync_status="PENDING",
                attempt_count=0,
                max_attempts=settings.OUTBOUND_SYNC_MAX_ATTEMPTS,
                next_attempt_at=now,
                created_by_user_id=actor_user_id,
                created_at=now,
                updated_at=now,
            )
            db.add(ev)
            await db.flush()
            await self._supersede_older_queued(
                db,
                tenant_id=tenant_id,
                integration_id=integ.id,
                entity_type="PROMOTION",
                entity_id=promo.id,
                new_version=promo.version,
                new_event_id=ev_id,
            )
            await self._upsert_sync_state(
                db,
                tenant_id=tenant_id,
                integration_id=integ.id,
                entity_type="PROMOTION",
                entity_id=promo.id,
                sync_status="PENDING",
                local_version=promo.version,
                last_event_id=ev_id,
                clear_error=True,
            )
            created.append(ev)
        await db.flush()
        return created

    async def enqueue_order_status_sync(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
        actor_user_id: Optional[uuid.UUID],
        source_id: uuid.UUID,
        source_code: str,
        ordura_order_id: uuid.UUID,
        external_order_id: str,
        operational_status: str,
        version: int,
        reason: Optional[str],
        occurred_at: datetime,
        correlation_id: Optional[str] = None,
    ) -> Optional[OutboundSyncEvent]:
        """
        Durable Transactional Outbox enqueue for Cashier `ORDER_STATUS_UPDATE` (`Migration 013`).
        Participates in the CALLER's active DB transaction (NEVER commits, ZERO HTTP inside DB tx).
        """
        if self._registry.get(source_code) is None:
            return None
        integ = (
            await db.execute(
                select(Integration).where(
                    Integration.tenant_id == tenant_id,
                    Integration.source_id == source_id,
                    Integration.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if integ is None:
            return None

        # Global lock order: advisory family lock -> event -> circuit breaker -> sync state
        await self._acquire_family_lock(
            db,
            tenant_id=tenant_id,
            integration_id=integ.id,
            entity_id=ordura_order_id,
            entity_type="ORDER_STATUS",
        )
        now = _utcnow()
        corr = correlation_id or f"ordops-{ordura_order_id.hex[:8]}-v{version}"
        idem_key = f"ordura-order-ops-{ordura_order_id}-v{version}-{operational_status}"
        existing = (
            await db.execute(
                select(OutboundSyncEvent).where(
                    OutboundSyncEvent.tenant_id == tenant_id,
                    OutboundSyncEvent.integration_id == integ.id,
                    OutboundSyncEvent.idempotency_key == idem_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        payload = build_order_status_outbound_payload(
            idempotency_key=idem_key,
            external_order_id=external_order_id,
            ordura_order_id=ordura_order_id,
            operational_status=operational_status,
            version=version,
            reason=reason,
            occurred_at=occurred_at,
        )
        ev_id = uuid.uuid4()
        ev = OutboundSyncEvent(
            id=ev_id,
            tenant_id=tenant_id,
            branch_id=branch_id,
            integration_id=integ.id,
            source_code=source_code,
            entity_type="ORDER_STATUS",
            entity_id=ordura_order_id,
            operation="ORDER_STATUS_UPDATE",
            catalog_version=version,
            idempotency_key=idem_key,
            correlation_id=corr,
            payload=payload,
            sync_status="PENDING",
            attempt_count=0,
            max_attempts=settings.OUTBOUND_SYNC_MAX_ATTEMPTS,
            next_attempt_at=now,
            created_by_user_id=actor_user_id,
            created_at=now,
            updated_at=now,
        )
        db.add(ev)
        await db.flush()
        await self._supersede_older_queued(
            db,
            tenant_id=tenant_id,
            integration_id=integ.id,
            entity_type="ORDER_STATUS",
            entity_id=ordura_order_id,
            new_version=version,
            new_event_id=ev_id,
        )
        await self._upsert_sync_state(
            db,
            tenant_id=tenant_id,
            integration_id=integ.id,
            entity_type="ORDER_STATUS",
            entity_id=ordura_order_id,
            sync_status="PENDING",
            local_version=version,
            last_event_id=ev_id,
            clear_error=True,
        )
        await db.flush()
        return ev

    # --- Worker Claim / Lease / CB / Outcome Persistence (`ordura_worker_queue`) ---
    async def claim_next_due_event(
        self,
        db: AsyncSession,
        *,
        worker_id: str,
        lease_seconds: int = 60,
        now: Optional[datetime] = None,
    ) -> Optional[OutboundSyncEvent]:
        """
        Atomically claims ONE due event via non-blocking advisory family lock +
        single-row `FOR UPDATE SKIP LOCKED`, including crash recovery for expired
        `PROCESSING` leases and expired `HALF_OPEN` Circuit Breaker probes.

        Global lock order (identical across enqueue / claim / outcome to prevent deadlocks):
          1. Advisory family lock (`pg_try_advisory_xact_lock`)
          2. Single `outbound_sync_events` row (`FOR UPDATE SKIP LOCKED`)
          3. `partner_circuit_breakers` row (`FOR UPDATE`)
          4. `partner_sync_states` row (`FOR UPDATE`)

        Starvation protection:
          - Advances due events belonging to `OPEN` breakers (`open_until > ts`) out of the
            immediate claim window so healthy partners/items are never blocked behind an outage.
          - SQL-filters out families with an active non-expired `PROCESSING` lease so bursts on
            one busy item cannot starve unrelated items or orders behind a fixed `LIMIT`.
        """
        ts = now or _utcnow()

        # Defer due queued events for integrations whose Circuit Breaker is actively OPEN.
        open_breakers = (
            await db.execute(
                select(
                    PartnerCircuitBreaker.tenant_id,
                    PartnerCircuitBreaker.integration_id,
                    PartnerCircuitBreaker.open_until,
                ).where(
                    PartnerCircuitBreaker.state == "OPEN",
                    PartnerCircuitBreaker.open_until.is_not(None),
                    PartnerCircuitBreaker.open_until > ts,
                )
            )
        ).all()
        for ob_tenant, ob_integ, ob_until in open_breakers:
            await db.execute(
                update(OutboundSyncEvent)
                .where(
                    OutboundSyncEvent.tenant_id == ob_tenant,
                    OutboundSyncEvent.integration_id == ob_integ,
                    OutboundSyncEvent.sync_status.in_(("PENDING", "RETRYING")),
                    OutboundSyncEvent.next_attempt_at <= ts,
                )
                .values(
                    sync_status="RETRYING",
                    next_attempt_at=ob_until,
                    last_error_code="CIRCUIT_OPEN",
                    last_error_message="قاطع الدائرة مفتوح مؤقتاً لهذا الشريك.",
                    locked_by=None,
                    locked_until=None,
                    updated_at=ts,
                )
            )

        # Lightweight unlocked candidate scan skipping actively in-flight families (prevents starvation)
        active_ev = OutboundSyncEvent.__table__.alias("active_ev")
        in_flight_exists = (
            select(active_ev.c.id)
            .where(
                active_ev.c.tenant_id == OutboundSyncEvent.tenant_id,
                active_ev.c.integration_id == OutboundSyncEvent.integration_id,
                active_ev.c.entity_id == OutboundSyncEvent.entity_id,
                active_ev.c.id != OutboundSyncEvent.id,
                active_ev.c.sync_status == "PROCESSING",
                active_ev.c.locked_until.is_not(None),
                active_ev.c.locked_until > ts,
                or_(
                    active_ev.c.entity_type == OutboundSyncEvent.entity_type,
                    and_(
                        OutboundSyncEvent.entity_type.in_(ITEM_SYNC_ENTITY_TYPES),
                        active_ev.c.entity_type.in_(ITEM_SYNC_ENTITY_TYPES),
                    ),
                ),
            )
            .exists()
        )
        candidates = (
            await db.execute(
                select(
                    OutboundSyncEvent.id,
                    OutboundSyncEvent.tenant_id,
                    OutboundSyncEvent.integration_id,
                    OutboundSyncEvent.entity_id,
                    OutboundSyncEvent.entity_type,
                )
                .where(
                    or_(
                        and_(
                            OutboundSyncEvent.sync_status.in_(("PENDING", "RETRYING")),
                            OutboundSyncEvent.next_attempt_at <= ts,
                        ),
                        and_(
                            OutboundSyncEvent.sync_status == "PROCESSING",
                            OutboundSyncEvent.locked_until.is_not(None),
                            OutboundSyncEvent.locked_until <= ts,
                        ),
                    ),
                    ~in_flight_exists,
                )
                .order_by(
                    OutboundSyncEvent.next_attempt_at.asc(),
                    OutboundSyncEvent.created_at.asc(),
                    OutboundSyncEvent.catalog_version.asc(),
                )
                .limit(50)
            )
        ).all()

        for cand_id, cand_tenant, cand_integ, cand_entity, cand_type in candidates:
            # 1. Advisory lock FIRST (non-blocking — zero deadlocks, zero stalls!)
            if not await self._try_acquire_family_lock(
                db,
                tenant_id=cand_tenant,
                integration_id=cand_integ,
                entity_id=cand_entity,
                entity_type=cand_type,
            ):
                continue

            # 2. Single Outbox row lock
            ev = (
                await db.execute(
                    select(OutboundSyncEvent)
                    .where(
                        OutboundSyncEvent.id == cand_id,
                        or_(
                            and_(
                                OutboundSyncEvent.sync_status.in_(("PENDING", "RETRYING")),
                                OutboundSyncEvent.next_attempt_at <= ts,
                            ),
                            and_(
                                OutboundSyncEvent.sync_status == "PROCESSING",
                                OutboundSyncEvent.locked_until.is_not(None),
                                OutboundSyncEvent.locked_until <= ts,
                            ),
                        ),
                    )
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if ev is None:
                continue

            family = entity_version_family(ev.entity_type)
            max_confirmed, max_newer_event = await self._get_family_version_high_water(
                db,
                tenant_id=ev.tenant_id,
                integration_id=ev.integration_id,
                entity_id=ev.entity_id,
                entity_type=ev.entity_type,
                exclude_event_id=ev.id,
            )
            stale_against = (
                max_confirmed
                if (max_confirmed is not None and ev.catalog_version < max_confirmed)
                else (
                    max_newer_event
                    if (max_newer_event is not None and ev.catalog_version < max_newer_event)
                    else None
                )
            )
            if stale_against is not None:
                ev.sync_status = "SUPERSEDED"
                ev.last_error_code = "STALE_VERSION"
                ev.last_error_message = (
                    f"تم تجاوز النسخة القديمة ({ev.catalog_version} < {stale_against})."
                )
                ev.locked_by = None
                ev.locked_until = None
                ev.updated_at = ts
                await db.flush()
                continue

            # Re-verify under family lock that no other version started PROCESSING concurrently
            active_in_flight = (
                await db.execute(
                    select(OutboundSyncEvent.id)
                    .where(
                        OutboundSyncEvent.tenant_id == ev.tenant_id,
                        OutboundSyncEvent.integration_id == ev.integration_id,
                        OutboundSyncEvent.entity_id == ev.entity_id,
                        OutboundSyncEvent.entity_type.in_(family),
                        OutboundSyncEvent.id != ev.id,
                        OutboundSyncEvent.sync_status == "PROCESSING",
                        OutboundSyncEvent.locked_until.is_not(None),
                        OutboundSyncEvent.locked_until > ts,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if active_in_flight is not None:
                continue

            # An event whose worker died on every allowed attempt stops here instead of looping.
            if ev.sync_status == "PROCESSING" and ev.attempt_count >= ev.max_attempts:
                ev.sync_status = "FAILED"
                ev.last_error_code = "LEASE_EXPIRED_MAX_ATTEMPTS"
                ev.last_error_message = "توقف الإرسال قبل اكتماله في كل المحاولات المسموحة."
                ev.locked_by = None
                ev.locked_until = None
                ev.updated_at = ts
                await self._upsert_sync_state(
                    db,
                    tenant_id=ev.tenant_id,
                    integration_id=ev.integration_id,
                    entity_type=ev.entity_type,
                    entity_id=ev.entity_id,
                    sync_status="FAILED",
                    local_version=ev.catalog_version,
                    last_event_id=ev.id,
                    error_code=ev.last_error_code,
                    error_message=ev.last_error_message,
                )
                await db.flush()
                continue

            # 3. Circuit Breaker lock BEFORE PartnerSyncState (matches apply_dispatch_outcome!)
            cb = (
                await db.execute(
                    select(PartnerCircuitBreaker)
                    .where(
                        PartnerCircuitBreaker.tenant_id == ev.tenant_id,
                        PartnerCircuitBreaker.integration_id == ev.integration_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cb is None:
                cb = PartnerCircuitBreaker(
                    tenant_id=ev.tenant_id,
                    integration_id=ev.integration_id,
                    state="CLOSED",
                    consecutive_failures=0,
                    failure_threshold=settings.OUTBOUND_SYNC_CB_FAILURE_THRESHOLD,
                    recovery_timeout_seconds=settings.OUTBOUND_SYNC_CB_RECOVERY_SECONDS,
                    half_open_probe_in_flight=False,
                    updated_at=ts,
                )
                db.add(cb)
                await db.flush()

            if cb.state == "OPEN":
                if cb.open_until is not None and ts < cb.open_until:
                    ev.sync_status = "RETRYING"
                    ev.next_attempt_at = cb.open_until
                    ev.last_error_code = "CIRCUIT_OPEN"
                    ev.last_error_message = "قاطع الدائرة مفتوح مؤقتاً لهذا الشريك."
                    ev.locked_by = None
                    ev.locked_until = None
                    ev.updated_at = ts
                    await db.flush()
                    continue
                cb.state = "HALF_OPEN"
                cb.half_open_probe_in_flight = True
                cb.updated_at = ts
            elif cb.state == "HALF_OPEN" and cb.half_open_probe_in_flight:
                # Crash recovery: reclaim probe if no live non-expired lease exists for this integration
                live_probe_exists = (
                    await db.execute(
                        select(OutboundSyncEvent.id)
                        .where(
                            OutboundSyncEvent.tenant_id == ev.tenant_id,
                            OutboundSyncEvent.integration_id == ev.integration_id,
                            OutboundSyncEvent.id != ev.id,
                            OutboundSyncEvent.sync_status == "PROCESSING",
                            OutboundSyncEvent.locked_until.is_not(None),
                            OutboundSyncEvent.locked_until > ts,
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if live_probe_exists is not None:
                    ev.next_attempt_at = ts + timedelta(seconds=2)
                    ev.updated_at = ts
                    await db.flush()
                    continue
                cb.half_open_probe_in_flight = True
                cb.updated_at = ts

            # 4. PartnerSyncState lock LAST
            state = (
                await db.execute(
                    select(PartnerSyncState)
                    .where(
                        PartnerSyncState.tenant_id == ev.tenant_id,
                        PartnerSyncState.integration_id == ev.integration_id,
                        PartnerSyncState.entity_type == ev.entity_type,
                        PartnerSyncState.entity_id == ev.entity_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()

            ev.sync_status = "PROCESSING"
            ev.attempt_count += 1
            ev.locked_by = worker_id
            ev.locked_until = ts + timedelta(seconds=lease_seconds)
            ev.updated_at = ts
            if (
                state is not None
                and state.last_event_id == ev.id
                and should_overwrite_sync_state(
                    existing_local_version=int(state.local_version),
                    existing_confirmed_version=state.partner_confirmed_version,
                    existing_status=state.sync_status,
                    incoming_version=int(ev.catalog_version),
                    incoming_status="PROCESSING",
                )
            ):
                state.sync_status = "PROCESSING"
                state.updated_at = ts
            await db.flush()
            return ev

        return None

    async def apply_dispatch_outcome(
        self,
        db: AsyncSession,
        *,
        event_id: uuid.UUID,
        result: OutboundDispatchResult,
        worker_id: str,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 120.0,
        now: Optional[datetime] = None,
    ) -> Optional[OutboundSyncEvent]:
        """Persists partner dispatch result, Circuit Breaker state, and entity sync status with strict fencing."""
        ts = now or _utcnow()
        # Unlocked metadata lookup so we strictly follow global lock order:
        # 1. advisory family lock -> 2. event row -> 3. circuit breaker -> 4. sync state
        meta_row = (
            await db.execute(
                select(
                    OutboundSyncEvent.tenant_id,
                    OutboundSyncEvent.integration_id,
                    OutboundSyncEvent.entity_id,
                    OutboundSyncEvent.entity_type,
                ).where(OutboundSyncEvent.id == event_id)
            )
        ).one_or_none()
        if meta_row is None:
            return None
        m_tenant, m_integ, m_entity, m_type = meta_row
        await self._acquire_family_lock(
            db,
            tenant_id=m_tenant,
            integration_id=m_integ,
            entity_id=m_entity,
            entity_type=m_type,
        )
        ev = (
            await db.execute(
                select(OutboundSyncEvent)
                .where(OutboundSyncEvent.id == event_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if ev is None:
            return None
        # Fence against stale worker reclaiming after lease expiry or already-superseded events.
        if ev.locked_by not in (None, worker_id) or ev.sync_status != "PROCESSING":
            return ev

        max_confirmed, max_newer_event = await self._get_family_version_high_water(
            db,
            tenant_id=ev.tenant_id,
            integration_id=ev.integration_id,
            entity_id=ev.entity_id,
            entity_type=ev.entity_type,
            exclude_event_id=ev.id,
        )
        cb = (
            await db.execute(
                select(PartnerCircuitBreaker)
                .where(
                    PartnerCircuitBreaker.tenant_id == ev.tenant_id,
                    PartnerCircuitBreaker.integration_id == ev.integration_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()

        ev.last_http_status = result.http_status
        ev.locked_by = None
        ev.locked_until = None
        ev.updated_at = ts

        superseded_by_newer = (
            (max_confirmed is not None and ev.catalog_version < max_confirmed)
            or (max_newer_event is not None and ev.catalog_version < max_newer_event)
        )
        if superseded_by_newer:
            higher = max(v for v in (max_confirmed, max_newer_event) if v is not None)
            ev.sync_status = "SUPERSEDED"
            if result.ok and result.ack_outcome:
                ev.partner_ack_outcome = result.ack_outcome
            ev.last_error_code = "STALE_VERSION"
            ev.last_error_message = (
                f"تم تجاهل استجابة متأخرة لإصدار أقدم ({ev.catalog_version} < {higher}) لحماية الحالة الأحدث."
            )
            # NEVER touch `partner_sync_states` or regress versions!
            await db.flush()
            return ev

        if result.ok:
            if result.ack_outcome == "STALE_VERSION_IGNORED":
                ev.sync_status = "SUPERSEDED"
                ev.partner_ack_outcome = "STALE_VERSION_IGNORED"
                ev.last_error_code = "STALE_VERSION"
                ev.last_error_message = "تجاهل الشريك التحديث لوجود نسخة أحدث لديه."
                target_state = "SUPERSEDED"
                confirmed_ver = None
                synced_at = None
            else:
                ev.sync_status = "SYNCED"
                ev.partner_ack_outcome = result.ack_outcome or "APPLIED"
                ev.synced_at = ts
                ev.last_error_code = None
                ev.last_error_message = None
                target_state = "SYNCED"
                confirmed_ver = ev.catalog_version
                synced_at = ts
            await self._upsert_sync_state(
                db,
                tenant_id=ev.tenant_id,
                integration_id=ev.integration_id,
                entity_type=ev.entity_type,
                entity_id=ev.entity_id,
                sync_status=target_state,
                local_version=ev.catalog_version,
                last_event_id=ev.id,
                clear_error=result.ack_outcome != "STALE_VERSION_IGNORED",
                partner_confirmed_version=confirmed_ver,
                synced_at=synced_at,
                http_status=result.http_status,
            )
        else:
            ev.last_error_code = result.error_code
            ev.last_error_message = sanitize_sync_error(result.error_message)
            can_retry = result.retryable and ev.attempt_count < ev.max_attempts
            if can_retry:
                delay = compute_retry_backoff_seconds(
                    ev.attempt_count,
                    base_seconds=base_backoff_seconds,
                    max_seconds=max_backoff_seconds,
                    retry_after_seconds=result.retry_after_seconds,
                )
                ev.sync_status = "RETRYING"
                ev.next_attempt_at = ts + timedelta(seconds=delay)
                target_state = "RETRYING"
            else:
                ev.sync_status = "FAILED"
                target_state = "FAILED"
            await self._upsert_sync_state(
                db,
                tenant_id=ev.tenant_id,
                integration_id=ev.integration_id,
                entity_type=ev.entity_type,
                entity_id=ev.entity_id,
                sync_status=target_state,
                local_version=ev.catalog_version,
                last_event_id=ev.id,
                error_code=ev.last_error_code,
                error_message=ev.last_error_message,
                http_status=ev.last_http_status,
            )

        if cb is not None:
            new_state, new_fails, opened_at, open_until, probe_flag = evaluate_circuit_breaker_transition(
                current_state=cb.state,
                consecutive_failures=cb.consecutive_failures,
                failure_threshold=cb.failure_threshold,
                recovery_timeout_seconds=cb.recovery_timeout_seconds,
                succeeded=result.ok,
                retryable_failure=(not result.ok and result.retryable),
                now=ts,
            )
            cb.state = new_state
            cb.consecutive_failures = new_fails
            cb.half_open_probe_in_flight = probe_flag
            if result.ok:
                cb.opened_at = None
                cb.open_until = None
                cb.last_success_at = ts
                cb.last_error_code = None
            elif result.retryable:
                cb.last_failure_at = ts
                cb.last_error_code = result.error_code
                if new_state == "OPEN":
                    cb.opened_at = opened_at
                    cb.open_until = open_until
            cb.updated_at = ts

        await db.flush()
        return ev

    # --- API Query, Retry, Resync & Reconciliation (`ordura_app` single-tenant RLS) ---
    async def list_events(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        integration_id: Optional[uuid.UUID] = None,
        entity_id: Optional[uuid.UUID] = None,
        sync_status: Optional[str] = None,
        entity_type: Optional[str] = None,
        order_branch_ids: Optional[Collection[uuid.UUID]] = None,
        limit: int = 50,
    ) -> list[OutboundSyncEventDTO]:
        """`order_branch_ids` limits order-status rows to these branches; catalog rows belong to all of them."""
        stmt = select(OutboundSyncEvent).where(OutboundSyncEvent.tenant_id == tenant_id)
        if integration_id:
            stmt = stmt.where(OutboundSyncEvent.integration_id == integration_id)
        if entity_id:
            stmt = stmt.where(OutboundSyncEvent.entity_id == entity_id)
        if sync_status:
            stmt = stmt.where(OutboundSyncEvent.sync_status == sync_status)
        if entity_type:
            stmt = stmt.where(OutboundSyncEvent.entity_type == entity_type)
        if order_branch_ids is not None:
            stmt = stmt.where(or_(
                OutboundSyncEvent.entity_type != "ORDER_STATUS",
                OutboundSyncEvent.branch_id.in_(list(order_branch_ids)),
            ))
        stmt = stmt.order_by(OutboundSyncEvent.created_at.desc()).limit(max(1, min(200, limit)))
        rows = (await db.execute(stmt)).scalars().all()
        return [OutboundSyncEventDTO.model_validate(r) for r in rows]

    async def list_states(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        integration_id: Optional[uuid.UUID] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[uuid.UUID] = None,
        order_branch_ids: Optional[Collection[uuid.UUID]] = None,
    ) -> list[PartnerSyncStateDTO]:
        stmt = (
            select(PartnerSyncState, DeliveryPartner)
            .join(Integration, and_(Integration.id == PartnerSyncState.integration_id, Integration.tenant_id == tenant_id))
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .where(PartnerSyncState.tenant_id == tenant_id)
            .order_by(PartnerSyncState.updated_at.desc())
        )
        if integration_id:
            stmt = stmt.where(PartnerSyncState.integration_id == integration_id)
        if entity_type:
            stmt = stmt.where(PartnerSyncState.entity_type == entity_type)
        if entity_id:
            stmt = stmt.where(PartnerSyncState.entity_id == entity_id)
        if order_branch_ids is not None:
            stmt = stmt.where(or_(
                PartnerSyncState.entity_type != "ORDER_STATUS",
                PartnerSyncState.entity_id.in_(select(Order.id).where(
                    Order.tenant_id == tenant_id, Order.branch_id.in_(list(order_branch_ids)))),
            ))
        rows = (await db.execute(stmt)).all()
        return [
            PartnerSyncStateDTO(
                id=s.id,
                integration_id=s.integration_id,
                source_code=dp.code,
                source_name=dp.name,
                entity_type=s.entity_type,  # type: ignore[arg-type]
                entity_id=s.entity_id,
                sync_status=s.sync_status,  # type: ignore[arg-type]
                local_version=s.local_version,
                partner_confirmed_version=s.partner_confirmed_version,
                last_event_id=s.last_event_id,
                last_synced_at=s.last_synced_at,
                last_error_at=s.last_error_at,
                last_http_status=s.last_http_status,
                last_error_code=s.last_error_code,
                last_error_message=s.last_error_message,
                updated_at=s.updated_at,
            )
            for s, dp in rows
        ]

    async def list_circuit_breakers(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
    ) -> list[PartnerCircuitBreakerDTO]:
        rows = (
            await db.execute(
                select(PartnerCircuitBreaker, DeliveryPartner)
                .join(
                    Integration,
                    and_(
                        Integration.id == PartnerCircuitBreaker.integration_id,
                        Integration.tenant_id == tenant_id,
                    ),
                )
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(PartnerCircuitBreaker.tenant_id == tenant_id)
                .order_by(DeliveryPartner.name.asc())
            )
        ).all()
        return [
            PartnerCircuitBreakerDTO(
                id=cb.id,
                integration_id=cb.integration_id,
                source_code=dp.code,
                source_name=dp.name,
                state=cb.state,  # type: ignore[arg-type]
                consecutive_failures=cb.consecutive_failures,
                failure_threshold=cb.failure_threshold,
                recovery_timeout_seconds=cb.recovery_timeout_seconds,
                opened_at=cb.opened_at,
                open_until=cb.open_until,
                half_open_probe_in_flight=cb.half_open_probe_in_flight,
                last_failure_at=cb.last_failure_at,
                last_success_at=cb.last_success_at,
                last_error_code=cb.last_error_code,
                updated_at=cb.updated_at,
            )
            for cb, dp in rows
        ]

    async def get_event_for_permission_check(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, event_id: uuid.UUID
    ) -> OutboundSyncEvent:
        ev = (
            await db.execute(
                select(OutboundSyncEvent).where(
                    OutboundSyncEvent.tenant_id == tenant_id,
                    OutboundSyncEvent.id == event_id,
                )
            )
        ).scalar_one_or_none()
        if ev is None:
            raise OutboundSyncNotFoundError("Outbound sync event not found.")
        return ev

    async def retry_event(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        event_id: uuid.UUID,
    ) -> OutboundSyncEventDTO:
        # Global lock order: the family lock comes before the event row, so look the family up first.
        family_row = (
            await db.execute(
                select(
                    OutboundSyncEvent.integration_id, OutboundSyncEvent.entity_id, OutboundSyncEvent.entity_type
                ).where(OutboundSyncEvent.tenant_id == tenant_id, OutboundSyncEvent.id == event_id)
            )
        ).one_or_none()
        if family_row is None:
            raise OutboundSyncNotFoundError("Outbound sync event not found.")
        await self._acquire_family_lock(
            db,
            tenant_id=tenant_id,
            integration_id=family_row.integration_id,
            entity_id=family_row.entity_id,
            entity_type=family_row.entity_type,
        )
        ev = (
            await db.execute(
                select(OutboundSyncEvent)
                .where(OutboundSyncEvent.tenant_id == tenant_id, OutboundSyncEvent.id == event_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        if ev.sync_status not in ("FAILED", "RETRYING"):
            raise OutboundSyncConflictError(
                f"Only FAILED or RETRYING events can be retried (current={ev.sync_status})."
            )
        max_confirmed, max_newer_event = await self._get_family_version_high_water(
            db,
            tenant_id=tenant_id,
            integration_id=ev.integration_id,
            entity_id=ev.entity_id,
            entity_type=ev.entity_type,
            exclude_event_id=ev.id,
        )
        if (max_confirmed is not None and ev.catalog_version < max_confirmed) or (
            max_newer_event is not None and ev.catalog_version < max_newer_event
        ):
            raise OutboundSyncConflictError(
                "Cannot manually retry a stale event when a newer version already exists for this partner."
            )
        now = _utcnow()
        ev.sync_status = "PENDING"
        ev.attempt_count = 0
        ev.next_attempt_at = now
        ev.locked_by = None
        ev.locked_until = None
        ev.last_error_code = None
        ev.last_error_message = None
        ev.updated_at = now
        # Reset OPEN breaker to HALF_OPEN only when expired, or allow immediate retry cleanly
        await self._upsert_sync_state(
            db,
            tenant_id=tenant_id,
            integration_id=ev.integration_id,
            entity_type=ev.entity_type,
            entity_id=ev.entity_id,
            sync_status="PENDING",
            local_version=ev.catalog_version,
            last_event_id=ev.id,
            clear_error=True,
        )
        if ev.entity_type != "ORDER_STATUS":
            db.add(
                CatalogAuditEvent(
                    tenant_id=tenant_id,
                    entity_type="PARTNER_PRICE" if ev.entity_type == "PARTNER_PRICE" else (
                        "PROMOTION" if ev.entity_type == "PROMOTION" else (
                            "AVAILABILITY" if ev.entity_type == "AVAILABILITY" else "MENU_ITEM"
                        )
                    ),
                    entity_id=ev.entity_id,
                    action="OUTBOUND_SYNC_MANUAL_RETRY",
                    actor_user_id=actor_user_id,
                    before_snapshot={"event_id": str(ev.id), "previous_status": "FAILED/RETRYING"},
                    after_snapshot={"event_id": str(ev.id), "sync_status": "PENDING"},
                )
            )
        await db.flush()
        return OutboundSyncEventDTO.model_validate(ev)

    async def resync_item(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        menu_item_id: uuid.UUID,
        integration_ids: Optional[list[uuid.UUID]] = None,
    ) -> tuple[list[OutboundSyncEventDTO], int, int]:
        item = (
            await db.execute(
                select(MenuItem)
                .where(MenuItem.tenant_id == tenant_id, MenuItem.id == menu_item_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if item is None:
            raise OutboundSyncNotFoundError("Menu item not found.")
        item.catalog_version += 1
        await db.flush()
        events = await self.enqueue_item_sync(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            item=item,
            operation="ITEM_UPSERT",
            entity_type="MENU_ITEM",
            target_integration_ids=integration_ids,
            respect_locked_overrides=False,
        )
        enqueued = sum(1 for e in events if e.sync_status == "PENDING")
        unmapped = sum(1 for e in events if e.sync_status == "UNMAPPED")
        return [OutboundSyncEventDTO.model_validate(e) for e in events], enqueued, unmapped

    async def run_reconciliation(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        integration_id: Optional[uuid.UUID] = None,
        endpoint_overrides: Optional[dict[str, PartnerEndpointConfig]] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> list[ReconciliationRunDTO]:
        stmt = (
            select(Integration, DeliveryPartner)
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .where(Integration.tenant_id == tenant_id, Integration.is_active.is_(True))
        )
        if integration_id:
            stmt = stmt.where(Integration.id == integration_id)
        pairs = [(i, dp) for i, dp in (await db.execute(stmt)).all()]
        if not pairs:
            raise OutboundSyncNotFoundError("No active partner integrations found.")

        local_items = (
            await db.execute(select(MenuItem).where(MenuItem.tenant_id == tenant_id))
        ).scalars().all()
        mappings = (
            await db.execute(
                select(PartnerMenuItemMapping).where(
                    PartnerMenuItemMapping.tenant_id == tenant_id,
                    PartnerMenuItemMapping.is_active.is_(True),
                )
            )
        ).scalars().all()
        mapped_by_int: dict[uuid.UUID, set[uuid.UUID]] = {}
        for m in mappings:
            mapped_by_int.setdefault(m.integration_id, set()).add(m.menu_item_id)

        overrides_rows = (
            await db.execute(
                select(MenuItemPartnerPrice).where(MenuItemPartnerPrice.tenant_id == tenant_id)
            )
        ).scalars().all()
        overrides_by_int_item: dict[tuple[uuid.UUID, uuid.UUID], MenuItemPartnerPrice] = {
            (r.integration_id, r.menu_item_id): r for r in overrides_rows
        }
        meta_rows = (
            await db.execute(
                select(MenuItemDisplayMetadata).where(MenuItemDisplayMetadata.tenant_id == tenant_id)
            )
        ).scalars().all()
        meta_by_item: dict[uuid.UUID, MenuItemDisplayMetadata] = {
            m.menu_item_id: m for m in meta_rows
        }

        local_promos = (
            await db.execute(select(Promotion).where(Promotion.tenant_id == tenant_id))
        ).scalars().all()
        promo_ints = (
            await db.execute(select(PromotionIntegration).where(PromotionIntegration.tenant_id == tenant_id))
        ).scalars().all()
        promo_by_int: dict[uuid.UUID, set[uuid.UUID]] = {}
        for pi in promo_ints:
            promo_by_int.setdefault(pi.integration_id, set()).add(pi.promotion_id)

        # Each app is compared with the last version ORDURA prepared for it. `catalog_version` also
        # rises when an update goes to one app only, and that does not make the others outdated.
        sent_version: dict[tuple[uuid.UUID, uuid.UUID], int] = {}
        for s_integ, s_entity, s_version in (
            await db.execute(
                select(
                    PartnerSyncState.integration_id,
                    PartnerSyncState.entity_id,
                    func.max(PartnerSyncState.local_version),
                )
                .where(
                    PartnerSyncState.tenant_id == tenant_id,
                    PartnerSyncState.entity_type.in_(ITEM_SYNC_ENTITY_TYPES),
                )
                .group_by(PartnerSyncState.integration_id, PartnerSyncState.entity_id)
            )
        ).all():
            sent_version[(s_integ, s_entity)] = int(s_version)
        items_ahead: dict[uuid.UUID, int] = {}
        promos_ahead: dict[uuid.UUID, int] = {}

        results: list[ReconciliationRunDTO] = []
        for integ, dp in pairs:
            adapter = self._registry.get(dp.code)
            if adapter is None:
                continue
            cfg = self._registry.resolve_endpoint(
                dp.code,
                overrides=endpoint_overrides,
                timeout_seconds=settings.OUTBOUND_SYNC_TIMEOUT_SECONDS,
            )
            rec = await adapter.fetch_reconcile_digest(
                cfg=cfg, tenant_id=str(tenant_id), client=http_client
            )
            if not rec.ok:
                run = PartnerSyncReconciliationRun(
                    tenant_id=tenant_id,
                    integration_id=integ.id,
                    triggered_by_user_id=actor_user_id,
                    status="FAILED",
                    checked_items_count=0,
                    drifted_items_count=0,
                    checked_promotions_count=0,
                    drifted_promotions_count=0,
                    drifts=[],
                    error_message=sanitize_sync_error(rec.error_message),
                )
                db.add(run)
                await db.flush()
                results.append(
                    ReconciliationRunDTO(
                        id=run.id,
                        integration_id=integ.id,
                        source_code=dp.code,
                        source_name=dp.name,
                        status=run.status,  # type: ignore[arg-type]
                        checked_items_count=0,
                        drifted_items_count=0,
                        checked_promotions_count=0,
                        drifted_promotions_count=0,
                        drifts=[],
                        error_message=run.error_message,
                        created_at=run.created_at,
                    )
                )
                continue

            partner_items = {str(x.get("canonicalMenuItemId")): x for x in rec.items}
            partner_promos = {str(x.get("promotionId")): x for x in rec.promotions}
            drifts: list[dict[str, Any]] = []
            chk_items = 0
            drf_items = 0
            mapped_ids = mapped_by_int.get(integ.id, set())
            for it in local_items:
                if it.id not in mapped_ids:
                    continue
                chk_items += 1
                local_ver = sent_version.get((integ.id, it.id), int(it.catalog_version))
                p_it = partner_items.get(str(it.id))
                if p_it is None:
                    drf_items += 1
                    drifts.append(
                        {
                            "entity_type": "MENU_ITEM",
                            "entity_id": str(it.id),
                            "local_version": local_ver,
                            "partner_version": None,
                            "issue": "MISSING_ON_PARTNER",
                        }
                    )
                    continue

                item_has_drift = False
                partner_ver = _as_int(p_it.get("syncVersion")) or 0
                if partner_ver > max(local_ver, int(it.catalog_version)):
                    # ORDURA went back in time (restored backup): the app would refuse every update.
                    item_has_drift = True
                    items_ahead[it.id] = max(items_ahead.get(it.id, 0), partner_ver)
                    drifts.append(
                        {
                            "entity_type": "MENU_ITEM",
                            "entity_id": str(it.id),
                            "local_version": local_ver,
                            "partner_version": partner_ver,
                            "issue": "VERSION_AHEAD",
                        }
                    )
                elif partner_ver < local_ver:
                    item_has_drift = True
                    drifts.append(
                        {
                            "entity_type": "MENU_ITEM",
                            "entity_id": str(it.id),
                            "local_version": local_ver,
                            "partner_version": partner_ver,
                            "issue": "VERSION_BEHIND",
                        }
                    )

                ov = overrides_by_int_item.get((integ.id, it.id))
                expected_base_minor = decimal_to_minor(it.base_price)
                expected_channel_minor = (
                    decimal_to_minor(ov.override_price)
                    if ov is not None and ov.override_price is not None
                    else None
                )
                expected_published = bool(it.is_active)
                expected_available = bool(
                    it.is_active and it.is_available and (bool(ov.is_available) if ov is not None else True)
                )

                if "basePriceMinor" in p_it:
                    partner_base_minor = _as_int(p_it["basePriceMinor"])
                    partner_channel_minor = _as_int(p_it.get("channelPriceMinor"))
                    # Base price changes are held back from an app with its own locked price.
                    base_is_held_back = expected_channel_minor is not None and ov.is_override_locked
                    if (
                        (partner_base_minor != expected_base_minor and not base_is_held_back)
                        or partner_channel_minor != expected_channel_minor
                    ):
                        item_has_drift = True
                        drifts.append(
                            {
                                "entity_type": "MENU_ITEM",
                                "entity_id": str(it.id),
                                "local_version": local_ver,
                                "partner_version": partner_ver,
                                "issue": "PRICE_MISMATCH",
                                "expected_base_minor": expected_base_minor,
                                "partner_base_minor": partner_base_minor,
                                "expected_channel_minor": expected_channel_minor,
                                "partner_channel_minor": partner_channel_minor,
                            }
                        )

                if "isAvailable" in p_it or "isPublished" in p_it:
                    partner_avail = (
                        bool(p_it["isAvailable"])
                        if "isAvailable" in p_it
                        else expected_available
                    )
                    partner_pub = (
                        bool(p_it["isPublished"])
                        if "isPublished" in p_it
                        else expected_published
                    )
                    if partner_avail != expected_available or partner_pub != expected_published:
                        item_has_drift = True
                        drifts.append(
                            {
                                "entity_type": "MENU_ITEM",
                                "entity_id": str(it.id),
                                "local_version": local_ver,
                                "partner_version": partner_ver,
                                "issue": "AVAILABILITY_MISMATCH",
                                "expected_available": expected_available,
                                "partner_available": partner_avail,
                                "expected_published": expected_published,
                                "partner_published": partner_pub,
                            }
                        )

                if "imageUrl" in p_it and it.id in meta_by_item:
                    expected_img = meta_by_item[it.id].image_url
                    partner_img = p_it.get("imageUrl")
                    if partner_img != expected_img:
                        item_has_drift = True
                        drifts.append(
                            {
                                "entity_type": "MENU_ITEM",
                                "entity_id": str(it.id),
                                "local_version": local_ver,
                                "partner_version": partner_ver,
                                "issue": "METADATA_MISMATCH",
                                "expected_image_url": expected_img,
                                "partner_image_url": partner_img,
                            }
                        )

                if item_has_drift:
                    drf_items += 1

            chk_promos = 0
            drf_promos = 0
            target_p_ids = promo_by_int.get(integ.id, set())
            for pr in local_promos:
                if pr.id not in target_p_ids:
                    continue
                chk_promos += 1
                p_pr = partner_promos.get(str(pr.id))
                if p_pr is None:
                    drf_promos += 1
                    drifts.append(
                        {
                            "entity_type": "PROMOTION",
                            "entity_id": str(pr.id),
                            "local_version": int(pr.version),
                            "partner_version": None,
                            "issue": "MISSING_ON_PARTNER",
                        }
                    )
                else:
                    p_ver = _as_int(p_pr.get("syncVersion")) or 0
                    promo_drifted = False
                    if p_ver > int(pr.version):
                        promo_drifted = True
                        promos_ahead[pr.id] = max(promos_ahead.get(pr.id, 0), p_ver)
                        drifts.append(
                            {
                                "entity_type": "PROMOTION",
                                "entity_id": str(pr.id),
                                "local_version": int(pr.version),
                                "partner_version": p_ver,
                                "issue": "VERSION_AHEAD",
                            }
                        )
                    if p_ver < int(pr.version):
                        promo_drifted = True
                        drifts.append(
                            {
                                "entity_type": "PROMOTION",
                                "entity_id": str(pr.id),
                                "local_version": int(pr.version),
                                "partner_version": p_ver,
                                "issue": "VERSION_BEHIND",
                            }
                        )
                    if "isActive" in p_pr and bool(p_pr["isActive"]) != bool(pr.is_active):
                        promo_drifted = True
                        drifts.append(
                            {
                                "entity_type": "PROMOTION",
                                "entity_id": str(pr.id),
                                "local_version": int(pr.version),
                                "partner_version": p_ver,
                                "issue": "PROMOTION_STATUS_MISMATCH",
                                "expected_is_active": bool(pr.is_active),
                                "partner_is_active": bool(p_pr["isActive"]),
                            }
                        )
                    if promo_drifted:
                        drf_promos += 1

            run = PartnerSyncReconciliationRun(
                tenant_id=tenant_id,
                integration_id=integ.id,
                triggered_by_user_id=actor_user_id,
                status="PARTIAL" if (drf_items + drf_promos) > 0 else "COMPLETED",
                checked_items_count=chk_items,
                drifted_items_count=drf_items,
                checked_promotions_count=chk_promos,
                drifted_promotions_count=drf_promos,
                drifts=drifts,
                error_message=None,
            )
            db.add(run)
            await db.flush()
            results.append(
                ReconciliationRunDTO(
                    id=run.id,
                    integration_id=integ.id,
                    source_code=dp.code,
                    source_name=dp.name,
                    status=run.status,  # type: ignore[arg-type]
                    checked_items_count=chk_items,
                    drifted_items_count=drf_items,
                    checked_promotions_count=chk_promos,
                    drifted_promotions_count=drf_promos,
                    drifts=drifts,
                    error_message=None,
                    created_at=run.created_at,
                )
            )

        # Catch up with an app that is ahead, so that the next update is newer than what it holds.
        # Done after the last partner call: these row locks must not be held during HTTP.
        for entity_id, version in sorted(items_ahead.items()):
            await db.execute(
                update(MenuItem)
                .where(MenuItem.tenant_id == tenant_id, MenuItem.id == entity_id)
                .values(catalog_version=func.greatest(MenuItem.catalog_version, min(version, _MAX_CAUGHT_UP_VERSION)))
                .execution_options(synchronize_session=False)
            )
        for entity_id, version in sorted(promos_ahead.items()):
            await db.execute(
                update(Promotion)
                .where(Promotion.tenant_id == tenant_id, Promotion.id == entity_id)
                .values(version=func.greatest(Promotion.version, min(version, _MAX_CAUGHT_UP_VERSION)))
                .execution_options(synchronize_session=False)
            )
        return results

    async def list_reconciliation_runs(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        limit: int = 30,
    ) -> list[ReconciliationRunDTO]:
        rows = (
            await db.execute(
                select(PartnerSyncReconciliationRun, DeliveryPartner)
                .join(
                    Integration,
                    and_(
                        Integration.id == PartnerSyncReconciliationRun.integration_id,
                        Integration.tenant_id == tenant_id,
                    ),
                )
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(PartnerSyncReconciliationRun.tenant_id == tenant_id)
                .order_by(PartnerSyncReconciliationRun.created_at.desc())
                .limit(max(1, min(100, limit)))
            )
        ).all()
        return [
            ReconciliationRunDTO(
                id=r.id,
                integration_id=r.integration_id,
                source_code=dp.code,
                source_name=dp.name,
                status=r.status,  # type: ignore[arg-type]
                checked_items_count=r.checked_items_count,
                drifted_items_count=r.drifted_items_count,
                checked_promotions_count=r.checked_promotions_count,
                drifted_promotions_count=r.drifted_promotions_count,
                drifts=list(r.drifts or []),
                error_message=r.error_message,
                created_at=r.created_at,
            )
            for r, dp in rows
        ]


default_outbound_sync_service = OutboundSyncService()
