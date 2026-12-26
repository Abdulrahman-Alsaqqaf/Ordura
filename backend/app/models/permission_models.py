"""
Dynamic Branch-Scoped Permissions Models (`ADR-008`, `Migration 007`).

Built cleanly ON TOP of existing `Custom Auth` (`users`, `user_branch_assignments`,
`auth_sessions`, `auth_refresh_tokens`) without replacing it:
1. `permissions`: platform-level reference catalog of the 11 initial permission keys.
2. `user_permissions`: tenant-scoped explicit allow/deny overrides per user and optional
   branch (`branch_id IS NULL` = tenant-wide; `branch_id IS NOT NULL` = branch-scoped),
   enforcing `Composite Foreign Keys` and `ENABLE + FORCE RLS`.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.branch import Branch
    from backend.app.models.tenant import Tenant
    from backend.app.models.user import User


INITIAL_PERMISSION_DEFINITIONS: tuple[tuple[str, str, str], ...] = (
    ("orders.read", "orders", "مشاهدة الطلبات وتفاصيلها وسجلها الزمني"),
    ("orders.accept", "orders", "قبول الطلبات الجديدة الواردة للمطعم"),
    ("orders.reject", "orders", "رفض الطلبات الجديدة أو إلغاء ما بعد القبول كحالة استثنائية"),
    ("orders.update_status", "orders", "تحديث حالة الطلب التشغيلية حتى التسليم للمندوب"),
    ("catalog.manage_prices", "catalog", "إدارة وتعديل أسعار الأصناف في الكتالوج"),
    ("catalog.manage_inventory", "catalog", "إدارة توفر الأصناف ومستويات المخزون"),
    ("catalog.manage_promotions", "catalog", "إنشاء وتعديل وإيقاف العروض والخصومات"),
    ("settlements.read", "settlements", "مراجعة سجلات وبيانات التسويات"),
    ("reports.read", "reports", "الاطلاع على التقارير والتحليلات التشغيلية"),
    ("users.manage", "admin", "إدارة مستخدمي المطعم وتعيين الفروع"),
    ("permissions.manage", "admin", "تخصيص الصلاحيات الديناميكية للمستخدمين والفروع"),
)

INITIAL_PERMISSION_KEYS: frozenset[str] = frozenset(k for k, _, _ in INITIAL_PERMISSION_DEFINITIONS)

# Added in Slice S4 (`Migration 009`) without altering S1's `INITIAL_PERMISSION_KEYS`.
SETTLEMENT_MUTATION_PERMISSION_DEFINITIONS: tuple[tuple[str, str, str], ...] = (
    ("settlements.create", "settlements", "إنشاء مسودات التسويات وإلغاء المسودات غير المدفوعة"),
    ("settlements.approve", "settlements", "اعتماد التسويات للمدفوعات"),
    ("settlements.record_payment", "settlements", "تسجيل الدفعات الجزئية والكاملة للتسويات"),
)

SETTLEMENT_MUTATION_PERMISSION_KEYS: frozenset[str] = frozenset(
    k for k, _, _ in SETTLEMENT_MUTATION_PERMISSION_DEFINITIONS
)

ALL_PERMISSION_KEYS: frozenset[str] = INITIAL_PERMISSION_KEYS | SETTLEMENT_MUTATION_PERMISSION_KEYS


class Permission(Base):
    """Platform-level catalog of supported dynamic permission keys (`ADR-008`)."""

    __tablename__ = "permissions"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    description_ar: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        CheckConstraint("btrim(key) <> ''", name="ck_permissions_key_nonempty"),
        CheckConstraint("btrim(category) <> ''", name="ck_permissions_category_nonempty"),
        CheckConstraint("btrim(description_ar) <> ''", name="ck_permissions_desc_nonempty"),
    )

    def __repr__(self) -> str:
        return f"<Permission(key='{self.key}', category='{self.category}')>"


class UserPermission(Base):
    """
    Tenant-scoped explicit allow/deny permission override (`ADR-008`).

    - `branch_id IS NULL`: tenant-wide override for `user_id`.
    - `branch_id IS NOT NULL`: branch-specific override (takes precedence over tenant-wide
      and role defaults; still gated by `user_branch_assignments` for `BRANCH_SUPERVISOR`).
    - Composite Foreign Keys prevent any cross-tenant user or branch linkage.
    """

    __tablename__ = "user_permissions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    permission_key: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("permissions.key", ondelete="RESTRICT"),
        nullable=False,
    )
    branch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    is_granted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    # Plain traceability UUID (matches D17 style so audit never blocks user updates)
    granted_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_user_permissions_user",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_user_permissions_branch",
            ondelete="RESTRICT",
        ),
        Index(
            "uq_user_perm_tenant_wide",
            "tenant_id",
            "user_id",
            "permission_key",
            unique=True,
            postgresql_where=text("branch_id IS NULL"),
        ),
        Index(
            "uq_user_perm_branch_scoped",
            "tenant_id",
            "user_id",
            "permission_key",
            "branch_id",
            unique=True,
            postgresql_where=text("branch_id IS NOT NULL"),
        ),
        Index("idx_user_permissions_tenant_user", "tenant_id", "user_id"),
    )

    tenant: Mapped["Tenant"] = relationship("Tenant")
    user: Mapped["User"] = relationship(
        "User",
        foreign_keys=[tenant_id, user_id],
        overlaps="tenant",
    )
    branch: Mapped[Optional["Branch"]] = relationship(
        "Branch",
        foreign_keys=[tenant_id, branch_id],
        overlaps="tenant,user",
    )
    permission: Mapped["Permission"] = relationship("Permission")

    def __repr__(self) -> str:
        return (
            f"<UserPermission(tenant_id={self.tenant_id}, user_id={self.user_id}, "
            f"key='{self.permission_key}', branch_id={self.branch_id}, granted={self.is_granted})>"
        )
