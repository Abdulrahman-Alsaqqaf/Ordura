"""Read-only overlay of the simulated Sana'a operation. Never create Order, payment or worker rows.

These orders are NOT real sales (see `provenance` in the data file). In API responses they stay recognisable
by the `SIM-` prefix, `source_status_raw="SIM-…"` and `data_mode="combined_training"`. The file covers a whole
year. Forecasts and evaluation read only the 180 complete days that end yesterday (Yemen time), through
`samples()`. Order screens also show the orders of today that were already placed, through `visible_samples()`;
their status advances with the clock, and an order that is not placed yet is never revealed.
"""
import json
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple
from uuid import UUID, uuid5

from sqlalchemy import select

from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.partner_integration import Integration
from backend.app.schemas.order import OrderSummaryDTO, OrderDetailDTO, OrderStatusHistoryEntryDTO

CATALOG_PATH = Path(__file__).resolve().parents[3] / "frontend/src/features/forecasting/sanaa_demo_catalog.json"
OPERATIONS_PATH = Path(__file__).resolve().parents[1] / "data/sanaa_operations.json"
WINDOW_DAYS = 180
# Until this date the archive replaces live orders. After it, live orders are added to the simulated ones,
# so an order placed through a partner app never disappears from the combined view on the next day.
LAST_EXCLUSIVE_DATE = date(2026, 12, 28)
SCOPES = {
    "1d52a8c4-babb-4448-9b08-e3809e6d7d3b": ("sanaa-shaibani-golden", "17a07cc0-2bf1-4758-bf68-e5912b2a8958"),
    "e20d1e08-f443-4736-b5f9-ffbfd49dc45b": ("sanaa-shawaya-altazaj", "f3270aeb-4dec-410a-978d-9a0902b66e80"),
    "a1987c53-c6bb-41b3-a3e3-b0fbbe577bb5": ("sanaa-pastry-pioneer", "7f4507ba-7463-4701-a58a-8c879ca9e298"),
    "7f80690a-d626-4254-8d10-e0319b3ce5f6": ("sanaa-almathaq-alraqi", "f88fbffc-0757-4550-bef1-c991cf22c769"),
    "31375579-1cb4-45f9-b8dd-7f66ed234691": ("sanaa-castle", "2080949d-1e71-4adb-b134-4713a87b6010"),
    "b216eed7-467c-4446-a753-4558933f4781": ("sanaa-hazem", "5c0d1910-5fcc-43f4-8e53-b8d6801c9c13"),
    "4b0d91b7-d91c-4278-bf20-d77c83dba08d": ("sanaa-downtown", "6491de63-a612-436f-a7e6-95cc27ee8c23"),
}
CODES = ("mock_partner_a", "mock_partner_b")
YEMEN_TIMEZONE = timezone(timedelta(hours=3))


def to_yemen_local_date(dt: datetime) -> date:
    """Converts aware or naive-UTC timestamps to Yemen local calendar date (`Asia/Aden`, `UTC+3`)."""
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return utc_dt.astimezone(YEMEN_TIMEZONE).date()


def yemen_today() -> date:
    return datetime.now(YEMEN_TIMEZONE).date()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def is_within_archive_bounds(
    local_date: date,
    bounds: tuple[date, date] | None = None,
) -> bool:
    """Returns True when `local_date` falls inside the revealed SIM archive interval (inclusive)."""
    archive_start, archive_end = bounds if bounds is not None else archive_date_bounds()
    return archive_start <= local_date <= archive_end


def should_include_live_in_combined(
    local_date: date,
    bounds: tuple[date, date] | None = None,
) -> bool:
    """
    Temporal partition for `combined` mode:
    - Up to `LAST_EXCLUSIVE_DATE`, SIM is authoritative inside the archive and live orders are left out.
    - Later live orders are added next to SIM orders. Their ids never overlap.
    Every live order remains visible in explicit `connected` mode.
    """
    return local_date > LAST_EXCLUSIVE_DATE or not is_within_archive_bounds(local_date, bounds)


