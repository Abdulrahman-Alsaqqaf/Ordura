"""An order follows what the cashier did with it, also when the delivery app never reports back."""

import os

os.environ.setdefault("ENVIRONMENT", "testing")

import pytest
from sqlalchemy import create_engine, select, text

from backend.app.models.order_models import Order
from backend.app.services.order_query_service import _IS_WITH_RESTAURANT, _SHOWN_STATUS, _STATUS_CONFLICT

# app status, cashier status, status shown, listed as current on the cashier screen
CASES = [
    ("NEW", "PENDING_RESTAURANT", "NEW", True),
    ("NEW", None, "NEW", True),
    ("NEW", "ACCEPTED", "PREPARING", True),
    ("NEW", "PREPARING", "PREPARING", True),
    ("NEW", "READY_FOR_PICKUP", "READY", True),
    ("NEW", "HANDED_TO_COURIER", "OUT_FOR_DELIVERY", False),
    ("NEW", "REJECTED", "CANCELLED", False),
    ("NEW", "CANCELLED_EXCEPTION", "CANCELLED", False),
    ("DELIVERED", "HANDED_TO_COURIER", "DELIVERED", False),
    # Opening the cashier screen lists it as pending, so the overview counts it before that too.
    ("DELIVERED", None, "DELIVERED", True),
    ("DELIVERED", "PENDING_RESTAURANT", "DELIVERED", True),
    ("CANCELLED", "PENDING_RESTAURANT", "CANCELLED", False),
    ("CANCELLED", "PREPARING", "CANCELLED", True),  # the cashier still has to stop the kitchen
]


@pytest.mark.parametrize("app_status, cashier_status, shown, current", CASES)
def test_order_status_and_current_count_follow_the_cashier(app_status, cashier_status, shown, current):
    with create_engine("sqlite://").connect() as db:
        db.execute(text("CREATE TABLE orders (id TEXT, tenant_id TEXT, status TEXT)"))
        db.execute(
            text("CREATE TABLE order_operations_states (tenant_id TEXT, order_id TEXT, operational_status TEXT)")
        )
        db.execute(text("INSERT INTO orders VALUES ('o', 't', :s)"), {"s": app_status})
        if cashier_status:
            db.execute(text("INSERT INTO order_operations_states VALUES ('t', 'o', :s)"), {"s": cashier_status})
        assert db.execute(select(_SHOWN_STATUS).select_from(Order)).scalar_one() == shown
        assert len(db.execute(select(Order.status).where(_IS_WITH_RESTAURANT)).all()) == int(current)


# app status, cashier status, stored flag, conflict people see
CONFLICTS = [
    ("DELIVERED", "REJECTED", False, True),
    ("OUT_FOR_DELIVERY", "CANCELLED_EXCEPTION", False, True),
    ("CANCELLED", "HANDED_TO_COURIER", False, True),
    ("DELIVERED", "PENDING_RESTAURANT", False, True),
    ("NEW", "HANDED_TO_COURIER", False, False),
    ("CANCELLED", "REJECTED", False, False),
    ("CANCELLED", "PREPARING", False, False),
    ("OUT_FOR_DELIVERY", "READY_FOR_PICKUP", False, False),
    ("DELIVERED", None, False, False),
    ("NEW", None, True, True),
]


@pytest.mark.parametrize("app_status, cashier_status, stored, conflict", CONFLICTS)
def test_conflict_flag_compares_the_restaurant_with_the_app(app_status, cashier_status, stored, conflict):
    with create_engine("sqlite://").connect() as db:
        db.execute(text("CREATE TABLE orders (id TEXT, tenant_id TEXT, status TEXT, status_conflict BOOLEAN)"))
        db.execute(
            text("CREATE TABLE order_operations_states (tenant_id TEXT, order_id TEXT, operational_status TEXT)")
        )
        db.execute(text("INSERT INTO orders VALUES ('o', 't', :s, :c)"), {"s": app_status, "c": stored})
        if cashier_status:
            db.execute(text("INSERT INTO order_operations_states VALUES ('t', 'o', :s)"), {"s": cashier_status})
        # Both filter values must agree with the flag, so no order falls out of both lists.
        for wanted in (True, False):
            rows = db.execute(select(Order.status).where(_STATUS_CONFLICT.is_(wanted))).all()
            assert len(rows) == int(conflict is wanted)
