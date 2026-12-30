"""
SQLAlchemy 2.0 Models Package for ORDURA.

Exports the declarative Base and all 24 registered application-scope models
(Phase 1 Foundation + Phase 2 Migration 004 + Pre-Phase 3 Gate Migrations 005 & 006):
- 23 Active Domain Tables:
  * IAM & Partner Mapping (8): Tenant, Branch, User, UserBranchAssignment,
    DeliveryPartner, Integration, BranchPartnerMapping, SecurityAuditLog
  * Ingestion & Durable Queue (6): SourceStatusMappingVersion, SourceStatusMappingEntry,
    SourceConfig, RawEvent, ProcessingJob, JobAttemptHistory
  * Order Core (5): Order, OrderItem, OrderStatusHistory,
    OrderContentRevision, OrderContentRevisionItem
  * Canonical Menu Catalog (2): MenuItem, PartnerMenuItemMapping
  * Auth Sessions & Refresh Rotation (2): AuthSession, AuthRefreshToken
- 1 Quarantined Legacy Table (retained in Base.metadata without DROP):
  * PartnerApiCredential (GRANT = NONE, ENABLE + FORCE RLS, 0 policies)
"""

from backend.app.core.database import Base
from backend.app.models.auth_session_models import (
    AuthRefreshToken,
    AuthSession,
)
from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.catalog_pricing_models import (
    CatalogAuditEvent,
    MenuCategory,
    MenuItemDisplayMetadata,
    MenuItemPartnerPrice,
    Promotion,
    PromotionIntegration,
    PromotionItem,
)
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.ingestion_models import (
    JobAttemptHistory,
    ProcessingJob,
    RawEvent,
    SourceConfig,
    SourceStatusMappingEntry,
    SourceStatusMappingVersion,
)
from backend.app.models.intelligence_models import (
    CategoryMarginDefault,
    DecisionAuditEvent,
    DecisionItem,
    ItemUnitEconomics,
    PartnerCommissionTerm,
    PromotionBaselineSnapshot,
)
from backend.app.models.menu_models import (
    MenuItem,
    PartnerMenuItemMapping,
)
from backend.app.models.order_models import (
    Order,
    OrderContentRevision,
    OrderContentRevisionItem,
    OrderItem,
    OrderStatusHistory,
)
from backend.app.models.order_ops_models import (
    OrderOperationEvent,
    OrderOperationsState,
)
from backend.app.models.outbound_sync_models import (
    OutboundSyncEvent,
    PartnerCircuitBreaker,
    PartnerSyncReconciliationRun,
    PartnerSyncState,
)
from backend.app.models.settlement_agreement import SettlementAgreement
from backend.app.models.settlement_models import (
    Settlement,
    SettlementAuditEvent,
    SettlementOrder,
    SettlementPayment,
)
from backend.app.models.partner_api_credential import PartnerApiCredential
from backend.app.models.partner_integration import Integration
from backend.app.models.permission_models import (
    Permission,
    UserPermission,
)
from backend.app.models.security_audit_log import SecurityAuditLog
from backend.app.models.tenant import Tenant
from backend.app.models.user import User
from backend.app.models.user_branch_assignment import UserBranchAssignment

__all__ = [
    "Base",
    # IAM & Partner Mapping (8 active + 1 quarantined)
    "Tenant",
    "Branch",
    "User",
    "UserBranchAssignment",
    "DeliveryPartner",
    "PartnerApiCredential",
    "Integration",
    "BranchPartnerMapping",
    "SecurityAuditLog",
    # Ingestion & Durable Queue (6 active)
    "SourceStatusMappingVersion",
    "SourceStatusMappingEntry",
    "SourceConfig",
    "RawEvent",
    "ProcessingJob",
    "JobAttemptHistory",
    # Order Core (5 active)
    "Order",
    "OrderItem",
    "OrderStatusHistory",
    "OrderContentRevision",
    "OrderContentRevisionItem",
    # Canonical Menu Catalog (2 active — Pre-Phase 3 Gate / Migration 005)
    "MenuItem",
    "PartnerMenuItemMapping",
    # Auth Sessions & Refresh Rotation (2 active — Pre-Phase 3 Gate / Migration 006)
    "AuthSession",
    "AuthRefreshToken",
    # Dynamic Branch-Scoped Permissions (2 active — ADR-008 / Migration 007)
    "Permission",
    "UserPermission",
    # Restaurant Order Operations Lifecycle (2 active — ADR-008 / Migration 008)
    "OrderOperationsState",
    "OrderOperationEvent",
    # Periodic Partner Settlements Ledger (4 active — Slice S4 / Migration 009)
    "SettlementAgreement",
    "Settlement",
    "SettlementOrder",
    "SettlementPayment",
    "SettlementAuditEvent",
    # Centralized Catalog Pricing, Overrides, Promotions & Audit (6 active — ADR-007 / Migration 010)
    "MenuCategory",
    "MenuItemPartnerPrice",
    "Promotion",
    "PromotionItem",
    "PromotionIntegration",
    "CatalogAuditEvent",
    # Central Catalog Display Metadata (1 active — Migration 013)
    "MenuItemDisplayMetadata",
    # Outbound Catalog Synchronization (4 active — ADR-007 / Migration 012, Slice S6)
    "OutboundSyncEvent",
    "PartnerSyncState",
    "PartnerCircuitBreaker",
    "PartnerSyncReconciliationRun",
    # Unit Economics & Decision Lifecycle Store (5 active — ORD-IE-REQ-001 v0.3 / Migration 016, Slice M2a)
    "PartnerCommissionTerm",
    "CategoryMarginDefault",
    "ItemUnitEconomics",
    "DecisionItem",
    "DecisionAuditEvent",
    # Frozen Pre-Promo Baseline Snapshot (1 active — ORD-IE-REQ-001 v0.3 / Migration 017, Slice M3)
    "PromotionBaselineSnapshot",
]
