"""
Pure Deterministic `REV_006` Synthetic Domain Generator (`WS-4A`, Python Standard Library Only).

Generates a complete, 100% reproducible multi-tenant Yemeni restaurant dataset with:
- 2 Tenants (`مطعم ريدان للتراث والمندي` & `مطبخ شيبام الشعبي`) and 3 geographical branches
  (Sana'a, Taiz, Aden) enforcing full multi-tenant & composite-FK boundaries.
- 2 Delivery Partners (`mock_partner_a` = `VERSION` + `EXTERNAL_EVENT_ID`;
  `mock_partner_b` = `UPDATED_AT` + mixed `EXTERNAL_EVENT_ID` / `FALLBACK_FINGERPRINT`).
- 20 Canonical `menu_items` spanning 6 distinct AI demand archetypes (`best_seller`,
  `growing`, `declining`, `periodic`, `low_demand`, `high_value_low_freq`) plus
  `partner_menu_item_mappings` covering both `EXTERNAL_ID` and `NORMALIZED_NAME` (`OAD-01`
  / `P3-BP-3` exclusivity) and realistic unmapped partner items (`menu_item_id = NULL`).
- Intentional basket co-occurrence pairs for Menu Intelligence & bundle recommendations.
- Whole-integer Yemeni Rial (`YER`) pricing across all items, modifiers, discounts, fees,
  and totals (zero fractional rials, exact arithmetic, exact `content_hash v1`).
- 4 Labeled anomalies recorded strictly as sidecar ground-truth labels without altering
  any `REV_006` table schema.

Strict Guardrails:
- ZERO disk I/O, ZERO database/network access, ZERO external pip dependencies.
- ZERO imports from `intake_service`, `workers/*`, `order_management_service`,
  `FastAPI`, `SQLAlchemy`, or `Pydantic`.
- ZERO bare `assert` statements (`python -O` / `F-16` safe).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import random
import re
from typing import Any
import unicodedata
import uuid

from backend.app.ml.synthetic.generator_config import (
    SyntheticGeneratorConfig,
    ensure_utc_millisecond_precision,
    format_utc_ms_iso,
    local_aden_to_utc_ms,
    resolve_aden_timezone,
    validate_whole_yer_amount,
)

# =============================================================================
# 1. Pure Standard-Library `OAD-01` Normalization & `Canonical Order Model v1.1` Hashing
# =============================================================================

_ALLOWED_CF_CHARS: frozenset[str] = frozenset({"\u200c", "\u200d"})
_PERMITTED_WS_CHARS: frozenset[str] = frozenset(
    {" ", "\t", "\n", "\r", "\v", "\f", "\u0085", "\u00a0"}
)
_WS_CATEGORIES: frozenset[str] = frozenset({"Zs", "Zl", "Zp"})
_MULTI_SPACE_RE = re.compile(r" +")

# T53 forbidden real-world vendor / email markers (`seed_phase2_mvp_fixtures.py` parity)
FORBIDDEN_T53_MARKERS: tuple[str, ...] = (
    "jahez",
    "hungerstation",
    "talabat",
    "deliveroo",
    "uber_eats",
    "ubereats",
    "careem",
    "toyou",
    "mrsool",
    "gmail.com",
    "outlook.com",
    "hotmail.com",
    "yahoo.com",
)

PARTNER_A_RAW_STATUS_BY_CANONICAL: dict[str, str] = {
    "NEW": "ORDER_CREATED",
    "PENDING_CONFIRMATION": "STORE_ACCEPTED",
    "PREPARING": "KITCHEN_PREPARING",
    "READY": "READY_FOR_COURIER",
    "OUT_FOR_DELIVERY": "COURIER_PICKED_UP",
    "DELIVERED": "DELIVERED_TO_CUSTOMER",
    "CANCELLED": "ORDER_CANCELLED",
}

PARTNER_B_RAW_STATUS_BY_CANONICAL: dict[str, str] = {
    "NEW": "10_NEW",
    "PENDING_CONFIRMATION": "20_CONFIRMED",
    "PREPARING": "30_COOKING",
    "READY": "40_PACKED",
    "OUT_FOR_DELIVERY": "50_ON_WAY",
    "DELIVERED": "60_DROPPED_OFF",
    "CANCELLED": "99_VOIDED",
}

ITEM_ARCHETYPES: tuple[str, ...] = (
    "best_seller",
    "growing",
    "declining",
    "periodic",
    "low_demand",
    "high_value_low_freq",
)


def pure_normalize_catalog_item_name(raw: str) -> str:
    """
    Pure stdlib 8-step `OAD-01` catalog item name normalizer matching
    `backend.app.services.catalog_normalization.normalize_catalog_item_name`.
    """
    if not isinstance(raw, str):
        raise ValueError("Catalog item name must be a string.")
    text = unicodedata.normalize("NFC", raw)
    chars: list[str] = []
    for ch in text:
        if ch in _PERMITTED_WS_CHARS or unicodedata.category(ch) in _WS_CATEGORIES:
            chars.append(" ")
        else:
            chars.append(ch)
    collapsed = _MULTI_SPACE_RE.sub(" ", "".join(chars)).strip(" ")
    for ch in collapsed:
        cat = unicodedata.category(ch)
        if ch == "\x00" or cat == "Cc" or cat == "Cs":
            raise ValueError(f"Catalog item name contains forbidden control/surrogate U+{ord(ch):04X}.")
        if cat == "Cf" and ch not in _ALLOWED_CF_CHARS:
            raise ValueError(f"Catalog item name contains forbidden format char U+{ord(ch):04X}.")
    folded = collapsed.casefold()
    if not folded or len(folded) > 255:
        raise ValueError("Normalized catalog item name must be 1..255 characters.")
    return folded


def pure_normalize_external_item_id(raw: str | None) -> str | None:
    """
    Pure stdlib `OAD-01` external item ID normalizer matching
    `backend.app.services.catalog_normalization.normalize_optional_external_item_id`.
    """
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("External item ID must be a string or None.")
    nfc_raw = unicodedata.normalize("NFC", raw)
    for ch in nfc_raw:
        code = ord(ch)
        if code == 0x7F or (0x00 <= code <= 0x1F and ch not in {"\t", "\n", "\r", "\v", "\f"}):
            raise ValueError(f"External item ID contains forbidden control char U+{code:04X}.")
    cleaned = nfc_raw.strip()
    if not cleaned or len(cleaned) > 128:
        raise ValueError("External item ID must be 1..128 chars after boundary trim.")
    for ch in cleaned:
        cat = unicodedata.category(ch)
        if ch == "\x00" or cat in {"Cc", "Cs", "Cf"}:
            raise ValueError(f"External item ID contains forbidden character U+{ord(ch):04X}.")
    return cleaned


def _format_whole_yer_as_3dp(amount: int | None) -> str | None:
    """Formats a whole-integer YER amount as `'XXXX.000'` strictly for canonical hashing & option JSONB."""
    if amount is None:
        return None
    validated = validate_whole_yer_amount(amount, field_name="canonical_hash_money")
    return f"{validated}.000"


@dataclass(frozen=True)
class SyntheticItemOption:
    """Whole-integer YER item modifier option (`price_delta` is an exact whole integer YER)."""

    name: str
    price_delta: int
    quantity: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Option name must be non-empty.")
        validate_whole_yer_amount(self.price_delta, field_name="option.price_delta")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError("Option quantity must be an integer >= 1.")

    def to_order_core_json_dict(self) -> dict[str, Any]:
        """
        Matches `OrderManagementService._serialize_options_for_canonical_json` & `Migration 002`
        `fn_t2_insert_new_order` storage format (`price_delta` serialized as `'600.000'`).
        """
        return {
            "name": self.name,
            "price_delta": f"{self.price_delta}.000",
            "quantity": int(self.quantity),
        }


# =============================================================================
# 2. Immutable `REV_006` Row Dataclasses (Exact Column Parity)
# =============================================================================


@dataclass(frozen=True)
class TenantRow:
    id: uuid.UUID
    name: str
    slug: str
    commercial_registration: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class BranchRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    code: str
    city: str
    district: str | None
    latitude: str | None
    longitude: str | None
    phone: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class DeliveryPartnerRow:
    id: uuid.UUID
    name: str
    code: str
    adapter_name: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class IntegrationRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    source_id: uuid.UUID
    is_active: bool
    clock_skew_suspected: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class BranchPartnerMappingRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    branch_id: uuid.UUID
    integration_id: uuid.UUID
    external_store_id: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class MenuItemRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    canonical_name_en: str | None
    category: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PartnerMenuItemMappingRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    integration_id: uuid.UUID
    external_store_id: str
    external_item_id: str | None
    normalized_name_key: str | None
    menu_item_id: uuid.UUID
    match_method: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class OrderItemRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    order_id: uuid.UUID
    line_no: int
    external_item_id: str | None
    item_name: str
    item_description: str | None
    unit_price: int
    quantity: int
    line_total: int
    options: tuple[SyntheticItemOption, ...] | None
    menu_item_id: uuid.UUID | None


@dataclass(frozen=True)
class OrderRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    branch_id: uuid.UUID
    source_id: uuid.UUID
    integration_id: uuid.UUID
    external_order_id: str
    placed_at: datetime
    source_version: int | None
    source_updated_at: datetime | None
    received_at: datetime
    updated_at: datetime
    status: str
    source_status_raw: str | None
    status_event_time: datetime
    status_received_at: datetime
    status_origin: str
    status_conflict: bool
    currency: str
    total_amount: int
    subtotal_amount: int | None
    discount_total: int | None
    delivery_fee: int | None
    tax_total: int | None
    cancelled_at: datetime | None
    cancel_reason_raw: str | None
    content_hash: str
    content_hash_version: int
    has_quality_warning: bool
    source_extras: dict[str, Any] | None


@dataclass(frozen=True)
class OrderStatusHistoryRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    order_id: uuid.UUID
    origin: str
    actor_user_id: uuid.UUID | None
    status: str
    previous_status: str | None
    source_status_raw: str | None
    mapping_version: int | None
    external_event_id: str | None
    dedup_key: str
    dedup_key_type: str
    event_time: datetime
    received_at: datetime
    clock_skew_ms: int
    applied: bool
    transition_kind: str | None
    ignored_reason: str | None
    raw_event_id: uuid.UUID | None
    job_id: uuid.UUID | None


# =============================================================================
# 3. Sidecar AI Ground-Truth Metadata Structures (Outside `REV_006` Tables)
# =============================================================================


@dataclass(frozen=True)
class ItemArchetypeGroundTruth:
    menu_item_id: uuid.UUID
    tenant_id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    category: str
    archetype: str
    reference_unit_price_yer: int
    expected_signal_summary: str


@dataclass(frozen=True)
class CoOccurrencePairGroundTruth:
    pair_id: str
    tenant_id: uuid.UUID
    anchor_sku: str
    anchor_name_ar: str
    companion_sku: str
    companion_name_ar: str
    conditional_attach_probability: float
    rationale: str


@dataclass(frozen=True)
class SyntheticAnomalyLabelRow:
    anomaly_id: str
    anomaly_type: str
    severity: str
    tenant_id: uuid.UUID
    branch_id: uuid.UUID
    branch_code: str
    source_code: str
    target_sku: str
    start_local_date: str
    end_local_date: str
    expected_metric_impact: str
    description_ar: str


@dataclass(frozen=True)
class SyntheticDataset:
    """Complete in-memory deterministic `REV_006` dataset + AI ground-truth sidecars."""

    config: SyntheticGeneratorConfig
    tenants: tuple[TenantRow, ...]
    branches: tuple[BranchRow, ...]
    delivery_partners: tuple[DeliveryPartnerRow, ...]
    integrations: tuple[IntegrationRow, ...]
    branch_partner_mappings: tuple[BranchPartnerMappingRow, ...]
    menu_items: tuple[MenuItemRow, ...]
    partner_menu_item_mappings: tuple[PartnerMenuItemMappingRow, ...]
    orders: tuple[OrderRow, ...]
    order_items: tuple[OrderItemRow, ...]
    order_status_history: tuple[OrderStatusHistoryRow, ...]
    item_archetypes: tuple[ItemArchetypeGroundTruth, ...]
    co_occurrence_pairs: tuple[CoOccurrencePairGroundTruth, ...]
    anomaly_labels: tuple[SyntheticAnomalyLabelRow, ...]


# =============================================================================
# 4. Pure `content_hash v1` & `FALLBACK_FINGERPRINT` Calculators
# =============================================================================


def compute_pure_order_content_hash_v1(
    *,
    tenant_id: uuid.UUID,
    branch_id: uuid.UUID,
    source_id: uuid.UUID,
    integration_id: uuid.UUID,
    external_order_id: str,
    placed_at: datetime,
    currency: str,
    total_amount: int,
    subtotal_amount: int | None,
    discount_total: int | None,
    delivery_fee: int | None,
    tax_total: int | None,
    items: tuple[OrderItemRow, ...],
) -> str:
    """
    Pure stdlib `content_hash v1` implementation with 100% byte-for-byte parity with
    `OrderManagementService.compute_order_content_hash_v1`.
    """
    if not items:
        raise ValueError("compute_pure_order_content_hash_v1 requires at least 1 order item.")

    canonical_items = [
        {
            "line_no": int(item.line_no),
            "external_item_id": item.external_item_id,
            "item_name": item.item_name,
            "item_description": item.item_description,
            "unit_price": _format_whole_yer_as_3dp(item.unit_price),
            "quantity": int(item.quantity),
            "line_total": _format_whole_yer_as_3dp(item.line_total),
            "options": (
                None
                if item.options is None
                else [opt.to_order_core_json_dict() for opt in item.options]
            ),
        }
        for item in sorted(items, key=lambda i: i.line_no)
    ]

    canonical_payload = {
        "tenant_id": str(tenant_id),
        "branch_id": str(branch_id),
        "source_id": str(source_id),
        "integration_id": str(integration_id),
        "external_order_id": external_order_id,
        "placed_at": format_utc_ms_iso(placed_at),
        "currency": currency,
        "total_amount": _format_whole_yer_as_3dp(total_amount),
        "subtotal_amount": _format_whole_yer_as_3dp(subtotal_amount),
        "discount_total": _format_whole_yer_as_3dp(discount_total),
        "delivery_fee": _format_whole_yer_as_3dp(delivery_fee),
        "tax_total": _format_whole_yer_as_3dp(tax_total),
        "items": canonical_items,
    }
    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_pure_fallback_status_fingerprint(
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    integration_id: uuid.UUID,
    external_order_id: str,
    canonical_status: str,
    event_time: datetime,
) -> str:
    """
    Pure stdlib `FALLBACK_FINGERPRINT` (`S5-D3`) matching
    `OrderManagementService.compute_fallback_status_fingerprint`.
    """
    payload = {
        "tenant_id": str(tenant_id),
        "source_id": str(source_id),
        "integration_id": str(integration_id),
        "external_order_id": external_order_id,
        "canonical_status": canonical_status,
        "event_time": format_utc_ms_iso(event_time),
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# =============================================================================
# 5. Internal Catalog Blueprints & Deterministic UUID Factory
# =============================================================================


@dataclass(frozen=True)
class _CatalogItemBlueprint:
    fixed_id: uuid.UUID
    tenant_key: str
    sku: str
    name_ar: str
    name_en: str
    category: str
    description_ar: str | None
    unit_price_yer: int
    archetype: str
    base_weight: float
    partner_b_match_method: str  # 'EXTERNAL_ID' or 'NORMALIZED_NAME'
    possible_options: tuple[SyntheticItemOption, ...]
    expected_signal_summary: str


@dataclass(frozen=True)
class _UnmappedItemBlueprint:
    tenant_key: str
    partner_a_ext_id: str
    partner_b_ext_id: str | None
    name_ar: str
    description_ar: str | None
    unit_price_yer: int


def _next_deterministic_uuid4(rng: random.Random) -> uuid.UUID:
    """Generates a deterministic RFC-4122 Version-4 UUID from a seeded `random.Random`."""
    return uuid.UUID(int=rng.getrandbits(128), version=4)


_CATALOG_BLUEPRINTS: tuple[_CatalogItemBlueprint, ...] = (
    # ------------------------- Tenant Alpha (13 items) -------------------------
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777701"),
        tenant_key="alpha",
        sku="RAY-MN-001",
        name_ar="مندي دجاج بلدي",
        name_en="Traditional Chicken Mandi",
        category="الأطباق الرئيسية",
        description_ar="نصف دجاج بلدي محمر في التنور مع أرز بسمتي مبهر",
        unit_price_yer=3800,
        archetype="best_seller",
        base_weight=1.35,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("أرز بسمتي إضافي", 800, 1),
            SyntheticItemOption("سحاوق حار إضافي", 200, 1),
        ),
        expected_signal_summary="High steady daily volume across 180 days (except ANOM-02 3-day supply drop on SAN-HDA-01).",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777702"),
        tenant_key="alpha",
        sku="RAY-MN-002",
        name_ar="برمة لحم بلدي",
        name_en="Traditional Lamb Burmah",
        category="الأطباق الرئيسية",
        description_ar="لحم ضأن طازج مطبوخ ببطء بالبهارات اليمنية",
        unit_price_yer=5500,
        archetype="best_seller",
        base_weight=1.20,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("خبز ملوج إضافي", 600, 1),
            SyntheticItemOption("مرق بلدي إضافي", 0, 1),
        ),
        expected_signal_summary="High steady daily revenue anchor; strong co-occurrence with RAY-DR-010.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777703"),
        tenant_key="alpha",
        sku="RAY-MN-003",
        name_ar="زربيان عدني باللحم",
        name_en="Adeni Lamb Zurbian",
        category="الأطباق الرئيسية",
        description_ar="أرز زربيان بالزعفران والبطاطس ولحم الغنم",
        unit_price_yer=5200,
        archetype="growing",
        base_weight=0.78,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("بطاطس زربيان إضافية", 500, 1),
        ),
        expected_signal_summary="Clear upward demand growth (> +110% in final 60 days vs initial 60 days).",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777704"),
        tenant_key="alpha",
        sku="RAY-MN-004",
        name_ar="فحسة لحم بالحلبة",
        name_en="Sanaani Lamb Fahsa",
        category="الأطباق الرئيسية",
        description_ar="فحسة صنعانية بالحلبة المخفوقة في المدرة الحجرية",
        unit_price_yer=3500,
        archetype="declining",
        base_weight=0.95,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(
            SyntheticItemOption("خبز ملوج إضافي", 600, 1),
        ),
        expected_signal_summary="Strong first 110 days followed by ~55% demand drop in last 60 days (prime promo candidate).",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777705"),
        tenant_key="alpha",
        sku="RAY-MN-005",
        name_ar="حنيذ لحم تهامي",
        name_en="Tihami Roast Lamb Haneeth",
        category="الأطباق الرئيسية",
        description_ar="لحم حنيذ مطهو بالمرخ والتنور مع الأرز",
        unit_price_yer=7500,
        archetype="periodic",
        base_weight=0.62,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("عسل سدر جانبي", 1000, 1),
        ),
        expected_signal_summary="Strong weekly Thursday/Friday family peak (> 2.3x weekend vs mid-week).",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777706"),
        tenant_key="alpha",
        sku="RAY-GR-006",
        name_ar="مشاوي مشكلة عائلي",
        name_en="Family Mixed Grill Platter",
        category="المشاوي",
        description_ar="تشكيلة أوصال وكباب وريش مشوية على الفحم تكفي 4 أشخاص",
        unit_price_yer=9500,
        archetype="high_value_low_freq",
        base_weight=0.20,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("حمص ومقبلات إضافية", 900, 1),
        ),
        expected_signal_summary="Highest unit price (9500 YER) with low order frequency.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777707"),
        tenant_key="alpha",
        sku="RAY-GR-007",
        name_ar="كباب صنعاني مشوي",
        name_en="Grilled Sanaani Kebab",
        category="المشاوي",
        description_ar="أسياخ كباب لحم بلدي متبلة ومشوية على الجمر",
        unit_price_yer=3200,
        archetype="declining",
        base_weight=0.72,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(
            SyntheticItemOption("طحينة بلدي", 300, 1),
        ),
        expected_signal_summary="Declining recent-60d demand (-50%+), candidate for weekday reactivation promo.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777708"),
        tenant_key="alpha",
        sku="RAY-SD-008",
        name_ar="سلطة سحاوق بالجبن",
        name_en="Sahawiq Cheese Dip",
        category="الأطباق الجانبية",
        description_ar="طماطم وفلفل طازج مع الجبن البلدي والكزبرة",
        unit_price_yer=700,
        archetype="growing",
        base_weight=0.65,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(),
        expected_signal_summary="Growing side dish with high attach rate to chicken mandi.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777709"),
        tenant_key="alpha",
        sku="RAY-SD-009",
        name_ar="خبز ملوج تنور",
        name_en="Tannour Mulawah Bread",
        category="الأطباق الجانبية",
        description_ar="خبز يمني طازج مخبوز في التنور بالسمن البلدي",
        unit_price_yer=600,
        archetype="best_seller",
        base_weight=1.05,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(
            SyntheticItemOption("حبة البركة والسمسم", 100, 1),
        ),
        expected_signal_summary="High-frequency staple side item with low price.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777710"),
        tenant_key="alpha",
        sku="RAY-DR-010",
        name_ar="شاي عدني بالهيل",
        name_en="Adeni Cardamom Milk Tea",
        category="المشروبات",
        description_ar=None,
        unit_price_yer=500,
        archetype="best_seller",
        base_weight=0.88,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(),
        expected_signal_summary="High-volume beverage strongly paired with RAY-MN-002 (Lamb Burmah).",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777711"),
        tenant_key="alpha",
        sku="RAY-DR-011",
        name_ar="عصير ليمون بالنعناع",
        name_en="Fresh Mint Lemonade",
        category="المشروبات",
        description_ar="ليمون طازج مع أوراق النعناع البلدي",
        unit_price_yer=900,
        archetype="growing",
        base_weight=0.68,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(),
        expected_signal_summary="Upward-trending cold beverage paired with RAY-MN-001 (Chicken Mandi).",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777712"),
        tenant_key="alpha",
        sku="RAY-DS-012",
        name_ar="بنت الصحن بالعسل",
        name_en="Bint Al-Sahn Honey Cake",
        category="الحلويات",
        description_ar="فطيرة طبقات يمنية بالسمن البلدي والعسل",
        unit_price_yer=2800,
        archetype="periodic",
        base_weight=0.45,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("عسل سدر إضافي", 700, 1),
        ),
        expected_signal_summary="Weekend dessert specialty spiking on Thursdays & Fridays.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777713"),
        tenant_key="alpha",
        sku="RAY-DS-013",
        name_ar="معصوب ملكي بالقشطة",
        name_en="Royal Cream Masoub",
        category="الحلويات",
        description_ar="موز وفطير مطحون مع القشطة والعسل",
        unit_price_yer=2200,
        archetype="low_demand",
        base_weight=0.09,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(),
        expected_signal_summary="Low intermittent demand with frequent zero-order days.",
    ),
    # ------------------------- Tenant Beta (7 items) --------------------------
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777714"),
        tenant_key="beta",
        sku="SHB-MN-001",
        name_ar="صيادية سمك عدني",
        name_en="Adeni Fish Sayadiyah",
        category="الأطباق الرئيسية",
        description_ar="سمك ديرك طازج مقلي مع أرز الصيادية العدني بالبصل المكرمل",
        unit_price_yer=4500,
        archetype="best_seller",
        base_weight=1.35,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("صلصة حمر عدنية إضافية", 300, 1),
            SyntheticItemOption("أرز صيادية إضافي", 800, 1),
        ),
        expected_signal_summary="Flagship steady best-seller for Tenant Beta in Aden.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777715"),
        tenant_key="beta",
        sku="SHB-MN-002",
        name_ar="مطفية سمك ديرك",
        name_en="Kingfish Mutfiyah Stew",
        category="الأطباق الرئيسية",
        description_ar="إدام سمك عدني مسبك بالثوم والكمون والشتني",
        unit_price_yer=5800,
        archetype="growing",
        base_weight=0.72,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("خبز رطب تنور", 500, 1),
        ),
        expected_signal_summary="Strong steady upward growth over the 180-day horizon.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777716"),
        tenant_key="beta",
        sku="SHB-MN-003",
        name_ar="برياني دجاج عدني",
        name_en="Adeni Chicken Biryani",
        category="الأطباق الرئيسية",
        description_ar="برياني عدني بالبهارات الهندية والعدنية والزبادي",
        unit_price_yer=3400,
        archetype="declining",
        base_weight=0.92,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(
            SyntheticItemOption("سلطة زبادي بالنعناع", 300, 1),
        ),
        expected_signal_summary="Recent 60-day downward trend (~ -52%), target for promotional bundle.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777717"),
        tenant_key="beta",
        sku="SHB-GR-004",
        name_ar="سمك ثمد مشوي تنور",
        name_en="Tannour Grilled Tuna",
        category="المشاوي",
        description_ar="سمك ثمد كامل مشوي في التنور بالبسباس العدني",
        unit_price_yer=8200,
        archetype="high_value_low_freq",
        base_weight=0.22,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(
            SyntheticItemOption("بسباس عدني حار", 200, 1),
        ),
        expected_signal_summary="High-ticket seafood platter (8200 YER) ordered selectively.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777718"),
        tenant_key="beta",
        sku="SHB-SD-005",
        name_ar="سمبوسة دقة عدنية",
        name_en="Adeni Spiced Sambosa",
        category="الأطباق الجانبية",
        description_ar="6 حبات سمبوسة مقرمشة محشوة بالدقة العدنية",
        unit_price_yer=1000,
        archetype="periodic",
        base_weight=0.58,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(),
        expected_signal_summary="Pronounced Thursday/Friday evening gathering spike.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777719"),
        tenant_key="beta",
        sku="SHB-DR-006",
        name_ar="شاي حليب عدني",
        name_en="Adeni Milk Tea",
        category="المشروبات",
        description_ar=None,
        unit_price_yer=500,
        archetype="best_seller",
        base_weight=0.95,
        partner_b_match_method="NORMALIZED_NAME",
        possible_options=(),
        expected_signal_summary="Top beverage for Tenant Beta; strong co-occurrence with SHB-MN-001.",
    ),
    _CatalogItemBlueprint(
        fixed_id=uuid.UUID("77777777-7777-4777-8777-777777777720"),
        tenant_key="beta",
        sku="SHB-DS-007",
        name_ar="حلاوة لبنية عدنية",
        name_en="Adeni Labaniyah Sweet",
        category="الحلويات",
        description_ar="حلوى لبنية عدنية تقليدية بالهيل والفستق",
        unit_price_yer=1500,
        archetype="low_demand",
        base_weight=0.10,
        partner_b_match_method="EXTERNAL_ID",
        possible_options=(),
        expected_signal_summary="Low intermittent daily demand with natural zero-sale days.",
    ),
)

_UNMAPPED_BLUEPRINTS: dict[str, tuple[_UnmappedItemBlueprint, ...]] = {
    "alpha": (
        _UnmappedItemBlueprint(
            tenant_key="alpha",
            partner_a_ext_id="PA-UNMAPPED-SOUP-01",
            partner_b_ext_id="PB-UNMAPPED-SOUP-01",
            name_ar="شوربة عدس بلدي موسمية",
            description_ar="شوربة عدس ساخنة بالكمون والليمون",
            unit_price_yer=1100,
        ),
        _UnmappedItemBlueprint(
            tenant_key="alpha",
            partner_a_ext_id="PA-UNMAPPED-FTH-02",
            partner_b_ext_id=None,
            name_ar="فتة تمر بالسمن البلدي",
            description_ar=None,
            unit_price_yer=1800,
        ),
    ),
    "beta": (
        _UnmappedItemBlueprint(
            tenant_key="beta",
            partner_a_ext_id="PA-UNMAPPED-SEA-01",
            partner_b_ext_id="PB-UNMAPPED-SEA-01",
            name_ar="شوربة مأكولات بحرية خاصة",
            description_ar="شوربة سمك وجمبري طازجة",
            unit_price_yer=1600,
        ),
        _UnmappedItemBlueprint(
            tenant_key="beta",
            partner_a_ext_id="PA-UNMAPPED-DRK-02",
            partner_b_ext_id=None,
            name_ar="عصير حمر عدني بارد",
            description_ar=None,
            unit_price_yer=700,
        ),
    ),
}

_NORMAL_CANCELLATION_REASONS_AR: tuple[str, ...] = (
    "طلب الإلغاء من العميل قبل بدء التحضير",
    "تأخر تعيين سائق التوصيل في المنطقة",
    "نفاد الصنف المطلوب مؤقتاً من المطبخ",
    "تعذر التواصل مع العميل لتأكيد الموقع",
)

# Weekday multipliers (Python date.weekday(): Mon=0 .. Sun=6; Yemen weekend peak = Thu=3, Fri=4)
_WEEKDAY_DEMAND_MULTIPLIERS: dict[int, float] = {
    0: 0.90,  # Monday
    1: 0.94,  # Tuesday
    2: 1.00,  # Wednesday
    3: 1.40,  # Thursday
    4: 1.56,  # Friday
    5: 1.12,  # Saturday
    6: 0.92,  # Sunday
}


def _compute_archetype_multiplier(
    archetype: str,
    *,
    day_index: int,
    total_days: int,
    weekday: int,
) -> float:
    """Computes deterministic item selection weight multiplier for day `day_index` in `0..total_days-1`."""
    progress = day_index / max(1, total_days - 1)  # 0.0 -> 1.0
    is_thu_fri = weekday in (3, 4)

    if archetype == "best_seller":
        return 1.08 if is_thu_fri else 1.00
    if archetype == "growing":
        # Grows from 0.42x at start to 1.82x at end
        return 0.42 + (1.40 * progress)
    if archetype == "declining":
        # Healthy 1.18x for first ~58% of horizon, then drops smoothly to 0.36x in final ~42% (recent 60d)
        pivot = 0.58
        if progress <= pivot:
            return 1.18
        decay_progress = (progress - pivot) / max(0.001, 1.0 - pivot)
        return 1.18 - (0.82 * decay_progress)
    if archetype == "periodic":
        return 2.45 if is_thu_fri else (1.15 if weekday == 5 else 0.48)
    if archetype == "low_demand":
        return 1.15 if is_thu_fri else 0.85
    if archetype == "high_value_low_freq":
        return 1.65 if is_thu_fri else 0.80
    raise ValueError(f"Unknown item archetype: {archetype!r}")


def _sample_poisson(rng: random.Random, lam: float) -> int:
    """Pure stdlib Knuth Poisson sampler for realistic daily order arrival counts."""
    if lam <= 0.0:
        return 0
    threshold = math.exp(-min(lam, 60.0))
    k = 0
    prod = 1.0
    while prod > threshold:
        k += 1
        prod *= rng.random()
    return max(0, k - 1)


def _weighted_choice_index(rng: random.Random, weights: list[float]) -> int:
    """Pure stdlib deterministic weighted index draw without floating rounding traps."""
    total = sum(weights)
    if total <= 0.0:
        return 0
    target = rng.random() * total
    cumulative = 0.0
    for idx, w in enumerate(weights):
        cumulative += w
        if target <= cumulative:
            return idx
    return len(weights) - 1


def _sample_local_order_time_components(
    rng: random.Random,
    *,
    weekday: int,
) -> tuple[int, int, int, int]:
    """
    Samples realistic `Asia/Aden` `(hour, minute, second, millisecond)` across lunch peak
    (12:00–15:30), dinner peak (19:00–22:40), and shoulder windows (10:30–12:00, 15:30–19:00).
    """
    u = rng.random()
    dinner_share = 0.44 if weekday in (3, 4) else 0.37
    lunch_share = 0.47 if weekday in (3, 4) else 0.52

    if u < lunch_share:
        # Lunch peak: 12:00 to 15:29 local (capped so lifecycle finishes cleanly same day)
        total_min = rng.randint(12 * 60, 15 * 60 + 29)
    elif u < lunch_share + dinner_share:
        # Dinner peak: 19:00 to 22:25 local (leaves >= 90 min before midnight local)
        total_min = rng.randint(19 * 60, 22 * 60 + 25)
    elif rng.random() < 0.45:
        # Late-morning shoulder: 10:30 to 11:59 local
        total_min = rng.randint(10 * 60 + 30, 11 * 60 + 59)
    else:
        # Afternoon shoulder: 15:30 to 18:59 local
        total_min = rng.randint(15 * 60 + 30, 18 * 60 + 59)

    hour = total_min // 60
    minute = total_min % 60
    second = rng.randint(0, 59)
    millisecond = rng.randint(0, 999)
    return hour, minute, second, millisecond


# =============================================================================
# 6. Main Entrypoint (`generate_synthetic_dataset`)
# =============================================================================


def generate_synthetic_dataset(
    config: SyntheticGeneratorConfig | None = None,
) -> SyntheticDataset:
    """
    Generates the complete deterministic `REV_006`-compliant synthetic dataset in memory.
    """
    cfg = config if config is not None else SyntheticGeneratorConfig()
    rng = random.Random(cfg.seed)
    aden_tz = resolve_aden_timezone()

    start_day = cfg.start_local_date
    setup_ts = local_aden_to_utc_ms(
        start_day - timedelta(days=10),
        hour=9,
        minute=0,
        second=0,
        millisecond=0,
        aden_tz=aden_tz,
    )

    # -------------------------------------------------------------------------
    # 1. Fixed Readable UUIDs for Master Entities (Tenants, Branches, Partners, Integrations)
    # -------------------------------------------------------------------------
    tenant_alpha_id = uuid.UUID("11111111-1111-4111-8111-111111111101")
    tenant_beta_id = uuid.UUID("11111111-1111-4111-8111-111111111102")

    branch_sanaa_id = uuid.UUID("33333333-3333-4333-8333-333333333301")
    branch_taiz_id = uuid.UUID("33333333-3333-4333-8333-333333333302")
    branch_aden_id = uuid.UUID("33333333-3333-4333-8333-333333333303")

    partner_a_id = uuid.UUID("44444444-4444-4444-8444-444444444401")
    partner_b_id = uuid.UUID("44444444-4444-4444-8444-444444444402")

    int_alpha_a_id = uuid.UUID("55555555-5555-4555-8555-555555555501")
    int_alpha_b_id = uuid.UUID("55555555-5555-4555-8555-555555555502")
    int_beta_a_id = uuid.UUID("55555555-5555-4555-8555-555555555503")
    int_beta_b_id = uuid.UUID("55555555-5555-4555-8555-555555555504")

    tenants = (
        TenantRow(
            id=tenant_alpha_id,
            name="مطعم ريدان للتراث والمندي",
            slug="raydan-heritage-mandi",
            commercial_registration="YE-SAN-2026-101",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        TenantRow(
            id=tenant_beta_id,
            name="مطبخ شيبام الشعبي",
            slug="shibam-traditional-kitchen",
            commercial_registration="YE-ADN-2026-202",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
    )

    branches = (
        BranchRow(
            id=branch_sanaa_id,
            tenant_id=tenant_alpha_id,
            name="فرع حدة — صنعاء",
            code="SAN-HDA-01",
            city="صنعاء",
            district="حي حدة",
            latitude="15.323900",
            longitude="44.191000",
            phone="+967-1-410101",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        BranchRow(
            id=branch_taiz_id,
            tenant_id=tenant_alpha_id,
            name="فرع شارع جمال — تعز",
            code="TIZ-JML-02",
            city="تعز",
            district="شارع جمال",
            latitude="13.579500",
            longitude="44.020900",
            phone="+967-4-220202",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        BranchRow(
            id=branch_aden_id,
            tenant_id=tenant_beta_id,
            name="فرع كريتر — عدن",
            code="ADN-CRT-01",
            city="عدن",
            district="كريتر",
            latitude="12.779700",
            longitude="45.036500",
            phone="+967-2-250303",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
    )

    delivery_partners = (
        DeliveryPartnerRow(
            id=partner_a_id,
            name="تطبيق وصّلي التجريبي",
            code="mock_partner_a",
            adapter_name="mock_partner_a",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        DeliveryPartnerRow(
            id=partner_b_id,
            name="سفرة عدن التجريبي",
            code="mock_partner_b",
            adapter_name="mock_partner_b",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
    )

    integrations = (
        IntegrationRow(
            id=int_alpha_a_id,
            tenant_id=tenant_alpha_id,
            source_id=partner_a_id,
            is_active=True,
            clock_skew_suspected=False,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        IntegrationRow(
            id=int_alpha_b_id,
            tenant_id=tenant_alpha_id,
            source_id=partner_b_id,
            is_active=True,
            clock_skew_suspected=False,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        IntegrationRow(
            id=int_beta_a_id,
            tenant_id=tenant_beta_id,
            source_id=partner_a_id,
            is_active=True,
            clock_skew_suspected=False,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        IntegrationRow(
            id=int_beta_b_id,
            tenant_id=tenant_beta_id,
            source_id=partner_b_id,
            is_active=True,
            clock_skew_suspected=False,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
    )

    branch_partner_mappings = (
        BranchPartnerMappingRow(
            id=uuid.UUID("66666666-6666-4666-8666-666666666601"),
            tenant_id=tenant_alpha_id,
            branch_id=branch_sanaa_id,
            integration_id=int_alpha_a_id,
            external_store_id="STORE-ALP-A-SAN01",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        BranchPartnerMappingRow(
            id=uuid.UUID("66666666-6666-4666-8666-666666666602"),
            tenant_id=tenant_alpha_id,
            branch_id=branch_sanaa_id,
            integration_id=int_alpha_b_id,
            external_store_id="STORE-ALP-B-SAN01",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        BranchPartnerMappingRow(
            id=uuid.UUID("66666666-6666-4666-8666-666666666603"),
            tenant_id=tenant_alpha_id,
            branch_id=branch_taiz_id,
            integration_id=int_alpha_a_id,
            external_store_id="STORE-ALP-A-TIZ02",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        BranchPartnerMappingRow(
            id=uuid.UUID("66666666-6666-4666-8666-666666666604"),
            tenant_id=tenant_alpha_id,
            branch_id=branch_taiz_id,
            integration_id=int_alpha_b_id,
            external_store_id="STORE-ALP-B-TIZ02",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        BranchPartnerMappingRow(
            id=uuid.UUID("66666666-6666-4666-8666-666666666605"),
            tenant_id=tenant_beta_id,
            branch_id=branch_aden_id,
            integration_id=int_beta_a_id,
            external_store_id="STORE-BET-A-ADN01",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
        BranchPartnerMappingRow(
            id=uuid.UUID("66666666-6666-4666-8666-666666666606"),
            tenant_id=tenant_beta_id,
            branch_id=branch_aden_id,
            integration_id=int_beta_b_id,
            external_store_id="STORE-BET-B-ADN01",
            is_active=True,
            created_at=setup_ts,
            updated_at=setup_ts,
        ),
    )

    # -------------------------------------------------------------------------
    # 2. Canonical Menu Items & Partner Menu Item Mappings (`EXTERNAL_ID` & `NORMALIZED_NAME`)
    # -------------------------------------------------------------------------
    tenant_id_by_key = {"alpha": tenant_alpha_id, "beta": tenant_beta_id}
    menu_items_list: list[MenuItemRow] = []
    archetypes_list: list[ItemArchetypeGroundTruth] = []
    blueprints_by_tenant: dict[str, list[_CatalogItemBlueprint]] = {"alpha": [], "beta": []}
    blueprint_by_sku: dict[str, _CatalogItemBlueprint] = {}

    for bp in _CATALOG_BLUEPRINTS:
        if bp.archetype not in ITEM_ARCHETYPES:
            raise ValueError(f"Unsupported item archetype: {bp.archetype!r}")
        validate_whole_yer_amount(bp.unit_price_yer, field_name=f"menu.{bp.sku}", allow_zero=False)
        tid = tenant_id_by_key[bp.tenant_key]
        menu_items_list.append(
            MenuItemRow(
                id=bp.fixed_id,
                tenant_id=tid,
                internal_sku=bp.sku,
                canonical_name_ar=bp.name_ar,
                canonical_name_en=bp.name_en,
                category=bp.category,
                is_active=True,
                created_at=setup_ts,
                updated_at=setup_ts,
            )
        )
        archetypes_list.append(
            ItemArchetypeGroundTruth(
                menu_item_id=bp.fixed_id,
                tenant_id=tid,
                internal_sku=bp.sku,
                canonical_name_ar=bp.name_ar,
                category=bp.category,
                archetype=bp.archetype,
                reference_unit_price_yer=bp.unit_price_yer,
                expected_signal_summary=bp.expected_signal_summary,
            )
        )
        blueprints_by_tenant[bp.tenant_key].append(bp)
        blueprint_by_sku[bp.sku] = bp

    integration_source_by_id = {row.id: row.source_id for row in integrations}
    pmim_list: list[PartnerMenuItemMappingRow] = []
    mapping_seq = 1
    # Lookup key for strict OAD-03 Option 1A runtime simulation:
    #   ('EXTERNAL_ID', tenant_id, integration_id, external_store_id, external_item_id) -> menu_item_id
    #   ('NORMALIZED_NAME', tenant_id, integration_id, external_store_id, normalized_name_key) -> menu_item_id
    active_ext_id_resolution: dict[tuple[uuid.UUID, uuid.UUID, str, str], uuid.UUID] = {}
    active_norm_name_resolution: dict[tuple[uuid.UUID, uuid.UUID, str, str], uuid.UUID] = {}

    for store_row in branch_partner_mappings:
        tenant_key = "alpha" if store_row.tenant_id == tenant_alpha_id else "beta"
        src_id = integration_source_by_id[store_row.integration_id]
        is_partner_a = src_id == partner_a_id

        for bp in blueprints_by_tenant[tenant_key]:
            pmim_id = uuid.UUID(f"88888888-8888-4888-8888-{mapping_seq:012d}")
            mapping_seq += 1

            if is_partner_a or bp.partner_b_match_method == "EXTERNAL_ID":
                prefix = "PA" if is_partner_a else "PB"
                ext_item_id = pure_normalize_external_item_id(f"{prefix}-{bp.sku}")
                if ext_item_id is None:
                    raise ValueError(f"Unexpected None external_item_id for {bp.sku}")
                pmim_list.append(
                    PartnerMenuItemMappingRow(
                        id=pmim_id,
                        tenant_id=store_row.tenant_id,
                        integration_id=store_row.integration_id,
                        external_store_id=store_row.external_store_id,
                        external_item_id=ext_item_id,
                        normalized_name_key=None,
                        menu_item_id=bp.fixed_id,
                        match_method="EXTERNAL_ID",
                        is_active=True,
                        created_at=setup_ts,
                        updated_at=setup_ts,
                    )
                )
                active_ext_id_resolution[
                    (store_row.tenant_id, store_row.integration_id, store_row.external_store_id, ext_item_id)
                ] = bp.fixed_id
            else:
                norm_key = pure_normalize_catalog_item_name(bp.name_ar)
                pmim_list.append(
                    PartnerMenuItemMappingRow(
                        id=pmim_id,
                        tenant_id=store_row.tenant_id,
                        integration_id=store_row.integration_id,
                        external_store_id=store_row.external_store_id,
                        external_item_id=None,
                        normalized_name_key=norm_key,
                        menu_item_id=bp.fixed_id,
                        match_method="NORMALIZED_NAME",
                        is_active=True,
                        created_at=setup_ts,
                        updated_at=setup_ts,
                    )
                )
                active_norm_name_resolution[
                    (store_row.tenant_id, store_row.integration_id, store_row.external_store_id, norm_key)
                ] = bp.fixed_id

    # -------------------------------------------------------------------------
    # 3. Co-occurrence Rules & 4 Labeled Anomalies (Scaled Safely Within Window)
    # -------------------------------------------------------------------------
    co_occurrence_pairs = (
        CoOccurrencePairGroundTruth(
            pair_id="PAIR-ALP-01",
            tenant_id=tenant_alpha_id,
            anchor_sku="RAY-MN-002",
            anchor_name_ar="برمة لحم بلدي",
            companion_sku="RAY-DR-010",
            companion_name_ar="شاي عدني بالهيل",
            conditional_attach_probability=0.68,
            rationale="Classic Yemeni Lamb Burmah + Adeni Cardamom Tea meal pairing.",
        ),
        CoOccurrencePairGroundTruth(
            pair_id="PAIR-ALP-02",
            tenant_id=tenant_alpha_id,
            anchor_sku="RAY-MN-001",
            anchor_name_ar="مندي دجاج بلدي",
            companion_sku="RAY-DR-011",
            companion_name_ar="عصير ليمون بالنعناع",
            conditional_attach_probability=0.62,
            rationale="Chicken Mandi + Fresh Mint Lemonade lunch pairing.",
        ),
        CoOccurrencePairGroundTruth(
            pair_id="PAIR-ALP-03",
            tenant_id=tenant_alpha_id,
            anchor_sku="RAY-MN-005",
            anchor_name_ar="حنيذ لحم تهامي",
            companion_sku="RAY-DS-012",
            companion_name_ar="بنت الصحن بالعسل",
            conditional_attach_probability=0.58,
            rationale="Weekend Haneeth feast + Bint Al-Sahn honey dessert pairing.",
        ),
        CoOccurrencePairGroundTruth(
            pair_id="PAIR-BET-01",
            tenant_id=tenant_beta_id,
            anchor_sku="SHB-MN-001",
            anchor_name_ar="صيادية سمك عدني",
            companion_sku="SHB-DR-006",
            companion_name_ar="شاي حليب عدني",
            conditional_attach_probability=0.66,
            rationale="Adeni Fish Sayadiyah + Adeni Milk Tea signature pairing.",
        ),
    )
    co_occurrence_by_anchor: dict[str, tuple[str, float]] = {
        p.anchor_sku: (p.companion_sku, p.conditional_attach_probability)
        for p in co_occurrence_pairs
    }

    # Anchor anomaly offsets from `end_local_date` so default 180d hits exact autumn/winter dates
    # while shorter custom `--days` windows still inject non-overlapping anomalies cleanly.
    end_d = cfg.end_local_date
    d_anom1 = max(start_day, end_d - timedelta(days=min(70, cfg.days - 2)))
    d_anom2_start = max(start_day, end_d - timedelta(days=min(46, cfg.days - 3)))
    d_anom2_end = min(end_d, d_anom2_start + timedelta(days=2))
    d_anom3_start = max(start_day, end_d - timedelta(days=min(30, cfg.days - 3)))
    d_anom3_end = min(end_d, d_anom3_start + timedelta(days=1))
    d_anom4 = max(start_day, end_d - timedelta(days=min(13, cfg.days - 1)))

    anomaly_labels = (
        SyntheticAnomalyLabelRow(
            anomaly_id="ANOM-01",
            anomaly_type="DEMAND_SPIKE",
            severity="HIGH",
            tenant_id=tenant_alpha_id,
            branch_id=branch_sanaa_id,
            branch_code="SAN-HDA-01",
            source_code="ALL",
            target_sku="ALL",
            start_local_date=d_anom1.isoformat(),
            end_local_date=d_anom1.isoformat(),
            expected_metric_impact="Daily order count surges ~2.55x above Thursday baseline on SAN-HDA-01.",
            description_ar="طفرة طلب استثنائية في فرع حدة بصنعاء نتيجة فعالية ومناسبة محلية كبرى.",
        ),
        SyntheticAnomalyLabelRow(
            anomaly_id="ANOM-02",
            anomaly_type="BEST_SELLER_DROP",
            severity="HIGH",
            tenant_id=tenant_alpha_id,
            branch_id=branch_sanaa_id,
            branch_code="SAN-HDA-01",
            source_code="ALL",
            target_sku="RAY-MN-001",
            start_local_date=d_anom2_start.isoformat(),
            end_local_date=d_anom2_end.isoformat(),
            expected_metric_impact="RAY-MN-001 (Chicken Mandi) item quantity drops ~88% for 3 consecutive days.",
            description_ar="انخفاض حاد ومفاجئ في مبيعات مندي الدجاج بفرع صنعاء بسبب نقص توريد الدواجن الطازجة.",
        ),
        SyntheticAnomalyLabelRow(
            anomaly_id="ANOM-03",
            anomaly_type="PARTNER_CANCELLATION_SURGE",
            severity="CRITICAL",
            tenant_id=tenant_alpha_id,
            branch_id=branch_taiz_id,
            branch_code="TIZ-JML-02",
            source_code="mock_partner_b",
            target_sku="ALL",
            start_local_date=d_anom3_start.isoformat(),
            end_local_date=d_anom3_end.isoformat(),
            expected_metric_impact="Cancellation rate on TIZ-JML-02 via mock_partner_b jumps from ~7.2% to ~52%.",
            description_ar="ارتفاع حاد في إلغاءات سفرة عدن بفرع تعز بسبب تعطل مؤقت في إسناد السائقين.",
        ),
        SyntheticAnomalyLabelRow(
            anomaly_id="ANOM-04",
            anomaly_type="PREP_TIME_SPIKE",
            severity="MEDIUM",
            tenant_id=tenant_beta_id,
            branch_id=branch_aden_id,
            branch_code="ADN-CRT-01",
            source_code="ALL",
            target_sku="ALL",
            start_local_date=d_anom4.isoformat(),
            end_local_date=d_anom4.isoformat(),
            expected_metric_impact="Kitchen prep duration (PREPARING -> READY) increases from ~16 min to ~54 min.",
            description_ar="تضخم زمن التحضير في فرع كريتر بعدن نتيجة توقف أحد أفران التنور في ذروة الجمعة.",
        ),
    )

    # -------------------------------------------------------------------------
    # 4. Channel Configs & 180-Day Order Core Simulation Loop
    # -------------------------------------------------------------------------
    # (branch_row, store_row, partner_row, base_daily_lambda, delivery_fee_choices)
    channel_specs: tuple[
        tuple[BranchRow, BranchPartnerMappingRow, DeliveryPartnerRow, float, tuple[int, ...]],
        ...,
    ] = (
        (branches[0], branch_partner_mappings[0], delivery_partners[0], 11.2, (800, 1000)),
        (branches[0], branch_partner_mappings[1], delivery_partners[1], 7.4, (700, 900)),
        (branches[1], branch_partner_mappings[2], delivery_partners[0], 6.8, (600, 800)),
        (branches[1], branch_partner_mappings[3], delivery_partners[1], 5.1, (600, 800)),
        (branches[2], branch_partner_mappings[4], delivery_partners[0], 7.8, (700, 900)),
        (branches[2], branch_partner_mappings[5], delivery_partners[1], 6.2, (700, 1000)),
    )

    orders_out: list[OrderRow] = []
    order_items_out: list[OrderItemRow] = []
    osh_out: list[OrderStatusHistoryRow] = []

    order_counter_by_partner: dict[str, int] = {"mock_partner_a": 10000, "mock_partner_b": 50000}
    event_seq = 1

    for day_idx in range(cfg.days):
        local_day: date = start_day + timedelta(days=day_idx)
        weekday = local_day.weekday()
        weekday_mult = _WEEKDAY_DEMAND_MULTIPLIERS[weekday]
        # Smooth organic growth (1.00 -> 1.14) + mild monthly salary cycle (+/- 4%)
        horizon_progress = day_idx / max(1, cfg.days - 1)
        macro_mult = (1.0 + 0.14 * horizon_progress) * (
            1.0 + 0.04 * math.sin(2.0 * math.pi * (local_day.day / 30.0))
        )

        for branch_row, store_row, partner_row, base_lambda, fee_choices in channel_specs:
            tenant_key = "alpha" if branch_row.tenant_id == tenant_alpha_id else "beta"
            is_partner_a = partner_row.code == "mock_partner_a"

            eff_lambda = base_lambda * weekday_mult * macro_mult
            # ANOM-01: Demand spike on Sana'a branch
            if branch_row.id == branch_sanaa_id and local_day == d_anom1:
                eff_lambda *= 2.55

            daily_orders_count = _sample_poisson(rng, eff_lambda)
            if daily_orders_count <= 0:
                continue

            # Precompute active item weights for this (tenant, branch, day)
            tenant_bps = blueprints_by_tenant[tenant_key]
            item_weights: list[float] = []
            for bp in tenant_bps:
                w = bp.base_weight * _compute_archetype_multiplier(
                    bp.archetype,
                    day_index=day_idx,
                    total_days=cfg.days,
                    weekday=weekday,
                )
                # ANOM-02: 3-day sharp drop on RAY-MN-001 in Sana'a
                if (
                    branch_row.id == branch_sanaa_id
                    and bp.sku == "RAY-MN-001"
                    and d_anom2_start <= local_day <= d_anom2_end
                ):
                    w *= 0.12
                item_weights.append(w)

            # Generate timestamps for today's orders on this channel, sorted chronologically
            sampled_times = sorted(
                _sample_local_order_time_components(rng, weekday=weekday)
                for _ in range(daily_orders_count)
            )

            for hr, mn, sc, ms in sampled_times:
                order_id = _next_deterministic_uuid4(rng)
                order_counter_by_partner[partner_row.code] += 1
                seq_num = order_counter_by_partner[partner_row.code]
                ext_prefix = "MPA" if is_partner_a else "MPB"
                external_order_id = f"{ext_prefix}-{local_day.strftime('%Y%m%d')}-{seq_num}"

                placed_at_utc = local_aden_to_utc_ms(
                    local_day,
                    hour=hr,
                    minute=mn,
                    second=sc,
                    millisecond=ms,
                    aden_tz=aden_tz,
                )

                # -------------------------------------------------------------
                # Build Basket (1..4 distinct lines + intentional co-occurrence + ~12.5% unmapped line)
                # -------------------------------------------------------------
                selected_bps: list[_CatalogItemBlueprint] = []
                selected_skus: set[str] = set()

                anchor_idx = _weighted_choice_index(rng, item_weights)
                anchor_bp = tenant_bps[anchor_idx]
                selected_bps.append(anchor_bp)
                selected_skus.add(anchor_bp.sku)

                # Co-occurrence rule injection
                if anchor_bp.sku in co_occurrence_by_anchor:
                    comp_sku, attach_prob = co_occurrence_by_anchor[anchor_bp.sku]
                    if comp_sku not in selected_skus and rng.random() < attach_prob:
                        comp_bp = blueprint_by_sku[comp_sku]
                        selected_bps.append(comp_bp)
                        selected_skus.add(comp_sku)

                # Additional random organic basket items
                extra_draws = 0
                r_size = rng.random()
                if r_size < 0.44:
                    extra_draws = 1
                elif r_size < 0.66:
                    extra_draws = 2

                for _ in range(extra_draws):
                    cand_bp = tenant_bps[_weighted_choice_index(rng, item_weights)]
                    if cand_bp.sku not in selected_skus:
                        selected_bps.append(cand_bp)
                        selected_skus.add(cand_bp.sku)

                order_item_rows: list[OrderItemRow] = []
                line_no = 1

                for bp in selected_bps:
                    qty = 1
                    r_qty = rng.random()
                    if bp.category in {"الأطباق الجانبية", "المشروبات"}:
                        if r_qty < 0.36:
                            qty = 2
                        elif r_qty < 0.48:
                            qty = 3
                    elif bp.archetype != "high_value_low_freq" and r_qty < 0.22:
                        qty = 2

                    chosen_options: tuple[SyntheticItemOption, ...] | None = None
                    options_delta_sum = 0
                    if bp.possible_options and rng.random() < 0.28:
                        opt = bp.possible_options[rng.randrange(len(bp.possible_options))]
                        chosen_options = (opt,)
                        options_delta_sum = opt.price_delta * opt.quantity

                    line_total = (bp.unit_price_yer * qty) + options_delta_sum

                    # Determine external_item_id strictly matching Partner A/B mapping rules (`P3-BP-3`)
                    if is_partner_a:
                        ext_item_id: str | None = f"PA-{bp.sku}"
                    elif bp.partner_b_match_method == "EXTERNAL_ID":
                        ext_item_id = f"PB-{bp.sku}"
                    else:
                        # NORMALIZED_NAME path requires external_item_id IS NULL (`OAD-01` / `P3-BP-3`)
                        ext_item_id = None

                    # Resolve menu_item_id using exact `P3-BP-3` exclusivity rules
                    if ext_item_id is not None:
                        resolved_mid = active_ext_id_resolution.get(
                            (
                                branch_row.tenant_id,
                                store_row.integration_id,
                                store_row.external_store_id,
                                ext_item_id,
                            )
                        )
                    else:
                        norm_k = pure_normalize_catalog_item_name(bp.name_ar)
                        resolved_mid = active_norm_name_resolution.get(
                            (
                                branch_row.tenant_id,
                                store_row.integration_id,
                                store_row.external_store_id,
                                norm_k,
                            )
                        )

                    order_item_rows.append(
                        OrderItemRow(
                            id=_next_deterministic_uuid4(rng),
                            tenant_id=branch_row.tenant_id,
                            order_id=order_id,
                            line_no=line_no,
                            external_item_id=ext_item_id,
                            item_name=bp.name_ar,
                            item_description=bp.description_ar,
                            unit_price=bp.unit_price_yer,
                            quantity=qty,
                            line_total=line_total,
                            options=chosen_options,
                            menu_item_id=resolved_mid,
                        )
                    )
                    line_no += 1

                # Inject an unmapped seasonal item on ~12.5% of orders (~5.5–7% of all line items)
                if rng.random() < cfg.unmapped_item_order_rate:
                    unmapped_pool = _UNMAPPED_BLUEPRINTS[tenant_key]
                    ubp = unmapped_pool[rng.randrange(len(unmapped_pool))]
                    u_qty = 1 if rng.random() < 0.78 else 2
                    u_ext_id = ubp.partner_a_ext_id if is_partner_a else ubp.partner_b_ext_id
                    order_item_rows.append(
                        OrderItemRow(
                            id=_next_deterministic_uuid4(rng),
                            tenant_id=branch_row.tenant_id,
                            order_id=order_id,
                            line_no=line_no,
                            external_item_id=u_ext_id,
                            item_name=ubp.name_ar,
                            item_description=ubp.description_ar,
                            unit_price=ubp.unit_price_yer,
                            quantity=u_qty,
                            line_total=ubp.unit_price_yer * u_qty,
                            options=None,
                            menu_item_id=None,
                        )
                    )

                items_tuple = tuple(order_item_rows)
                subtotal_yer = sum(i.line_total for i in items_tuple)

                # Whole-integer YER discount (rounded to exact multiple of 100 YER BEFORE total_amount)
                discount_yer = 0
                if subtotal_yer >= 2500 and rng.random() < cfg.promo_discount_order_rate:
                    pct = (10, 15, 20)[rng.randrange(3)]
                    raw_disc = (subtotal_yer * pct) // 100
                    discount_yer = min(subtotal_yer - 500, (raw_disc // 100) * 100)
                    if discount_yer < 0:
                        discount_yer = 0

                delivery_fee_yer = fee_choices[rng.randrange(len(fee_choices))]
                tax_yer = 0
                total_yer = subtotal_yer - discount_yer + delivery_fee_yer + tax_yer

                # -------------------------------------------------------------
                # Simulate Order Lifecycle & `order_status_history` Transitions
                # -------------------------------------------------------------
                cancel_prob = cfg.base_cancellation_rate
                is_anom3_cancel_surge = (
                    branch_row.id == branch_taiz_id
                    and partner_row.code == "mock_partner_b"
                    and d_anom3_start <= local_day <= d_anom3_end
                )
                if is_anom3_cancel_surge:
                    cancel_prob = 0.52

                is_cancelled = rng.random() < cancel_prob
                has_skipped_state = (not is_cancelled) and (rng.random() < cfg.skipped_states_rate)

                raw_status_map = (
                    PARTNER_A_RAW_STATUS_BY_CANONICAL
                    if is_partner_a
                    else PARTNER_B_RAW_STATUS_BY_CANONICAL
                )

                # Build chronological applied status sequence: list of (status, event_time_utc, transition_kind)
                applied_steps: list[tuple[str, datetime, str]] = []
                # Initial NEW event occurs 1..8 seconds after placed_at
                t_cursor = ensure_utc_millisecond_precision(
                    placed_at_utc + timedelta(milliseconds=rng.randint(1000, 8000))
                )
                applied_steps.append(("NEW", t_cursor, "NORMAL"))

                if is_cancelled:
                    # Cancel stage: after NEW (35%), after PENDING_CONFIRMATION (40%), or after PREPARING (25%)
                    r_cstage = rng.random()
                    if r_cstage >= 0.35:
                        t_cursor = ensure_utc_millisecond_precision(
                            t_cursor + timedelta(seconds=rng.randint(35, 160), milliseconds=rng.randint(0, 999))
                        )
                        applied_steps.append(("PENDING_CONFIRMATION", t_cursor, "NORMAL"))
                    if r_cstage >= 0.75:
                        t_cursor = ensure_utc_millisecond_precision(
                            t_cursor + timedelta(seconds=rng.randint(90, 300), milliseconds=rng.randint(0, 999))
                        )
                        applied_steps.append(("PREPARING", t_cursor, "NORMAL"))

                    cancel_wait_sec = (
                        rng.randint(420, 1200) if is_anom3_cancel_surge else rng.randint(60, 540)
                    )
                    t_cursor = ensure_utc_millisecond_precision(
                        t_cursor + timedelta(seconds=cancel_wait_sec, milliseconds=rng.randint(0, 999))
                    )
                    applied_steps.append(("CANCELLED", t_cursor, "NORMAL"))
                else:
                    # Delivered path (with optional SKIPPED_STATES jump)
                    skip_target = "READY" if rng.random() < 0.65 else "PENDING_CONFIRMATION"

                    if not (has_skipped_state and skip_target == "PENDING_CONFIRMATION"):
                        t_cursor = ensure_utc_millisecond_precision(
                            t_cursor + timedelta(seconds=rng.randint(30, 150), milliseconds=rng.randint(0, 999))
                        )
                        applied_steps.append(("PENDING_CONFIRMATION", t_cursor, "NORMAL"))
                        prep_tk = "NORMAL"
                    else:
                        prep_tk = "SKIPPED_STATES"

                    # Start kitchen prep 1..4 min after confirmation
                    t_cursor = ensure_utc_millisecond_precision(
                        t_cursor + timedelta(seconds=rng.randint(45, 220), milliseconds=rng.randint(0, 999))
                    )
                    applied_steps.append(("PREPARING", t_cursor, prep_tk))

                    # Kitchen prep duration (ANOM-04 spikes prep time on ADN-CRT-01 on d_anom4)
                    is_anom4_prep_spike = branch_row.id == branch_aden_id and local_day == d_anom4
                    if is_anom4_prep_spike:
                        prep_duration_sec = rng.randint(46 * 60, 62 * 60)
                    elif is_partner_a:
                        prep_duration_sec = rng.randint(11 * 60, 22 * 60)
                    else:
                        prep_duration_sec = rng.randint(13 * 60, 25 * 60)

                    if not (has_skipped_state and skip_target == "READY"):
                        t_cursor = ensure_utc_millisecond_precision(
                            t_cursor + timedelta(seconds=prep_duration_sec, milliseconds=rng.randint(0, 999))
                        )
                        applied_steps.append(("READY", t_cursor, "NORMAL"))
                        pickup_wait_sec = (
                            rng.randint(3 * 60, 9 * 60) if is_partner_a else rng.randint(5 * 60, 13 * 60)
                        )
                        t_cursor = ensure_utc_millisecond_precision(
                            t_cursor + timedelta(seconds=pickup_wait_sec, milliseconds=rng.randint(0, 999))
                        )
                        applied_steps.append(("OUT_FOR_DELIVERY", t_cursor, "NORMAL"))
                    else:
                        # Skips READY: jumps directly from PREPARING -> OUT_FOR_DELIVERY
                        t_cursor = ensure_utc_millisecond_precision(
                            t_cursor
                            + timedelta(
                                seconds=prep_duration_sec + rng.randint(4 * 60, 10 * 60),
                                milliseconds=rng.randint(0, 999),
                            )
                        )
                        applied_steps.append(("OUT_FOR_DELIVERY", t_cursor, "SKIPPED_STATES"))

                    # Courier transit duration
                    transit_sec = (
                        rng.randint(12 * 60, 26 * 60) if is_partner_a else rng.randint(15 * 60, 31 * 60)
                    )
                    t_cursor = ensure_utc_millisecond_precision(
                        t_cursor + timedelta(seconds=transit_sec, milliseconds=rng.randint(0, 999))
                    )
                    applied_steps.append(("DELIVERED", t_cursor, "NORMAL"))

                # Partner B notice_id policy: ~48% omit external_event_id -> FALLBACK_FINGERPRINT
                partner_b_uses_fallback = (not is_partner_a) and (rng.random() < 0.48)

                order_osh_rows: list[OrderStatusHistoryRow] = []
                prev_applied_status: str | None = None
                initial_order_received_at: datetime | None = None
                final_applied_status = applied_steps[-1][0]
                final_applied_event_time = applied_steps[-1][1]
                final_applied_received_at = applied_steps[-1][1]
                final_applied_raw_status = raw_status_map[final_applied_status]

                for step_idx, (st_code, ev_time_utc, trans_kind) in enumerate(applied_steps):
                    # Positive network latency 450..6500 ms (well within 300,000 ms TIME_ANOMALY bound)
                    skew_ms = rng.randint(450, 6500)
                    rec_at_utc = ensure_utc_millisecond_precision(
                        ev_time_utc + timedelta(milliseconds=skew_ms)
                    )
                    if step_idx == 0:
                        initial_order_received_at = rec_at_utc

                    raw_st = raw_status_map[st_code]
                    if is_partner_a:
                        ext_ev_id: str | None = f"evt-pa-{event_seq:08d}"
                        event_seq += 1
                        dedup_key_type = "EXTERNAL_EVENT_ID"
                        dedup_key = ext_ev_id
                    elif not partner_b_uses_fallback:
                        ext_ev_id = f"ntc-pb-{event_seq:08d}"
                        event_seq += 1
                        dedup_key_type = "EXTERNAL_EVENT_ID"
                        dedup_key = ext_ev_id
                    else:
                        ext_ev_id = None
                        dedup_key_type = "FALLBACK_FINGERPRINT"
                        dedup_key = compute_pure_fallback_status_fingerprint(
                            tenant_id=branch_row.tenant_id,
                            source_id=partner_row.id,
                            integration_id=store_row.integration_id,
                            external_order_id=external_order_id,
                            canonical_status=st_code,
                            event_time=ev_time_utc,
                        )

                    order_osh_rows.append(
                        OrderStatusHistoryRow(
                            id=_next_deterministic_uuid4(rng),
                            tenant_id=branch_row.tenant_id,
                            order_id=order_id,
                            origin="SOURCE",
                            actor_user_id=None,
                            status=st_code,
                            previous_status=prev_applied_status,
                            source_status_raw=raw_st,
                            mapping_version=1,
                            external_event_id=ext_ev_id,
                            dedup_key=dedup_key,
                            dedup_key_type=dedup_key_type,
                            event_time=ev_time_utc,
                            received_at=rec_at_utc,
                            clock_skew_ms=skew_ms,
                            applied=True,
                            transition_kind=trans_kind,
                            ignored_reason=None,
                            raw_event_id=None,
                            job_id=None,
                        )
                    )
                    prev_applied_status = st_code
                    final_applied_status = st_code
                    final_applied_event_time = ev_time_utc
                    final_applied_received_at = rec_at_utc
                    final_applied_raw_status = raw_st

                # Optional (~2.2%) unapplied webhook retry/late packet (`applied = false`)
                if not is_cancelled and rng.random() < cfg.unapplied_duplicate_event_rate:
                    dup_ev_time = ensure_utc_millisecond_precision(
                        final_applied_event_time + timedelta(seconds=rng.randint(10, 45))
                    )
                    dup_skew_ms = rng.randint(500, 4000)
                    dup_rec_at = ensure_utc_millisecond_precision(
                        dup_ev_time + timedelta(milliseconds=dup_skew_ms)
                    )
                    if rng.random() < 0.55:
                        dup_status = "DELIVERED"
                        dup_ignored = "SAME_STATUS"
                    else:
                        dup_status = "OUT_FOR_DELIVERY"
                        dup_ignored = "ALREADY_FINAL"
                    dup_raw = raw_status_map[dup_status]
                    if is_partner_a:
                        dup_ext_id: str | None = f"evt-pa-{event_seq:08d}"
                        event_seq += 1
                        dup_dk_type = "EXTERNAL_EVENT_ID"
                        dup_dk = dup_ext_id
                    else:
                        dup_ext_id = f"ntc-pb-{event_seq:08d}"
                        event_seq += 1
                        dup_dk_type = "EXTERNAL_EVENT_ID"
                        dup_dk = dup_ext_id

                    order_osh_rows.append(
                        OrderStatusHistoryRow(
                            id=_next_deterministic_uuid4(rng),
                            tenant_id=branch_row.tenant_id,
                            order_id=order_id,
                            origin="SOURCE",
                            actor_user_id=None,
                            status=dup_status,
                            previous_status=final_applied_status,
                            source_status_raw=dup_raw,
                            mapping_version=1,
                            external_event_id=dup_ext_id,
                            dedup_key=dup_dk,
                            dedup_key_type=dup_dk_type,
                            event_time=dup_ev_time,
                            received_at=dup_rec_at,
                            clock_skew_ms=dup_skew_ms,
                            applied=False,
                            transition_kind=None,
                            ignored_reason=dup_ignored,
                            raw_event_id=None,
                            job_id=None,
                        )
                    )

                if initial_order_received_at is None:
                    raise RuntimeError("Internal generator error: missing initial order received_at.")

                # Freshness token mutual exclusivity (`ck_orders_freshness_exclusive`)
                if is_partner_a:
                    source_version: int | None = 1
                    source_updated_at: datetime | None = None
                    source_extras: dict[str, Any] = {
                        "channel": "delivery_app",
                        "fulfillment_mode": "DELIVERY",
                        "is_scheduled": False,
                        "payment_method_category": (
                            "CASH_ON_DELIVERY" if rng.random() < 0.72 else "DIGITAL_WALLET"
                        ),
                    }
                else:
                    source_version = None
                    source_updated_at = placed_at_utc
                    source_extras = {
                        "service_channel": "AGGREGATOR_B",
                        "pos_terminal_type": "TABLET",
                    }

                if is_cancelled:
                    cancelled_at_val: datetime | None = final_applied_event_time
                    cancel_reason_val: str | None = (
                        "تعطل مؤقت في أسطول التوصيل لدى المنصة"
                        if is_anom3_cancel_surge
                        else _NORMAL_CANCELLATION_REASONS_AR[
                            rng.randrange(len(_NORMAL_CANCELLATION_REASONS_AR))
                        ]
                    )
                else:
                    cancelled_at_val = None
                    cancel_reason_val = None

                content_hash = compute_pure_order_content_hash_v1(
                    tenant_id=branch_row.tenant_id,
                    branch_id=branch_row.id,
                    source_id=partner_row.id,
                    integration_id=store_row.integration_id,
                    external_order_id=external_order_id,
                    placed_at=placed_at_utc,
                    currency=cfg.currency,
                    total_amount=total_yer,
                    subtotal_amount=subtotal_yer,
                    discount_total=discount_yer,
                    delivery_fee=delivery_fee_yer,
                    tax_total=tax_yer,
                    items=items_tuple,
                )

                orders_out.append(
                    OrderRow(
                        id=order_id,
                        tenant_id=branch_row.tenant_id,
                        branch_id=branch_row.id,
                        source_id=partner_row.id,
                        integration_id=store_row.integration_id,
                        external_order_id=external_order_id,
                        placed_at=placed_at_utc,
                        source_version=source_version,
                        source_updated_at=source_updated_at,
                        received_at=initial_order_received_at,
                        updated_at=final_applied_received_at,
                        status=final_applied_status,
                        source_status_raw=final_applied_raw_status,
                        status_event_time=final_applied_event_time,
                        status_received_at=final_applied_received_at,
                        status_origin="SOURCE",
                        status_conflict=False,
                        currency=cfg.currency,
                        total_amount=total_yer,
                        subtotal_amount=subtotal_yer,
                        discount_total=discount_yer,
                        delivery_fee=delivery_fee_yer,
                        tax_total=tax_yer,
                        cancelled_at=cancelled_at_val,
                        cancel_reason_raw=cancel_reason_val,
                        content_hash=content_hash,
                        content_hash_version=1,
                        has_quality_warning=has_skipped_state,
                        source_extras=source_extras,
                    )
                )
                order_items_out.extend(items_tuple)
                osh_out.extend(order_osh_rows)

    return SyntheticDataset(
        config=cfg,
        tenants=tenants,
        branches=branches,
        delivery_partners=delivery_partners,
        integrations=integrations,
        branch_partner_mappings=branch_partner_mappings,
        menu_items=tuple(menu_items_list),
        partner_menu_item_mappings=tuple(pmim_list),
        orders=tuple(orders_out),
        order_items=tuple(order_items_out),
        order_status_history=tuple(osh_out),
        item_archetypes=tuple(archetypes_list),
        co_occurrence_pairs=co_occurrence_pairs,
        anomaly_labels=anomaly_labels,
    )


__all__ = [
    "BranchPartnerMappingRow",
    "BranchRow",
    "CoOccurrencePairGroundTruth",
    "DeliveryPartnerRow",
    "FORBIDDEN_T53_MARKERS",
    "ITEM_ARCHETYPES",
    "IntegrationRow",
    "ItemArchetypeGroundTruth",
    "MenuItemRow",
    "OrderItemRow",
    "OrderRow",
    "OrderStatusHistoryRow",
    "PARTNER_A_RAW_STATUS_BY_CANONICAL",
    "PARTNER_B_RAW_STATUS_BY_CANONICAL",
    "PartnerMenuItemMappingRow",
    "SyntheticAnomalyLabelRow",
    "SyntheticDataset",
    "SyntheticItemOption",
    "TenantRow",
    "compute_pure_fallback_status_fingerprint",
    "compute_pure_order_content_hash_v1",
    "generate_synthetic_dataset",
    "pure_normalize_catalog_item_name",
    "pure_normalize_external_item_id",
]
