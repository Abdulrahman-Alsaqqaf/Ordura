"""
Focused offline unit tests for Product Slices S1 (Dynamic Permissions)
and S2 (Order Operations Lifecycle) under unified `ADR-008`.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

import pytest

from backend.app.models.order_ops_models import OrderOperationEvent, OrderOperationsState
from backend.app.models.permission_models import ALL_PERMISSION_KEYS, INITIAL_PERMISSION_KEYS
from backend.app.services.order_ops_service import (
    ALLOWED_OPS_TRANSITIONS,
    REQUIRED_PERMISSION_BY_TARGET,
    OrderOpsInvalidTransitionError,
    OrderOpsService,
    OrderOpsValidationError,
    compute_acceptance_sla,
    validate_transition_rule,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.permission_service import (
    OverrideRule,
    PermissionDeniedError,
    PermissionService,
    PermissionValidationError,
    evaluate_effective_permissions,
)
from backend.app.services.settlement_service import SettlementValidationError, normalize_money

pytestmark = pytest.mark.structural


def test_s1_initial_permission_keys_exact_eleven() -> None:
    assert INITIAL_PERMISSION_KEYS == {
        "orders.read",
        "orders.accept",
        "orders.reject",
        "orders.update_status",
        "catalog.manage_prices",
        "catalog.manage_inventory",
        "catalog.manage_promotions",
        "settlements.read",
        "reports.read",
        "users.manage",
        "permissions.manage",
    }


def test_cashier_never_holds_settlement_permissions_even_with_stored_overrides() -> None:
    branch = uuid.uuid4()
    keys = [key for key in ALL_PERMISSION_KEYS if key.startswith("settlements.")]
    overrides = [OverrideRule(key, scope, True) for key in keys for scope in (None, branch)]
    assert len(keys) == 4

    def effective(role: str) -> frozenset[str]:
        return evaluate_effective_permissions(
            role=role, assigned_branch_ids=[branch], overrides=overrides, branch_id=branch
        )

    assert effective("CASHIER") == {"orders.read"}
    assert effective("BRANCH_SUPERVISOR") == {"orders.read", *keys}


@pytest.mark.asyncio
async def test_granting_a_settlement_permission_to_a_cashier_is_refused(monkeypatch) -> None:
    service = PermissionService()
    monkeypatch.setattr(
        service, "_get_tenant_user", AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4(), role="CASHIER"))
    )
    with pytest.raises(PermissionValidationError):
        await service.upsert_user_permission(
            AsyncMock(),
            tenant_id=uuid.uuid4(),
            actor_user_id=uuid.uuid4(),
            target_user_id=uuid.uuid4(),
            permission_key="settlements.read",
            branch_id=None,
            is_granted=True,
        )


def test_s1_dynamic_permission_precedence_and_isolation() -> None:
    branch_a = uuid.uuid4()
    branch_b = uuid.uuid4()

    # 1. PLATFORM_SUPER_ADMIN always receives empty set
    assert (
        evaluate_effective_permissions(
            role="PLATFORM_SUPER_ADMIN",
            assigned_branch_ids=[branch_a],
            overrides=[OverrideRule("orders.read", None, True)],
            branch_id=branch_a,
        )
        == frozenset()
    )

    # 2. RESTAURANT_ADMIN gets all 11 by default; explicit branch deny overrides default
    admin_b = evaluate_effective_permissions(
        role="RESTAURANT_ADMIN",
        assigned_branch_ids=[],
        overrides=[OverrideRule("catalog.manage_prices", branch_b, False)],
        branch_id=branch_b,
    )
    assert "orders.accept" in admin_b
    assert "catalog.manage_prices" not in admin_b
    admin_a = evaluate_effective_permissions(
        role="RESTAURANT_ADMIN",
        assigned_branch_ids=[],
        overrides=[OverrideRule("catalog.manage_prices", branch_b, False)],
        branch_id=branch_a,
    )
    assert "catalog.manage_prices" in admin_a

    # 3. BRANCH_SUPERVISOR defaults strictly to orders.read on assigned branches ONLY
    assert (
        evaluate_effective_permissions(
            role="BRANCH_SUPERVISOR",
            assigned_branch_ids=[branch_a],
            overrides=[OverrideRule("orders.accept", branch_b, True)],
            branch_id=branch_b,
        )
        == frozenset()
    )

    # 4. Precedence: branch override > tenant-wide override > role default
    sup_a = evaluate_effective_permissions(
        role="BRANCH_SUPERVISOR",
        assigned_branch_ids=[branch_a],
        overrides=[
            OverrideRule("orders.accept", None, True),
            OverrideRule("orders.reject", None, False),
            OverrideRule("orders.reject", branch_a, True),
            OverrideRule("orders.update_status", branch_a, True),
        ],
        branch_id=branch_a,
    )
    assert {"orders.read", "orders.accept", "orders.reject", "orders.update_status"} <= sup_a


def test_s2_valid_and_invalid_operational_transitions() -> None:
    # Happy path terminating at HANDED_TO_COURIER
    assert validate_transition_rule(
        current_status="PENDING_RESTAURANT", target_status="ACCEPTED", reason=None
    ) is None
    assert validate_transition_rule(
        current_status="ACCEPTED", target_status="PREPARING", reason=None
    ) is None
    assert validate_transition_rule(
        current_status="PREPARING", target_status="READY_FOR_PICKUP", reason=None
    ) is None
    assert validate_transition_rule(
        current_status="READY_FOR_PICKUP", target_status="HANDED_TO_COURIER", reason=None
    ) is None

    for current, target in [
        ("PENDING_RESTAURANT", "ACCEPTED"), ("ACCEPTED", "PREPARING"),
        ("PREPARING", "READY_FOR_PICKUP"), ("READY_FOR_PICKUP", "HANDED_TO_COURIER"),
    ]:
        with pytest.raises(OrderOpsInvalidTransitionError):
            validate_transition_rule(current_status=current, target_status=target,
                                     reason=None, order_status="CANCELLED")

    # Rejection & post-accept exceptional cancel require non-empty reason
    assert (
        validate_transition_rule(
            current_status="PENDING_RESTAURANT",
            target_status="REJECTED",
            reason="  Out of stock  ",
        )
        == "Out of stock"
    )
    assert (
        validate_transition_rule(
            current_status="ACCEPTED",
            target_status="CANCELLED_EXCEPTION",
            reason="Kitchen power outage",
        )
        == "Kitchen power outage"
    )
    with pytest.raises(OrderOpsValidationError):
        validate_transition_rule(
            current_status="PENDING_RESTAURANT", target_status="REJECTED", reason="   "
        )
    with pytest.raises(OrderOpsValidationError):
        validate_transition_rule(
            current_status="PREPARING", target_status="CANCELLED_EXCEPTION", reason=None
        )

    # Disallowed jumps, backwards, and terminal mutations
    for cur, tgt in (
        ("PENDING_RESTAURANT", "PREPARING"),
        ("PENDING_RESTAURANT", "HANDED_TO_COURIER"),
        ("PENDING_RESTAURANT", "CANCELLED_EXCEPTION"),
        ("ACCEPTED", "REJECTED"),
        ("ACCEPTED", "HANDED_TO_COURIER"),
        ("PREPARING", "ACCEPTED"),
        ("HANDED_TO_COURIER", "CANCELLED_EXCEPTION"),
        ("HANDED_TO_COURIER", "PREPARING"),
        ("REJECTED", "ACCEPTED"),
        ("CANCELLED_EXCEPTION", "PREPARING"),
    ):
        with pytest.raises(OrderOpsInvalidTransitionError):
            validate_transition_rule(current_status=cur, target_status=tgt, reason="override")

    # Every terminal status has zero outgoing transitions
    for terminal in ("HANDED_TO_COURIER", "REJECTED", "CANCELLED_EXCEPTION"):
        assert ALLOWED_OPS_TRANSITIONS[terminal] == frozenset()

    # Exact permission mapping exists for every reachable target
    assert set(REQUIRED_PERMISSION_BY_TARGET.keys()) == {
        "ACCEPTED",
        "REJECTED",
        "PREPARING",
        "READY_FOR_PICKUP",
        "HANDED_TO_COURIER",
        "CANCELLED_EXCEPTION",
    }


class _Result:
    def __init__(self, value: object) -> None:
        self._value = value

    def one_or_none(self) -> object:
        return self._value

    scalar_one = one_or_none


class _TransitionSession:
    """Answers the order, state and partner-status reads of one transition in order."""

    def __init__(self, order_row: tuple[object, ...], state: OrderOperationsState) -> None:
        self._answers = [_Result(order_row), _Result(state), _Result("PENDING_CONFIRMATION")]
        self.added: list[OrderOperationEvent] = []

    async def execute(self, _statement: object) -> _Result:
        return self._answers.pop(0)

    def add(self, row: OrderOperationEvent) -> None:
        row.id = uuid.uuid4()
        self.added.append(row)

    async def flush(self) -> None: ...

    async def refresh(self, _row: object) -> None: ...


@pytest.mark.parametrize(
    ("start", "target", "expected_steps"),
    [
        ("PENDING_RESTAURANT", "ACCEPTED", ["ACCEPTED", "PREPARING"]),
        ("ACCEPTED", "PREPARING", ["PREPARING"]),
        ("PREPARING", "READY_FOR_PICKUP", ["READY_FOR_PICKUP"]),
    ],
)
def test_s2_accepting_an_order_sends_it_straight_to_the_kitchen(
    monkeypatch: pytest.MonkeyPatch, start: str, target: str, expected_steps: list[str]
) -> None:
    now = datetime.now(timezone.utc)
    tenant_id, order_id, branch_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    state = OrderOperationsState(
        tenant_id=tenant_id, order_id=order_id, branch_id=branch_id,
        operational_status=start, version=4, accept_deadline_at=now, updated_at=now,
    )
    session = _TransitionSession((order_id, branch_id, "WSL-1"), state)
    service = OrderOpsService()

    async def _already_enrolled(*_args: object, **_kwargs: object) -> None: ...

    monkeypatch.setattr(service, "enroll_missing_orders", _already_enrolled)
    dto, event, is_replay = asyncio.run(
        service.apply_transition(
            session,  # type: ignore[arg-type]
            tenant_id=tenant_id, order_id=order_id, actor_user_id=uuid.uuid4(),
            target_status=target, expected_version=4, reason=None,
            idempotency_key=None, sla_seconds=300,
        )
    )

    assert [row.to_status for row in session.added] == expected_steps
    assert [row.from_status for row in session.added] == [start, *expected_steps[:-1]]
    assert [row.version_after for row in session.added] == [5 + i for i in range(len(expected_steps))]
    assert dto.operational_status == expected_steps[-1]
    assert dto.version == 4 + len(expected_steps)
    assert event is not None and event.to_status == target and is_replay is False
    assert (dto.accepted_at is not None) == (target == "ACCEPTED")
    assert (dto.preparing_started_at is not None) == ("PREPARING" in expected_steps)


def test_s2_sla_delay_alert_never_auto_rejects() -> None:
    base = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
    deadline = base + timedelta(seconds=300)

    before = compute_acceptance_sla(
        operational_status="PENDING_RESTAURANT",
        accept_deadline_at=deadline,
        now_utc=base + timedelta(seconds=120),
    )
    assert not before.is_acceptance_overdue and before.overdue_seconds == 0

    after = compute_acceptance_sla(
        operational_status="PENDING_RESTAURANT",
        accept_deadline_at=deadline,
        now_utc=base + timedelta(seconds=425),
    )
    assert after.is_acceptance_overdue and after.overdue_seconds == 125

    accepted = compute_acceptance_sla(
        operational_status="ACCEPTED",
        accept_deadline_at=deadline,
        now_utc=base + timedelta(seconds=900),
    )
    assert not accepted.is_acceptance_overdue and accepted.overdue_seconds == 0


def _caller(role: str, *branches: uuid.UUID) -> TenantDashboardPrincipal:
    return TenantDashboardPrincipal(
        user_id=uuid.uuid4(), tenant_id=uuid.uuid4(), role=role, email="caller@ordura.example",
        assigned_branch_ids=frozenset(branches),
    )


def _service(monkeypatch, *overrides: OverrideRule, target=None, target_branches=()) -> PermissionService:
    service = PermissionService()
    monkeypatch.setattr(service, "load_user_overrides", AsyncMock(return_value=list(overrides)))
    monkeypatch.setattr(service, "load_assigned_branch_ids", AsyncMock(return_value=frozenset(target_branches)))
    monkeypatch.setattr(service, "_get_tenant_user", AsyncMock(return_value=target))
    return service


async def test_permitted_branches_follow_branch_denials_for_staff_and_managers(monkeypatch) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    deny_b = OverrideRule("orders.read", b, False)
    branches = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: [a, b]))))

    assert await _service(monkeypatch).permitted_branch_ids(None, _caller("RESTAURANT_ADMIN"), "orders.read") is None
    for caller in (_caller("RESTAURANT_ADMIN"), _caller("CASHIER", a, b)):
        assert await _service(monkeypatch, deny_b).permitted_branch_ids(branches, caller, "orders.read") == {a}
    grant = OverrideRule("settlements.read", None, True)
    assert await _service(monkeypatch, grant).permitted_branch_ids(None, _caller("CASHIER", a), "settlements.read") == set()


async def test_staff_cannot_give_access_they_do_not_hold(monkeypatch) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    caller = _caller("BRANCH_SUPERVISOR", a)
    held = OverrideRule("orders.accept", a, True)

    async def change(target_role="CASHIER", target_id=None, branches=(a,), key="orders.accept", scope=a, gives=True):
        target = SimpleNamespace(id=target_id or uuid.uuid4(), role=target_role)
        await _service(monkeypatch, held, target=target, target_branches=branches).assert_may_change_permission(
            None, caller, target_user_id=target.id, permission_key=key, branch_id=scope, gives_access=gives)

    await change()
    await change(key="orders.reject", gives=False)
    for beyond in (
        {"target_role": "RESTAURANT_ADMIN", "gives": False},
        {"target_id": caller.user_id},
        {"branches": (a, b)},
        {"key": "orders.reject"},
        {"scope": None},  # held in one branch, given in all of them
    ):
        with pytest.raises(PermissionDeniedError):
            await change(**beyond)


async def test_a_manager_without_the_right_does_not_count_against_lockout() -> None:
    target, denied = uuid.uuid4(), uuid.uuid4()
    rows = iter([[target, denied], [denied]])
    db = SimpleNamespace(execute=AsyncMock(side_effect=lambda _: SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda found=next(rows): found))))
    assert await PermissionService().count_other_managing_admins(
        db, tenant_id=uuid.uuid4(), excluded_user_id=target) == 0


def test_an_amount_beyond_the_ledger_column_is_a_validation_error() -> None:
    assert normalize_money(Decimal("99999999999.999"), "amount") == Decimal("99999999999.999")
    for value in ("100000000000", "-1e30"):
        with pytest.raises(SettlementValidationError):
            normalize_money(Decimal(value), "amount")


@pytest.mark.parametrize("target", ["ACCEPTED", "REJECTED"])
def test_s2_idempotency_key_replays_only_the_same_transition(
    monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """The key is read after the row lock: a retry that overlaps the first request must find its event."""
    now = datetime.now(timezone.utc)
    tenant_id, order_id, branch_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    state = OrderOperationsState(
        tenant_id=tenant_id, order_id=order_id, branch_id=branch_id,
        operational_status="PREPARING", version=3, accept_deadline_at=now, updated_at=now,
    )
    first = OrderOperationEvent(
        id=uuid.uuid4(), tenant_id=tenant_id, order_id=order_id, branch_id=branch_id,
        from_status="PENDING_RESTAURANT", to_status="ACCEPTED", idempotency_key="tap-1",
        version_after=2, occurred_at=now,
    )
    statements: list[str] = []

    class Session:
        async def execute(self, statement: object) -> object:
            statements.append(str(statement))
            answer = [(order_id, branch_id, "WSL-1"), state, first][len(statements) - 1]
            result = _Result(answer)
            result.scalar_one_or_none = result.one_or_none  # type: ignore[attr-defined]
            return result

    service = OrderOpsService()

    async def _already_enrolled(*_args: object, **_kwargs: object) -> None: ...

    monkeypatch.setattr(service, "enroll_missing_orders", _already_enrolled)
    call = service.apply_transition(
        Session(),  # type: ignore[arg-type]
        tenant_id=tenant_id, order_id=order_id, actor_user_id=uuid.uuid4(),
        target_status=target, expected_version=1, reason="r", idempotency_key="tap-1", sla_seconds=300,
    )
    if target == "ACCEPTED":
        dto, event, is_replay = asyncio.run(call)
        assert is_replay is True and event is not None and event.id == first.id
        assert (dto.operational_status, dto.version) == ("PREPARING", 3)
    else:
        with pytest.raises(OrderOpsInvalidTransitionError, match="idempotency key"):
            asyncio.run(call)
    assert "FOR UPDATE" in statements[1]
