"""
Dynamic Branch-Scoped Permissions Service (`ADR-008`, Slice S1).

Pure evaluation logic + DB-authoritative enforcement under direct `ordura_app` RLS:
- `PLATFORM_SUPER_ADMIN`: zero tenant permissions (always denied `403`).
- `RESTAURANT_ADMIN`: default ALL 11 permissions tenant-wide (anti-lockout prevents
  revoking `users.manage` or `permissions.manage` from the last active admin).
- `BRANCH_SUPERVISOR`: default `{orders.read}` STRICTLY on assigned branches
  (`user_branch_assignments`). Any explicit grant/deny on an unassigned branch is ignored
  and rejected with `403`.
- `CASHIER`: never holds a `settlements.*` permission, whatever overrides are stored.
- Precedence: branch-specific override > tenant-wide override > role default.
- Every sensitive grant/deny/revoke writes to `security_audit_logs`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Sequence
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.branch import Branch
from backend.app.models.permission_models import (
    ALL_PERMISSION_KEYS,
    INITIAL_PERMISSION_KEYS,
    Permission,
    UserPermission,
)
from backend.app.models.user import User
from backend.app.models.user_branch_assignment import UserBranchAssignment
from backend.app.schemas.order import TenantDashboardPrincipal

OWNER_LOCKOUT_PROTECTED_PERMISSIONS: frozenset[str] = frozenset(
    {"users.manage", "permissions.manage"}
)

# What the partners owe the restaurant is the managers' business: a cashier never sees or
# changes it, even where an override was granted before this rule existed.
CASHIER_FORBIDDEN_PERMISSIONS: frozenset[str] = frozenset(
    key for key in ALL_PERMISSION_KEYS if key.startswith("settlements.")
)


class PermissionDomainError(Exception):
    """Base error for permission domain failures."""


class PermissionDeniedError(PermissionDomainError):
    """Raised when caller lacks required permission or branch scope (`403`)."""


class PermissionNotFoundError(PermissionDomainError):
    """Raised when target permission key, user, or override is missing (`404`)."""


class PermissionValidationError(PermissionDomainError):
    """Raised on invalid permission mutation or anti-lockout violation (`422` / `409`)."""


@dataclass(frozen=True)
class OverrideRule:
    permission_key: str
    branch_id: Optional[uuid.UUID]
    is_granted: bool


def evaluate_effective_permissions(
    *,
    role: str,
    assigned_branch_ids: Iterable[uuid.UUID],
    overrides: Sequence[OverrideRule],
    branch_id: Optional[uuid.UUID] = None,
    catalog_keys: frozenset[str] = ALL_PERMISSION_KEYS,
) -> frozenset[str]:
    """
    Pure deterministic effective permission resolver (zero DB I/O).

    Guarantees:
    - `PLATFORM_SUPER_ADMIN` ALWAYS receives an empty set on tenant scopes.
    - `BRANCH_SUPERVISOR` targeting an unassigned `branch_id` ALWAYS receives an empty set.
    - Precedence: branch-specific override > tenant-wide override > role default.
    """
    if role == "PLATFORM_SUPER_ADMIN":
        return frozenset()

    if role == "RESTAURANT_ADMIN":
        effective: set[str] = set(catalog_keys)
    elif role in ("BRANCH_SUPERVISOR", "CASHIER"):
        if branch_id is not None and branch_id not in set(assigned_branch_ids):
            return frozenset()
        effective = {"orders.read"}
    else:
        return frozenset()

    # Apply tenant-wide overrides first (`branch_id is None`)
    for rule in overrides:
        if rule.permission_key not in catalog_keys:
            continue
        if rule.branch_id is None:
            if rule.is_granted:
                effective.add(rule.permission_key)
            else:
                effective.discard(rule.permission_key)

    # Apply branch-specific overrides second (highest precedence)
    if branch_id is not None:
        for rule in overrides:
            if rule.permission_key not in catalog_keys:
                continue
            if rule.branch_id == branch_id:
                if rule.is_granted:
                    effective.add(rule.permission_key)
                else:
                    effective.discard(rule.permission_key)

    if role == "CASHIER":
        effective -= CASHIER_FORBIDDEN_PERMISSIONS

    return frozenset(effective)


class PermissionService:
    """Tenant-scoped dynamic permissions service executed under `ordura_app` RLS."""

    async def list_catalog(self, db: AsyncSession) -> list[Permission]:
        res = await db.execute(select(Permission).order_by(Permission.category, Permission.key))
        return list(res.scalars().all())

    async def load_user_overrides(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[UserPermission]:
        res = await db.execute(
            select(UserPermission)
            .where(
                UserPermission.tenant_id == tenant_id,
                UserPermission.user_id == user_id,
            )
            .order_by(UserPermission.permission_key, UserPermission.branch_id.nulls_first())
        )
        return list(res.scalars().all())

    async def load_assigned_branch_ids(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> frozenset[uuid.UUID]:
        res = await db.execute(
            select(UserBranchAssignment.branch_id).where(
                UserBranchAssignment.tenant_id == tenant_id,
                UserBranchAssignment.user_id == user_id,
            )
        )
        return frozenset(row[0] for row in res.fetchall())

    async def resolve_effective_for_user(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        assigned_branch_ids: Iterable[uuid.UUID],
        branch_id: Optional[uuid.UUID] = None,
    ) -> tuple[frozenset[str], list[UserPermission]]:
        overrides = await self.load_user_overrides(db, tenant_id=tenant_id, user_id=user_id)
        rules = [
            OverrideRule(
                permission_key=row.permission_key,
                branch_id=row.branch_id,
                is_granted=row.is_granted,
            )
            for row in overrides
        ]
        effective = evaluate_effective_permissions(
            role=role,
            assigned_branch_ids=assigned_branch_ids,
            overrides=rules,
            branch_id=branch_id,
        )
        return effective, overrides

    async def assert_has_permission(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        assigned_branch_ids: Iterable[uuid.UUID],
        permission_key: str,
        branch_id: Optional[uuid.UUID] = None,
    ) -> None:
        if branch_id is not None and role in ("BRANCH_SUPERVISOR", "CASHIER"):
            if branch_id not in set(assigned_branch_ids):
                raise PermissionDeniedError("Branch access denied.")
        effective, _ = await self.resolve_effective_for_user(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            role=role,
            assigned_branch_ids=assigned_branch_ids,
            branch_id=branch_id,
        )
        if permission_key not in effective:
            raise PermissionDeniedError(f"Missing required permission: {permission_key}")

    async def permitted_branch_ids(
        self, db: AsyncSession, principal: TenantDashboardPrincipal, permission_key: str
    ) -> Optional[frozenset[uuid.UUID]]:
        """Branches where the caller holds `permission_key`; `None` means every branch of the restaurant."""
        rules = [
            OverrideRule(permission_key=r.permission_key, branch_id=r.branch_id, is_granted=r.is_granted)
            for r in await self.load_user_overrides(
                db, tenant_id=principal.tenant_id, user_id=principal.user_id
            )
        ]

        def holds(branch_id: Optional[uuid.UUID]) -> bool:
            return permission_key in evaluate_effective_permissions(
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                overrides=rules,
                branch_id=branch_id,
            )

        candidates: Iterable[uuid.UUID] = principal.assigned_branch_ids
        if principal.role == "RESTAURANT_ADMIN":
            if holds(None) and all(
                r.is_granted for r in rules if r.permission_key == permission_key and r.branch_id is not None
            ):
                return None
            candidates = (
                await db.execute(select(Branch.id).where(Branch.tenant_id == principal.tenant_id))
            ).scalars().all()
        return frozenset(b for b in candidates if holds(b))

    async def assert_may_manage_account(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        target: User,
        *,
        new_branch_ids: Iterable[uuid.UUID] = (),
    ) -> None:
        """
        `users.manage` and `permissions.manage` can be granted to staff. Such a caller manages only other
        staff of their own branches: never a RESTAURANT_ADMIN and never their own account.
        """
        if principal.role == "RESTAURANT_ADMIN":
            return
        if target.role == "RESTAURANT_ADMIN" or target.id == principal.user_id:
            raise PermissionDeniedError("Only a RESTAURANT_ADMIN can change this account.")
        branches = await self.load_assigned_branch_ids(
            db, tenant_id=principal.tenant_id, user_id=target.id
        )
        if not (branches | set(new_branch_ids)) <= set(principal.assigned_branch_ids):
            raise PermissionDeniedError("Branch access denied.")

    async def assert_may_change_permission(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        *,
        target_user_id: uuid.UUID,
        permission_key: str,
        branch_id: Optional[uuid.UUID],
        gives_access: bool,
    ) -> None:
        """Staff can pass on only what they hold themselves, in the same branch scope."""
        if principal.role == "RESTAURANT_ADMIN":
            return
        target = await self._get_tenant_user(
            db, tenant_id=principal.tenant_id, target_user_id=target_user_id
        )
        await self.assert_may_manage_account(db, principal, target)
        if not gives_access:
            return
        scopes: list[Optional[uuid.UUID]] = [branch_id]
        if branch_id is None:
            scopes += await self.load_assigned_branch_ids(
                db, tenant_id=principal.tenant_id, user_id=target.id
            )
        for scope in scopes:
            await self.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key=permission_key.strip(),
                branch_id=scope,
            )

    async def _get_tenant_user(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        target_user_id: uuid.UUID,
    ) -> User:
        res = await db.execute(
            select(User).where(User.tenant_id == tenant_id, User.id == target_user_id)
        )
        target = res.scalar_one_or_none()
        if target is None:
            raise PermissionNotFoundError("User not found in tenant.")
        return target

    async def _verify_tenant_branch(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
    ) -> None:
        res = await db.execute(
            select(Branch.id).where(Branch.tenant_id == tenant_id, Branch.id == branch_id)
        )
        if res.scalar_one_or_none() is None:
            raise PermissionNotFoundError("Branch not found in tenant.")

    async def count_other_managing_admins(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        excluded_user_id: uuid.UUID,
        permission_keys: Iterable[str] = OWNER_LOCKOUT_PROTECTED_PERMISSIONS,
    ) -> int:
        """
        Other active admins who still hold every one of `permission_keys`. The admin rows stay locked until the
        transaction ends, so two admins cannot remove each other at the same moment.
        """
        admins = set(
            (
                await db.execute(
                    select(User.id)
                    .where(
                        User.tenant_id == tenant_id,
                        User.role == "RESTAURANT_ADMIN",
                        User.is_active.is_(True),
                    )
                    .order_by(User.id)
                    .with_for_update()
                )
            ).scalars().all()
        )
        denied = set(
            (
                await db.execute(
                    select(UserPermission.user_id).where(
                        UserPermission.tenant_id == tenant_id,
                        UserPermission.permission_key.in_(tuple(permission_keys)),
                        UserPermission.branch_id.is_(None),
                        UserPermission.is_granted.is_(False),
                    )
                )
            ).scalars().all()
        )
        return len(admins - denied - {excluded_user_id})

    async def upsert_user_permission(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        target_user_id: uuid.UUID,
        permission_key: str,
        branch_id: Optional[uuid.UUID],
        is_granted: bool,
    ) -> UserPermission:
        key = permission_key.strip()
        if key not in ALL_PERMISSION_KEYS:
            raise PermissionNotFoundError(f"Unknown permission key: {key}")

        target = await self._get_tenant_user(
            db, tenant_id=tenant_id, target_user_id=target_user_id
        )
        if is_granted and target.role == "CASHIER" and key in CASHIER_FORBIDDEN_PERMISSIONS:
            raise PermissionValidationError(f"A CASHIER cannot hold '{key}'.")
        if branch_id is not None:
            await self._verify_tenant_branch(db, tenant_id=tenant_id, branch_id=branch_id)
            if target.role in ("BRANCH_SUPERVISOR", "CASHIER"):
                assigned = await self.load_assigned_branch_ids(
                    db, tenant_id=tenant_id, user_id=target.id
                )
                if branch_id not in assigned:
                    raise PermissionDeniedError(
                        "Cannot assign permission on a branch not assigned to this user."
                    )

        # Anti-lockout: prevent denying users.manage/permissions.manage on the sole active admin
        if (
            not is_granted
            and branch_id is None
            and target.role == "RESTAURANT_ADMIN"
            and key in OWNER_LOCKOUT_PROTECTED_PERMISSIONS
        ):
            others = await self.count_other_managing_admins(
                db, tenant_id=tenant_id, excluded_user_id=target.id, permission_keys=(key,)
            )
            if others == 0:
                raise PermissionValidationError(
                    f"Cannot deny '{key}' on the last active RESTAURANT_ADMIN."
                )

        if branch_id is None:
            existing_res = await db.execute(
                select(UserPermission).where(
                    UserPermission.tenant_id == tenant_id,
                    UserPermission.user_id == target.id,
                    UserPermission.permission_key == key,
                    UserPermission.branch_id.is_(None),
                )
            )
        else:
            existing_res = await db.execute(
                select(UserPermission).where(
                    UserPermission.tenant_id == tenant_id,
                    UserPermission.user_id == target.id,
                    UserPermission.permission_key == key,
                    UserPermission.branch_id == branch_id,
                )
            )

        row = existing_res.scalar_one_or_none()
        if row is None:
            row = UserPermission(
                tenant_id=tenant_id,
                user_id=target.id,
                permission_key=key,
                branch_id=branch_id,
                is_granted=is_granted,
                granted_by_user_id=actor_user_id,
            )
            db.add(row)
        else:
            row.is_granted = is_granted
            row.granted_by_user_id = actor_user_id
        await db.flush()
        await db.refresh(row)
        return row

    async def revoke_user_permission(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        target_user_id: uuid.UUID,
        permission_id: uuid.UUID,
    ) -> UserPermission:
        res = await db.execute(
            select(UserPermission).where(
                UserPermission.tenant_id == tenant_id,
                UserPermission.user_id == target_user_id,
                UserPermission.id == permission_id,
            )
        )
        row = res.scalar_one_or_none()
        if row is None:
            raise PermissionNotFoundError("Permission override not found.")
        await db.execute(
            delete(UserPermission).where(
                UserPermission.tenant_id == tenant_id,
                UserPermission.id == row.id,
            )
        )
        await db.flush()
        return row


default_permission_service = PermissionService()
