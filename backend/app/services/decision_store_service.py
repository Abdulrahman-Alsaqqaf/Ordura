"""
ORDURA Decision Lifecycle & Feedback Cooldown Service (`Slice M2a` — `IE-AN-003`, `IE-FDB-001/002`).

Reusable tenant-isolated persistence layer consumed by M2b (`Action Feed`) and M3 (`Rules-First v1`).
Enforces:
- Deduplication by `(tenant_id, branch_id, fingerprint_key)`.
- Mandatory `dismiss_reason` when transitioning to `DISMISSED`.
- Bounded `cooldown_days` (`14..30`, default `14`) suppressing duplicate reactivation while
  `now < cooldown_until` unless `evidence_hash` changes materially.
- Append-only `decision_audit_events` row on every create, reopen, or user action.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal, Optional
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.intelligence_models import DecisionAuditEvent, DecisionItem

DEFAULT_COOLDOWN_DAYS = 14
MIN_COOLDOWN_DAYS = 14
MAX_COOLDOWN_DAYS = 30

VALID_DECISION_STATUSES: frozenset[str] = frozenset(
    {"PENDING", "REVIEWED", "ACCEPTED", "DISMISSED", "SNOOZED", "RESOLVED", "FALSE_ALARM"}
)
VALID_DISMISS_REASONS: frozenset[str] = frozenset(
    {
        "WEAK_MARGIN",
        "PARTNER_UNSUPPORTED",
        "NOT_SUITABLE",
        "ALREADY_PLANNED",
        "INSUFFICIENT_DATA",
        "OTHER",
    }
)

UpsertOutcome = Literal[
    "CREATED",
    "UPDATED",
    "REOPENED",
    "SUPPRESSED_COOLDOWN",
    "SUPPRESSED_SNOOZED",
]


class DecisionStoreError(Exception):
    """Base domain error for decision store operations."""


class DecisionValidationError(DecisionStoreError):
    """Raised on invalid status, missing dismiss reason, or out-of-bounds cooldown (`422`)."""


SETTLED_STATUSES: frozenset[str] = frozenset({"REVIEWED", "ACCEPTED", "RESOLVED", "FALSE_ALARM"})
SETTLED_QUIET_PERIOD = timedelta(hours=24)


class DecisionNotFoundError(DecisionStoreError):
    """Raised when decision item does not exist within tenant scope (`404`)."""


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class UpsertDecisionOutcome:
    item: DecisionItem
    outcome: UpsertOutcome


def evaluate_reopen_eligibility(
    *,
    current_status: str,
    existing_evidence_hash: str,
    new_evidence_hash: str,
    cooldown_until: Optional[datetime],
    snoozed_until: Optional[datetime],
    now: datetime,
    last_acted_at: Optional[datetime] = None,
) -> Literal["UPDATE", "REOPEN_EVIDENCE_CHANGED", "REOPEN_AFTER_COOLDOWN", "SUPPRESS_COOLDOWN", "SUPPRESS_SNOOZED"]:
    """
    Pure cooldown & evidence-hash gating rule (`IE-FDB-001/002`).
    """
    now_utc = _ensure_utc(now)
    evidence_changed = existing_evidence_hash != new_evidence_hash

    if current_status == "DISMISSED":
        in_cooldown = cooldown_until is not None and now_utc < _ensure_utc(cooldown_until)
        if in_cooldown and not evidence_changed:
            return "SUPPRESS_COOLDOWN"
        if evidence_changed:
            return "REOPEN_EVIDENCE_CHANGED"
        return "REOPEN_AFTER_COOLDOWN"

    if current_status == "SNOOZED":
        in_snooze = snoozed_until is not None and now_utc < _ensure_utc(snoozed_until)
        if in_snooze and not evidence_changed:
            return "SUPPRESS_SNOOZED"
        if evidence_changed:
            return "REOPEN_EVIDENCE_CHANGED"
        return "REOPEN_AFTER_COOLDOWN"

    if current_status in SETTLED_STATUSES and last_acted_at is not None:
        # A settled problem that shows up again is a new one. The first day is left alone, since the
        # numbers behind a signal keep moving while its fix takes effect.
        settled_for = now_utc - _ensure_utc(last_acted_at)
        if evidence_changed and settled_for >= SETTLED_QUIET_PERIOD:
            return "REOPEN_EVIDENCE_CHANGED"
        if settled_for >= timedelta(days=DEFAULT_COOLDOWN_DAYS):
            return "REOPEN_AFTER_COOLDOWN"

    return "UPDATE"


class DecisionStoreService:
    """SQLAlchemy 2.0 async store for `decision_items` and append-only `decision_audit_events`."""

    async def upsert_decision_item(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
        decision_type: str,
        fingerprint_key: str,
        evidence_hash: str,
        priority_score: Decimal,
        title_ar: str,
        summary_ar: str,
        source_type: str,
        actor_user_id: Optional[uuid.UUID] = None,
        target_entity_type: Optional[str] = None,
        target_entity_id: Optional[uuid.UUID] = None,
        integration_id: Optional[uuid.UUID] = None,
        payload_json: Optional[dict[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> UpsertDecisionOutcome:
        if not fingerprint_key.strip() or not evidence_hash.strip():
            raise DecisionValidationError("fingerprint_key and evidence_hash must be non-empty.")

        now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        existing = await db.scalar(
            select(DecisionItem).where(
                DecisionItem.tenant_id == tenant_id,
                DecisionItem.branch_id == branch_id,
                DecisionItem.fingerprint_key == fingerprint_key,
            )
        )

        if existing is None:
            item = DecisionItem(
                tenant_id=tenant_id,
                branch_id=branch_id,
                decision_type=decision_type.strip(),
                fingerprint_key=fingerprint_key.strip(),
                evidence_hash=evidence_hash.strip(),
                priority_score=priority_score,
                title_ar=title_ar.strip(),
                summary_ar=summary_ar.strip(),
                source_type=source_type.strip(),
                target_entity_type=target_entity_type,
                target_entity_id=target_entity_id,
                integration_id=integration_id,
                payload_json=dict(payload_json or {}),
                status="PENDING",
                created_at=now_utc,
                updated_at=now_utc,
            )
            db.add(item)
            await db.flush()
            if actor_user_id is not None:
                db.add(
                    DecisionAuditEvent(
                        tenant_id=tenant_id,
                        decision_item_id=item.id,
                        actor_user_id=actor_user_id,
                        action="CREATED",
                        from_status=None,
                        to_status="PENDING",
                        note=title_ar.strip(),
                        created_at=now_utc,
                    )
                )
                await db.flush()
            return UpsertDecisionOutcome(item=item, outcome="CREATED")

        gate = evaluate_reopen_eligibility(
            current_status=existing.status,
            existing_evidence_hash=existing.evidence_hash,
            new_evidence_hash=evidence_hash.strip(),
            cooldown_until=existing.cooldown_until,
            snoozed_until=existing.snoozed_until,
            now=now_utc,
            last_acted_at=existing.last_acted_at,
        )

        if gate == "SUPPRESS_COOLDOWN":
            return UpsertDecisionOutcome(item=existing, outcome="SUPPRESSED_COOLDOWN")
        if gate == "SUPPRESS_SNOOZED":
            return UpsertDecisionOutcome(item=existing, outcome="SUPPRESSED_SNOOZED")

        prev_status = existing.status
        existing.decision_type = decision_type.strip()
        existing.evidence_hash = evidence_hash.strip()
        existing.priority_score = priority_score
        existing.title_ar = title_ar.strip()
        existing.summary_ar = summary_ar.strip()
        existing.source_type = source_type.strip()
        existing.target_entity_type = target_entity_type
        existing.target_entity_id = target_entity_id
        existing.integration_id = integration_id
        existing.payload_json = dict(payload_json or {})
        existing.updated_at = now_utc

        if gate in ("REOPEN_EVIDENCE_CHANGED", "REOPEN_AFTER_COOLDOWN"):
            existing.status = "PENDING"
            existing.dismiss_reason = None
            existing.dismiss_note = None
            existing.cooldown_days = None
            existing.cooldown_until = None
            existing.snoozed_until = None
            await db.flush()
            if actor_user_id is not None:
                db.add(
                    DecisionAuditEvent(
                        tenant_id=tenant_id,
                        decision_item_id=existing.id,
                        actor_user_id=actor_user_id,
                        action=gate,
                        from_status=prev_status,
                        to_status="PENDING",
                        note=title_ar.strip(),
                        created_at=now_utc,
                    )
                )
                await db.flush()
            return UpsertDecisionOutcome(item=existing, outcome="REOPENED")

        await db.flush()
        return UpsertDecisionOutcome(item=existing, outcome="UPDATED")

    async def act_on_decision(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        decision_item_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        to_status: str,
        dismiss_reason: Optional[str] = None,
        note: Optional[str] = None,
        cooldown_days: Optional[int] = None,
        snoozed_until: Optional[datetime] = None,
        now: Optional[datetime] = None,
    ) -> tuple[DecisionItem, DecisionAuditEvent]:
        if to_status not in VALID_DECISION_STATUSES:
            raise DecisionValidationError(f"Unsupported decision status: {to_status}")

        now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        resolved_cooldown_days: Optional[int] = None
        resolved_cooldown_until: Optional[datetime] = None
        resolved_snoozed_until: Optional[datetime] = None
        resolved_reason: Optional[str] = None

        if to_status == "DISMISSED":
            if not dismiss_reason or dismiss_reason not in VALID_DISMISS_REASONS:
                raise DecisionValidationError(
                    "A valid dismiss_reason is mandatory when dismissing a decision."
                )
            resolved_reason = dismiss_reason
            resolved_cooldown_days = (
                DEFAULT_COOLDOWN_DAYS if cooldown_days is None else cooldown_days
            )
            if (
                resolved_cooldown_days < MIN_COOLDOWN_DAYS
                or resolved_cooldown_days > MAX_COOLDOWN_DAYS
            ):
                raise DecisionValidationError(
                    f"cooldown_days must be between {MIN_COOLDOWN_DAYS} and {MAX_COOLDOWN_DAYS}."
                )
            resolved_cooldown_until = now_utc + timedelta(days=resolved_cooldown_days)
        elif to_status == "SNOOZED":
            if snoozed_until is None or _ensure_utc(snoozed_until) <= now_utc:
                raise DecisionValidationError("snoozed_until must be a future UTC timestamp.")
            resolved_snoozed_until = _ensure_utc(snoozed_until)

        item = await db.scalar(
            select(DecisionItem)
            .where(
                DecisionItem.tenant_id == tenant_id,
                DecisionItem.id == decision_item_id,
            )
            .with_for_update()
        )
        if item is None:
            raise DecisionNotFoundError("Decision item not found.")

        from_status = item.status
        item.status = to_status
        item.dismiss_reason = resolved_reason
        item.dismiss_note = note.strip() if (to_status == "DISMISSED" and note) else None
        item.cooldown_days = resolved_cooldown_days
        item.cooldown_until = resolved_cooldown_until
        item.snoozed_until = resolved_snoozed_until
        item.last_acted_by_user_id = actor_user_id
        item.last_acted_at = now_utc
        item.updated_at = now_utc

        audit = DecisionAuditEvent(
            tenant_id=tenant_id,
            decision_item_id=item.id,
            actor_user_id=actor_user_id,
            action=f"STATUS_{to_status}",
            from_status=from_status,
            to_status=to_status,
            dismiss_reason=resolved_reason,
            note=note.strip() if note else None,
            cooldown_days=resolved_cooldown_days,
            cooldown_until=resolved_cooldown_until,
            created_at=now_utc,
        )
        db.add(audit)
        await db.flush()
        return item, audit


default_decision_store_service = DecisionStoreService()
