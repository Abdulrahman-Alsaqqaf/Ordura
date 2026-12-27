"""Tenant-scoped User & Branch Assignment Service (`/api/v1/users` — Parallel Track `v1.1 §5.3`)."""

from __future__ import annotations

from typing import Optional
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.security import hash_password_async
from backend.app.models.branch import Branch
from backend.app.models.user import User
from backend.app.models.user_branch_assignment import UserBranchAssignment
from backend.app.schemas.users import UserSummaryDTO


class UserMgmtError(Exception):
    """Base error for user management."""


class UserMgmtNotFoundError(UserMgmtError):
    """User or branch not found in tenant (`404`)."""


class UserMgmtConflictError(UserMgmtError):
    """Duplicate email or anti-lockout violation (`409`)."""


class UserManagementService:
    async def _to_dto(self, db: AsyncSession, *, tenant_id: uuid.UUID, u: User) -> UserSummaryDTO:
        bids = list(
            (
                await db.execute(
                    select(UserBranchAssignment.branch_id).where(
                        UserBranchAssignment.tenant_id == tenant_id,
                        UserBranchAssignment.user_id == u.id,
                    )
                )
            ).scalars().all()
        )
        return UserSummaryDTO(
            id=u.id,
            email=u.email,
            full_name=u.full_name,
            phone=u.phone,
            role=u.role,  # type: ignore[arg-type]
            is_active=u.is_active,
            assigned_branch_ids=bids,
            created_at=u.created_at,
            updated_at=u.updated_at,
        )

    async def _verify_branches(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, branch_ids: list[uuid.UUID]
    ) -> list[uuid.UUID]:
        unique = list(dict.fromkeys(branch_ids))
        if not unique:
            return []
        cnt = int(
            (
                await db.execute(
                    select(func.count(Branch.id)).where(
                        Branch.tenant_id == tenant_id, Branch.id.in_(unique)
                    )
                )
            ).scalar() or 0
        )
        if cnt != len(unique):
            raise UserMgmtNotFoundError("One or more branches not found in tenant.")
        return unique

    async def list_users(self, db: AsyncSession, *, tenant_id: uuid.UUID) -> list[UserSummaryDTO]:
        rows = (
            await db.execute(
                select(User)
                .where(User.tenant_id == tenant_id)
                .order_by(User.is_active.desc(), User.role.asc(), User.full_name.asc())
            )
        ).scalars().all()
        return [await self._to_dto(db, tenant_id=tenant_id, u=r) for r in rows]

    async def create_user(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        email: str,
        full_name: str,
        phone: Optional[str],
        password: str,
        role: str,
        branch_ids: list[uuid.UUID],
        is_active: bool,
    ) -> UserSummaryDTO:
        verified_branches = await self._verify_branches(db, tenant_id=tenant_id, branch_ids=branch_ids)
        pw_hash = await hash_password_async(password)
        u = User(
            tenant_id=tenant_id,
            email=email.strip().lower(),
            hashed_password=pw_hash,
            full_name=full_name.strip(),
            phone=phone.strip() if phone and phone.strip() else None,
            role=role,
            is_active=is_active,
        )
        db.add(u)
        try:
            await db.flush()
        except IntegrityError as exc:
            raise UserMgmtConflictError("A user with this email already exists.") from exc
        for bid in verified_branches:
            db.add(UserBranchAssignment(tenant_id=tenant_id, user_id=u.id, branch_id=bid))
        await db.flush()
        await db.refresh(u)
        return await self._to_dto(db, tenant_id=tenant_id, u=u)

    async def update_user(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        target_user_id: uuid.UUID,
        fields_set: set[str],
        full_name: Optional[str],
        phone: Optional[str],
        role: Optional[str],
        is_active: Optional[bool],
        password: Optional[str],
    ) -> UserSummaryDTO:
        u = (
            await db.execute(
                select(User).where(User.tenant_id == tenant_id, User.id == target_user_id)
            )
        ).scalar_one_or_none()
        if u is None:
            raise UserMgmtNotFoundError("User not found in tenant.")

        will_lose_admin = u.role == "RESTAURANT_ADMIN" and u.is_active and (
            ("role" in fields_set and role != "RESTAURANT_ADMIN")
            or ("is_active" in fields_set and is_active is False)
        )
        if will_lose_admin:
            others = int(
                (
                    await db.execute(
                        select(func.count(User.id)).where(
                            User.tenant_id == tenant_id,
                            User.role == "RESTAURANT_ADMIN",
                            User.is_active.is_(True),
                            User.id != u.id,
                        )
                    )
                ).scalar() or 0
            )
            if others == 0:
                raise UserMgmtConflictError("Cannot deactivate or demote the last active RESTAURANT_ADMIN.")

        if "full_name" in fields_set and full_name is not None:
            u.full_name = full_name.strip()
        if "phone" in fields_set:
            u.phone = phone.strip() if phone and phone.strip() else None
        if "role" in fields_set and role is not None:
            u.role = role
        if "is_active" in payload_set(fields_set) and is_active is not None:
            u.is_active = is_active
        if "password" in fields_set and password is not None:
            u.hashed_password = await hash_password_async(password)

        await db.flush()
        await db.refresh(u)
        return await self._to_dto(db, tenant_id=tenant_id, u=u)

    async def assign_branches(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        target_user_id: uuid.UUID,
        branch_ids: list[uuid.UUID],
    ) -> UserSummaryDTO:
        u = (
            await db.execute(
                select(User).where(User.tenant_id == tenant_id, User.id == target_user_id)
            )
        ).scalar_one_or_none()
        if u is None:
            raise UserMgmtNotFoundError("User not found in tenant.")
        verified = await self._verify_branches(db, tenant_id=tenant_id, branch_ids=branch_ids)
        await db.execute(
            delete(UserBranchAssignment).where(
                UserBranchAssignment.tenant_id == tenant_id,
                UserBranchAssignment.user_id == u.id,
            )
        )
        for bid in verified:
            db.add(UserBranchAssignment(tenant_id=tenant_id, user_id=u.id, branch_id=bid))
        await db.flush()
        await db.refresh(u)
        return await self._to_dto(db, tenant_id=tenant_id, u=u)


def payload_set(s: set[str]) -> set[str]:
    return s


default_user_management_service = UserManagementService()