class Sample(NamedTuple):
    id: UUID
    external_order_id: str
    source_code: str
    placed_at: datetime
    updated_at: datetime
    total_amount: int
    lines: tuple


@lru_cache(maxsize=1)
def _operations() -> tuple[date, dict[str, dict]]:
    data = json.loads(OPERATIONS_PATH.read_text("utf8"))
    return date.fromisoformat(data["startDate"]), {b["slug"]: b for b in data["branches"]}


@lru_cache(maxsize=1)
def _catalog() -> dict[str, dict]:
    return {m["slug"]: m for m in json.loads(CATALOG_PATH.read_text("utf8"))}


def archive_date_bounds() -> tuple[date, date]:
    """Returns the inclusive dates revealed now: at most 180 complete days, ending yesterday."""
    start, branches = _operations()
    span = len(next(iter(branches.values()))["history"])
    end = min(yemen_today() - timedelta(days=1), start + timedelta(days=span - 1))
    return max(start, end - timedelta(days=WINDOW_DAYS - 1)), end


def samples(tenant) -> dict[UUID, Sample]:
    return _samples(tenant, *archive_date_bounds())


def visible_samples(tenant) -> dict[UUID, Sample]:
    """The complete days plus the orders of today placed up to now. For order screens, never for models."""
    first, last = archive_date_bounds()
    today, now = yemen_today(), utc_now()
    start, branches = _operations()
    span = len(next(iter(branches.values()))["history"])
    rows = samples(tenant)
    if last != today - timedelta(days=1) or today >= start + timedelta(days=span):
        return rows
    return rows | {k: r for k, r in _today_samples(tenant, today).items() if r.placed_at <= now}


# One entry per restaurant; yesterday's window is evicted as the new day is read.
@lru_cache(maxsize=len(SCOPES))
def _samples(tenant, first: date, last: date) -> dict[UUID, Sample]:
    return _read_samples(tenant, first, last)


@lru_cache(maxsize=len(SCOPES))
def _today_samples(tenant, day: date) -> dict[UUID, Sample]:
    return _read_samples(tenant, day, day)


def _read_samples(tenant, first: date, last: date) -> dict[UUID, Sample]:
    slug, _ = SCOPES[str(tenant)]
    menu = _catalog()[slug]
    archive_start, branches = _operations()
    branch = branches[slug]
    rows = {}
    for index in range((first - archive_start).days, (last - archive_start).days + 1):
        count = branch["history"][index]
        midnight = datetime.combine(archive_start + timedelta(days=index), time.min, timezone.utc)
        for slot, token in enumerate(branch["baskets"][index].split(",")[:count]):
            seconds = int(token[1:6])
            placed = midnight + timedelta(seconds=seconds)
            updated = placed + timedelta(minutes=30 + seconds % 31)
            lines = tuple((menu["items"][int(token[i])], int(token[i+1]))
                          for i in range(6, len(token), 2))
            amount = sum(m["price_yer"] * qty for m, qty in lines)
            ref = f"SIM-{menu['branchCode']}-{placed:%Y%m%d}-{slot+1:03}"
            oid = uuid5(tenant, ref)
            rows[oid] = Sample(oid, ref, CODES[int(token[0])], placed, updated, amount+550, lines)
    return rows


# Share of the delivery time at which an order enters each state.
_STEPS = (("NEW", 0), ("PENDING_CONFIRMATION", .04), ("PREPARING", .1), ("READY", .45),
          ("OUT_FOR_DELIVERY", .55), ("DELIVERED", 1))


def _events(row) -> list[tuple[str, datetime]]:
    """The states that the order has already entered, oldest first."""
    now, span = utc_now(), row.updated_at - row.placed_at
    events = [(status, row.placed_at + span * share) for status, share in _STEPS]
    return [e for e in events if e[1] <= now] or events[:1]


