"""Dishes sold by delivery apps without a link to the menu."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
import asyncio
import uuid

from fastapi import HTTPException
import pytest

from backend.app.api.v1 import catalog_mapping_health as api
from backend.app.services.unlinked_order_items_service import (
    ChannelInfo,
    SoldLine,
    build_unlinked_items,
)

BRANCH, APP, OTHER_APP, DISH = (uuid.uuid4() for _ in range(4))
NOW = datetime(2026, 12, 31, 9, tzinfo=timezone.utc)
CHANNELS = {
    (BRANCH, APP): ChannelInfo("شارع الخمسين", "wassali", "وصّلي", "castle-a"),
    (BRANCH, OTHER_APP): ChannelInfo("شارع الخمسين", "luqma", "لقمة", "castle-b"),
}


def sold(name, number="W-501", app=APP, orders=1, age=0, price="1500"):
    return SoldLine(BRANCH, app, number, name, orders, orders * 2, Decimal(price), NOW - timedelta(days=age))


def build(lines, links=None, names=None):
    return build_unlinked_items(
        lines=lines, channels=CHANNELS, active_links=links or {}, menu_names=names or {}
    )


def test_one_row_per_app_number_even_when_the_app_renamed_the_dish():
    rows = build([sold("عقدة دجاج", price="1700"), sold("عقده دجاج", orders=3, age=9)])
    assert [(r.item_name, r.orders_count, r.quantity, r.unit_price) for r in rows] == [
        ("عقدة دجاج", 4, 8, Decimal("1700"))
    ]
    assert rows[0].external_store_id == "castle-a"


def test_a_dish_linked_since_leaves_the_list_only_in_that_app():
    rows = build(
        [sold("سلتة"), sold("سلتة", app=OTHER_APP)],
        links={(BRANCH, APP): frozenset({("EXTERNAL_ID", "W-501")})},
    )
    assert [r.partner_name for r in rows] == ["لقمة"]


def test_name_is_the_key_when_the_app_sends_no_number():
    links = {(BRANCH, APP): frozenset({("NORMALIZED_NAME", "سلتة")})}
    assert build([sold(" سلتة ", number=None)], links=links) == []
    # A number never falls back to the name, exactly as order intake works.
    assert len(build([sold("سلتة")], links=links)) == 1


def test_suggests_the_menu_dish_with_the_same_name_and_puts_frequent_dishes_first():
    rows = build([sold("شاي", "1"), sold("فتة  بر", "2", orders=5)], names={"فتة بر": DISH})
    assert [(r.item_name, r.suggested_menu_item_id) for r in rows] == [("فتة  بر", DISH), ("شاي", None)]


def test_a_channel_without_an_active_store_is_left_out():
    assert build([sold("سلتة", app=uuid.uuid4())]) == []


def test_cashier_is_refused(monkeypatch):
    monkeypatch.setattr(api, "clear_rls_context", AsyncMock())
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            api.list_unlinked_order_items(principal=SimpleNamespace(role="CASHIER"), db=AsyncMock())
        )
    assert error.value.status_code == 403
