"""
Focused Offline Unit Tests for ORDURA Slice S5 + Parallel `CASHIER` Role + Pre-S5 Rules.
Zero PostgreSQL required.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid

import pytest

from backend.app.services.catalog_pricing_service import (
    CatalogPricingService,
    CatalogS5ValidationError,
    compute_bulk_price_decision,
    normalize_iso_currency,
    normalize_price,
)
from backend.app.services.permission_service import (
    OverrideRule,
    evaluate_effective_permissions,
)


def test_normalize_price_exact_decimal_and_rejections():
    assert normalize_price(Decimal("1500.5")) == Decimal("1500.500")
    assert normalize_price(Decimal("0")) == Decimal("0.000")
    assert normalize_price(Decimal("600.123")) == Decimal("600.123")
    with pytest.raises(CatalogS5ValidationError):
        normalize_price(Decimal("-0.001"))
    with pytest.raises(CatalogS5ValidationError):
        normalize_price(Decimal("1.2345"))
    with pytest.raises(CatalogS5ValidationError):
        normalize_price(Decimal("NaN"))
    with pytest.raises(CatalogS5ValidationError):
        normalize_price(Decimal("Infinity"))


def test_normalize_iso_currency_accepts_yer_and_iso_codes_only():
    assert normalize_iso_currency("yer") == "YER"
    assert normalize_iso_currency(" sar ") == "SAR"
    assert normalize_iso_currency("USD") == "USD"
    for bad in ("", "YR", "YERR", "123", "Y$R", "يمن"):
        with pytest.raises(CatalogS5ValidationError):
            normalize_iso_currency(bad)


def test_apply_to_all_preserves_locked_override_without_force_and_skips_unmapped():
    # Unmapped partner is ALWAYS skipped regardless of force_override
    act, price, reason = compute_bulk_price_decision(
        base_price=Decimal("500.000"),
        currency="YER",
        is_mapped=False,
        existing_override_price=None,
        existing_is_locked=False,
        force_override=False,
    )
    assert act == "SKIP_UNMAPPED"
    assert price is None
    assert "Catalog Mapping" in reason

    act2, price2, _ = compute_bulk_price_decision(
        base_price=Decimal("500.000"),
        currency="YER",
        is_mapped=False,
        existing_override_price=Decimal("600.000"),
        existing_is_locked=True,
        force_override=True,
    )
    assert act2 == "SKIP_UNMAPPED"
    assert price2 is None

    # Locked override preserved when force_override=False (default)
    act3, price3, _ = compute_bulk_price_decision(
        base_price=Decimal("500.000"),
        currency="YER",
        is_mapped=True,
        existing_override_price=Decimal("650.000"),
        existing_is_locked=True,
        force_override=False,
    )
    assert act3 == "SKIP_LOCKED_OVERRIDE"
    assert price3 == Decimal("650.000")

    # Locked override replaced ONLY when force_override=True
    act4, price4, reason4 = compute_bulk_price_decision(
        base_price=Decimal("500.000"),
        currency="YER",
        is_mapped=True,
        existing_override_price=Decimal("650.000"),
        existing_is_locked=True,
        force_override=True,
    )
    assert act4 == "APPLY_UPDATE"
    assert price4 == Decimal("500.000")
    assert "Force Override" in reason4

    # Unlocked override updated cleanly
    act5, price5, _ = compute_bulk_price_decision(
        base_price=Decimal("500.000"),
        currency="YER",
        is_mapped=True,
        existing_override_price=Decimal("600.000"),
        existing_is_locked=False,
        force_override=False,
    )
    assert act5 == "APPLY_UPDATE"
    assert price5 == Decimal("500.000")

    # Missing override row created for mapped partner
    act6, price6, _ = compute_bulk_price_decision(
        base_price=Decimal("500.000"),
        currency="YER",
        is_mapped=True,
        existing_override_price=None,
        existing_is_locked=False,
        force_override=False,
    )
    assert act6 == "APPLY_CREATE"
    assert price6 == Decimal("500.000")


def test_promotion_validation_enforces_bounds_and_zero_discount_bearer_fields():
    svc = CatalogPricingService()
    now = datetime.now(timezone.utc)
    later = now + timedelta(days=3)

    val, cur, s_utc, e_utc = svc._validate_promo_rules(
        discount_type="PERCENTAGE",
        discount_value=Decimal("15"),
        currency=None,
        starts_at=now,
        ends_at=later,
    )
    assert val == Decimal("15.000")
    assert cur is None
    assert e_utc > s_utc

    val2, cur2, _, _ = svc._validate_promo_rules(
        discount_type="FIXED_AMOUNT",
        discount_value=Decimal("250.5"),
        currency="yer",
        starts_at=now,
        ends_at=later,
    )
    assert val2 == Decimal("250.500")
    assert cur2 == "YER"

    # End before start rejected
    with pytest.raises(CatalogS5ValidationError):
        svc._validate_promo_rules(
            discount_type="PERCENTAGE",
            discount_value=Decimal("10"),
            currency=None,
            starts_at=later,
            ends_at=now,
        )
    # Percentage > 100 rejected
    with pytest.raises(CatalogS5ValidationError):
        svc._validate_promo_rules(
            discount_type="PERCENTAGE",
            discount_value=Decimal("100.001"),
            currency=None,
            starts_at=now,
            ends_at=later,
        )
    # Fixed amount without currency rejected
    with pytest.raises(CatalogS5ValidationError):
        svc._validate_promo_rules(
            discount_type="FIXED_AMOUNT",
            discount_value=Decimal("100"),
            currency=None,
            starts_at=now,
            ends_at=later,
        )
    # Zero discount rejected
    with pytest.raises(CatalogS5ValidationError):
        svc._validate_promo_rules(
            discount_type="PERCENTAGE",
            discount_value=Decimal("0"),
            currency=None,
            starts_at=now,
            ends_at=later,
        )

    # Confirm zero discount-bearer / funding columns on Promotion model
    from backend.app.models.catalog_pricing_models import Promotion

    cols = set(Promotion.__table__.c.keys())
    for forbidden in ("discount_bearer", "funded_by", "commission_split", "platform_share", "restaurant_share"):
        assert forbidden not in cols


def test_cashier_role_default_permissions_and_dynamic_toggle_isolation():
    branch_a = uuid.uuid4()
    branch_b = uuid.uuid4()

    # Default CASHIER gets strictly orders.read on assigned branch, empty on unassigned branch
    assert evaluate_effective_permissions(
        role="CASHIER",
        assigned_branch_ids=[branch_a],
        overrides=[],
        branch_id=branch_a,
    ) == frozenset({"orders.read"})

    assert evaluate_effective_permissions(
        role="CASHIER",
        assigned_branch_ids=[branch_a],
        overrides=[],
        branch_id=branch_b,
    ) == frozenset()

    # Granting catalog.manage_inventory enables availability toggle WITHOUT granting prices/promotions
    eff = evaluate_effective_permissions(
        role="CASHIER",
        assigned_branch_ids=[branch_a],
        overrides=[
            OverrideRule(
                permission_key="catalog.manage_inventory",
                branch_id=None,
                is_granted=True,
            ),
            OverrideRule(
                permission_key="orders.accept",
                branch_id=branch_a,
                is_granted=True,
            ),
        ],
        branch_id=branch_a,
    )
    assert eff == frozenset({"orders.read", "orders.accept", "catalog.manage_inventory"})
    assert "catalog.manage_prices" not in eff
    assert "catalog.manage_promotions" not in eff
    assert "settlements.create" not in eff
    assert "users.manage" not in eff

    # Branch-specific deny overrides tenant-wide grant
    eff_denied = evaluate_effective_permissions(
        role="CASHIER",
        assigned_branch_ids=[branch_a],
        overrides=[
            OverrideRule("catalog.manage_inventory", None, True),
            OverrideRule("catalog.manage_inventory", branch_a, False),
        ],
        branch_id=branch_a,
    )
    assert "catalog.manage_inventory" not in eff_denied
