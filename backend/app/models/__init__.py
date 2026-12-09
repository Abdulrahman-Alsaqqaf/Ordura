"""
SQLAlchemy 2.0 Models Package for ORDURA.

Exports the declarative Base and all 20 registered application-scope models
(Phase 1 Foundation + Phase 2 Migration 004 / UD-P2-01 Approved Option A):
- 19 Active Domain Tables:
  * IAM & Partner Mapping (8): Tenant, Branch, User, UserBranchAssignment,
    DeliveryPartner, Integration, BranchPartnerMapping, SecurityAuditLog
  * Ingestion & Durable Queue (6): SourceStatusMappingVersion, SourceStatusMappingEntry,
    SourceConfig, RawEvent, ProcessingJob, JobAttemptHistory
  * Order Core (5): Order, OrderItem, OrderStatusHistory,
    OrderContentRevision, OrderContentRevisionItem
- 1 Quarantined Legacy Table (retained in Base.metadata without DROP):
  * PartnerApiCredential (GRANT = NONE, ENABLE + FORCE RLS, 0 policies)
"""

from backend.app.core.database import Base
from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.ingestion_models import (
    JobAttemptHistory,
    ProcessingJob,
    RawEvent,
    SourceConfig,
    SourceStatusMappingEntry,
    SourceStatusMappingVersion,
)
from backend.app.models.order_models import (
    Order,
    OrderContentRevision,
    OrderContentRevisionItem,
    OrderItem,
    OrderStatusHistory,
)
from backend.app.models.partner_api_credential import PartnerApiCredential
from backend.app.models.partner_integration import Integration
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
]