def status_of(row) -> str:
    return "DELIVERED" if row.updated_at <= utc_now() else _events(row)[-1][0]


async def scope(db, principal, branch_id=None):
    tid = principal.tenant_id
    entry = SCOPES.get(str(tid))
    if principal.role != "RESTAURANT_ADMIN" or not entry:
        return None
    bid = UUID(entry[1])
    if branch_id and branch_id != bid:
        return None
    branch = await db.scalar(select(Branch).where(
        Branch.tenant_id == tid, Branch.id == bid, Branch.is_active.is_(True)))
    if not branch:
        return None
    active_branch_link = (
        select(BranchPartnerMapping.id)
        .where(
            BranchPartnerMapping.tenant_id == Integration.tenant_id,
            BranchPartnerMapping.integration_id == Integration.id,
            BranchPartnerMapping.branch_id == bid,
            BranchPartnerMapping.is_active.is_(True),
        )
        .exists()
    )
    partners = (await db.execute(select(
        DeliveryPartner.code, DeliveryPartner.id,
        DeliveryPartner.name, Integration.id.label("integration_id"))
        .join(Integration, Integration.source_id == DeliveryPartner.id)
        .where(
            Integration.tenant_id == tid,
            Integration.is_active.is_(True),
            DeliveryPartner.code.in_(CODES),
            DeliveryPartner.is_active.is_(True),
            active_branch_link,
        )
        .order_by(DeliveryPartner.code.asc(), Integration.id.asc()))).all()
    sources = {p.code: p for p in partners}
    # Require an unambiguous active mapped integration for each of the two training partners.
    if len(sources) != len(CODES) or len(partners) != len(CODES):
        return None
    return branch, sources


def matches(row, sources, filters):
    return (not filters.has_quality_warning and not filters.status_conflict
            and (not filters.statuses or status_of(row) in filters.statuses)
            and (not filters.source_code or row.source_code == filters.source_code)
            and (not filters.source_id or sources[row.source_code].id == filters.source_id)
            and (not filters.search or filters.search.lower() in row.external_order_id.lower())
            and (not filters.placed_from or row.placed_at >= filters.placed_from)
            and (not filters.placed_to or row.placed_at <= filters.placed_to))


def summary(row, scope):
    branch, sources = scope
    partner = sources[row.source_code]
    status, changed_at = _events(row)[-1]
    return OrderSummaryDTO(
        id=row.id, external_order_id=row.external_order_id, source_id=partner.id,
        source_code=row.source_code, source_name=partner.name, branch_id=branch.id,
        branch_code=branch.code, branch_name=branch.name, status=status,
        placed_at=row.placed_at, status_event_time=changed_at, updated_at=changed_at,
        currency="YER", total_amount=row.total_amount, delivery_fee=550,
        items_count=len(row.lines), has_quality_warning=False, status_conflict=False)


def detail(row, scope):
    head = summary(row, scope)
    return OrderDetailDTO(
        **head.model_dump(), received_at=row.placed_at,
        status_received_at=head.updated_at, status_origin="SOURCE", source_status_raw=f"SIM-{head.status}",
        subtotal_amount=row.total_amount-550, tax_total=0, discount_total=0,
        items=[dict(id=uuid5(row.id, str(i)), line_no=i, external_item_id=m["sku"],
                    item_name=m["name"], quantity=q, unit_price=m["price_yer"],
                    line_total=m["price_yer"]*q, options=[])
               for i, (m, q) in enumerate(row.lines, 1)])


def history(row):
    events = _events(row)
    return [
        OrderStatusHistoryEntryDTO(
            id=uuid5(row.id, status), status=status, previous_status=events[i-1][0] if i else None,
            origin="SOURCE", source_status_raw="SIM-"+status, event_time=at, received_at=at,
            mapping_version=1, applied=True, clock_skew_ms=0, transition_kind="NORMAL")
        for i, (status, at) in enumerate(events)]
