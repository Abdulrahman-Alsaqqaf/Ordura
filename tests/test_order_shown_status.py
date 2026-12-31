"""An order follows what the cashier did with it, also when the delivery app never reports back."""

import os

os.environ.setdefault("ENVIRONMENT", "testing")

import pytest
from sqlalchemy import create_engine, select, text

from backend.app.models.order_models import Order
from backend.app.services.order_query_service import _IS_WITH_RESTAURANT, _SHOWN_STATUS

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
    ("DELIVERED", None, "DELIVERED", False),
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
