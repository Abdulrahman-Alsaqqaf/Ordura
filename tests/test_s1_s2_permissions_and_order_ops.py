"""
Focused offline unit tests for Product Slices S1 (Dynamic Permissions)
and S2 (Order Operations Lifecycle) under unified `ADR-008`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest

from backend.app.models.permission_models import INITIAL_PERMISSION_KEYS
from backend.app.services.order_ops_service import (
    ALLOWED_OPS_TRANSITIONS,
    REQUIRED_PERMISSION_BY_TARGET,
    OrderOpsInvalidTransitionError,
    OrderOpsValidationError,
    compute_acceptance_sla,
    validate_transition_rule,
)
from backend.app.services.permission_service import (
    OverrideRule,
    evaluate_effective_permissions,
)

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
