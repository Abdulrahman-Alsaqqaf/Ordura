"""
ORDURA Slice 4 (M2a) Intelligence, Unit Economics & Decision Store Models (`Migration 016`).

Pure additive SQLAlchemy 2.0 ORM definitions covering:
- `PartnerCommissionTerm` (`partner_commission_terms` — `IE-UE-001`)
- `CategoryMarginDefault` (`category_margin_defaults` — `IE-UE-002`)
- `ItemUnitEconomics` (`item_unit_economics` — `IE-UE-002`)
- `DecisionItem` (`decision_items` — `IE-AN-003`, `IE-FDB-001/002`)
- `DecisionAuditEvent` (`decision_audit_events` — immutable append-only audit trail)

Every table enforces `ENABLE + FORCE RLS` with `is_platform_admin IS DISTINCT FROM 'true'`,
`Composite Foreign Keys` containing `tenant_id`, and least-privilege `ordura_app` grants
(zero `DELETE` grant; `decision_audit_events` is strictly `SELECT, INSERT`).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base

COMMISSION_CALCULATION_BASES_SQL = (
    "('RESTAURANT_SALES_EXCL_DELIVERY', "
    "'GROSS_INCLUDING_DELIVERY', "
    "'NET_AFTER_MERCHANT_DISCOUNT')"
)
DECISION_STATUSES_SQL = (
    "('PENDING', 'REVIEWED', 'ACCEPTED', 'DISMISSED', 'SNOOZED', 'RESOLVED', 'FALSE_ALARM')"
)
DISMISS_REASONS_SQL = (
    "('WEAK_MARGIN', 'PARTNER_UNSUPPORTED', 'NOT_SUITABLE', "
    "'ALREADY_PLANNED', 'INSUFFICIENT_DATA', 'OTHER')"
)


class PartnerCommissionTerm(Base):
    """Effective-dated partner commission rate and calculation basis (`IE-UE-001`)."""

    __tablename__ = "partner_commission_terms"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    commission_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    calculation_basis: Mapped[str] = mapped_column(String(48), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    effective_to: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pct_integration",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "updated_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_pct_updated_by_user",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "commission_rate >= 0 AND commission_rate <= 1",
            name="ck_pct_rate_bounds",
        ),
        CheckConstraint(
            f"calculation_basis IN {COMMISSION_CALCULATION_BASES_SQL}",
            name="ck_pct_calculation_basis",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_to > effective_from",
            name="ck_pct_effective_window",
        ),
        Index(
            "idx_pct_tenant_integration_effective",
            "tenant_id",
            "integration_id",
            text("effective_from DESC"),
        ),
    )


class CategoryMarginDefault(Base):
    """Default estimated margin percentage per structured menu category (`IE-UE-002`)."""

    __tablename__ = "category_margin_defaults"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    default_margin_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "category_id"],
            ["menu_categories.tenant_id", "menu_categories.id"],
            name="fk_cmd_category",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "updated_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_cmd_updated_by_user",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "category_id", name="uq_cmd_tenant_category"),
        CheckConstraint(
            "default_margin_pct > 0 AND default_margin_pct < 100",
            name="ck_cmd_margin_pct_bounds",
        ),
    )


class ItemUnitEconomics(Base):
    """Item-level estimated unit cost (YER) or margin percentage override (`IE-UE-002`)."""

    __tablename__ = "item_unit_economics"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    menu_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    estimated_cost_yer: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 3), nullable=True)
    margin_override_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_iue_menu_item",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "updated_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_iue_updated_by_user",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "menu_item_id", name="uq_iue_tenant_menu_item"),
        CheckConstraint(
            "estimated_cost_yer IS NULL OR estimated_cost_yer >= 0",
            name="ck_iue_cost_nonneg",
        ),
        CheckConstraint(
            "margin_override_pct IS NULL OR (margin_override_pct > 0 AND margin_override_pct < 100)",
            name="ck_iue_margin_pct_bounds",
        ),
        CheckConstraint(
            "estimated_cost_yer IS NOT NULL OR margin_override_pct IS NOT NULL",
            name="ck_iue_cost_or_margin_present",
        ),
    )


class DecisionItem(Base):
    """Deduplicated decision/alert item with dismissal reason & cooldown (`IE-AN-003`, `IE-FDB-001/002`)."""

    __tablename__ = "decision_items"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    decision_type: Mapped[str] = mapped_column(String(48), nullable=False)
    fingerprint_key: Mapped[str] = mapped_column(String(200), nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    priority_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("0.00"), server_default=text("0")
    )
    title_ar: Mapped[str] = mapped_column(String(255), nullable=False)
    summary_ar: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(String(48), nullable=False)
    target_entity_type: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    target_entity_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    integration_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    dismiss_reason: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    dismiss_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cooldown_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cooldown_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    snoozed_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_acted_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    last_acted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_di_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_di_integration",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "last_acted_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_di_last_acted_by_user",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_decision_items_tenant_id"),
        UniqueConstraint(
            "tenant_id",
            "branch_id",
            "fingerprint_key",
            name="uq_decision_items_fingerprint",
        ),
        CheckConstraint("btrim(decision_type) <> ''", name="ck_di_decision_type_nonempty"),
        CheckConstraint("btrim(fingerprint_key) <> ''", name="ck_di_fingerprint_nonempty"),
        CheckConstraint("btrim(evidence_hash) <> ''", name="ck_di_evidence_hash_nonempty"),
        CheckConstraint("btrim(title_ar) <> ''", name="ck_di_title_ar_nonempty"),
        CheckConstraint("btrim(summary_ar) <> ''", name="ck_di_summary_ar_nonempty"),
        CheckConstraint("btrim(source_type) <> ''", name="ck_di_source_type_nonempty"),
        CheckConstraint("jsonb_typeof(payload_json) = 'object'", name="ck_di_payload_object"),
        CheckConstraint(f"status IN {DECISION_STATUSES_SQL}", name="ck_di_status"),
        CheckConstraint(
            f"dismiss_reason IS NULL OR dismiss_reason IN {DISMISS_REASONS_SQL}",
            name="ck_di_dismiss_reason",
        ),
        CheckConstraint(
            "status <> 'DISMISSED' OR dismiss_reason IS NOT NULL",
            name="ck_di_dismiss_requires_reason",
        ),
        CheckConstraint(
            "cooldown_days IS NULL OR (cooldown_days >= 14 AND cooldown_days <= 30)",
            name="ck_di_cooldown_days_bounds",
        ),
        Index(
            "idx_decision_items_queue",
            "tenant_id",
            "branch_id",
            "status",
            "cooldown_until",
        ),
    )


class DecisionAuditEvent(Base):
    """Immutable append-only audit trail for decision lifecycle actions (`IE-AN-003`)."""

    __tablename__ = "decision_audit_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    decision_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    dismiss_reason: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cooldown_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cooldown_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "decision_item_id"],
            ["decision_items.tenant_id", "decision_items.id"],
            name="fk_dae_decision_item",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_dae_actor_user",
            ondelete="RESTRICT",
        ),
        CheckConstraint("btrim(action) <> ''", name="ck_dae_action_nonempty"),
        CheckConstraint(
            f"from_status IS NULL OR from_status IN {DECISION_STATUSES_SQL}",
            name="ck_dae_from_status",
        ),
        CheckConstraint(f"to_status IN {DECISION_STATUSES_SQL}", name="ck_dae_to_status"),
        CheckConstraint(
            f"dismiss_reason IS NULL OR dismiss_reason IN {DISMISS_REASONS_SQL}",
            name="ck_dae_dismiss_reason",
        ),
        CheckConstraint(
            "cooldown_days IS NULL OR (cooldown_days >= 14 AND cooldown_days <= 30)",
            name="ck_dae_cooldown_days_bounds",
        ),
        Index(
            "idx_dae_tenant_decision_time",
            "tenant_id",
            "decision_item_id",
            text("created_at DESC"),
        ),
    )


BASELINE_CONFIDENCE_STATUSES_SQL = "('OK', 'INSUFFICIENT_DATA')"


class PromotionBaselineSnapshot(Base):
    """
    Immutable frozen pre-promo baseline snapshot (`IE-PRO-005`, `Migration 017`, Slice M3).
    Captured once per `(tenant_id, promotion_id)` strictly BEFORE/AT campaign start so
    post-launch impact comparisons NEVER recalculate or pollute the baseline.
    """

    __tablename__ = "promotion_baseline_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    promotion_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    integration_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    menu_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    baseline_model: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="SeasonalNaive(7)",
        server_default=text("'SeasonalNaive(7)'"),
    )
    campaign_starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    campaign_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    frozen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    frozen_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    baseline_orders_expected: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    baseline_revenue_yer_expected: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    baseline_units_expected: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    prior_weeks_reference_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    daily_baseline_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    data_freshness_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    confidence_status: Mapped[str] = mapped_column(String(32), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_pbs_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "promotion_id"],
            ["promotions.tenant_id", "promotions.id"],
            name="fk_pbs_promotion",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pbs_integration",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_pbs_menu_item",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "frozen_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_pbs_frozen_by_user",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "promotion_id", name="uq_pbs_tenant_promotion"),
        CheckConstraint("btrim(baseline_model) <> ''", name="ck_pbs_baseline_model_nonempty"),
        CheckConstraint("campaign_ends_at > campaign_starts_at", name="ck_pbs_campaign_window"),
        CheckConstraint("baseline_orders_expected >= 0", name="ck_pbs_orders_nonneg"),
        CheckConstraint("baseline_revenue_yer_expected >= 0", name="ck_pbs_revenue_nonneg"),
        CheckConstraint("baseline_units_expected >= 0", name="ck_pbs_units_nonneg"),
        CheckConstraint(
            "jsonb_typeof(prior_weeks_reference_json) = 'object'",
            name="ck_pbs_prior_weeks_object",
        ),
        CheckConstraint(
            "jsonb_typeof(daily_baseline_json) = 'array'",
            name="ck_pbs_daily_baseline_array",
        ),
        CheckConstraint(
            f"confidence_status IN {BASELINE_CONFIDENCE_STATUSES_SQL}",
            name="ck_pbs_confidence_status",
        ),
        Index(
            "idx_pbs_tenant_branch_frozen",
            "tenant_id",
            "branch_id",
            text("frozen_at DESC"),
        ),
    )
