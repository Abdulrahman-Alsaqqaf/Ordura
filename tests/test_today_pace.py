"""Today's orders against the forecast by this hour, on the simulated history of all seven restaurants."""

from datetime import date, datetime, timedelta, timezone
import os
from types import SimpleNamespace
import uuid

import pytest

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.ml.day_pace import PlacedOrder, compute_day_pace, pace_status
from backend.app.services import training_history as training
from backend.app.services.action_feed_service import build_decision_evidence, is_outdated_signal
from backend.app.services.today_pace_service import TodayPace, build_pace_signal

BRANCH = uuid.uuid4()
NAMES = {"mock_partner_a": "وصّلي", "mock_partner_b": "لقمة"}


def _orders(slug: str, first: date, last: date) -> list[PlacedOrder]:
    tenant = next(uuid.UUID(t) for t, (s, _) in training.SCOPES.items() if s == slug)
    placed = [(r.placed_at.astimezone(training.YEMEN_TIMEZONE), r.source_code)
              for r in training._read_samples(tenant, first, last).values()]
    return [PlacedOrder(at.date(), at.hour + at.minute / 60, app) for at, app in placed]


def _pace(slug: str, day: date, hour: float):
    orders = _orders(slug, day - timedelta(days=181), day)
    return compute_day_pace(orders, orders, today=day, hour=hour, apps=training.CODES)


@pytest.mark.parametrize(
    ("orders", "expected", "status"),
    [(12, 10, "USUAL"), (20, 10, "ABOVE"), (2, 10, "BELOW"), (0, 5, "USUAL"), (7, 2, "USUAL"), (16, 5.9, "ABOVE")],
)
def test_only_a_wide_gap_counts_as_unusual(orders, expected, status) -> None:
    assert pace_status(orders, expected) == status


def test_a_quiet_day_becomes_an_urgent_alert_that_names_the_apps() -> None:
    pace = _pace("sanaa-shawaya-altazaj", date(2027, 1, 27), 16)
    signal = build_pace_signal(TodayPace(pace, NAMES, ()), branch_id=BRANCH)
    assert (pace.status, pace.orders) == ("BELOW", 3)
    assert signal.title_ar == "طلبات اليوم أقل من المتوقع"
    assert "وصّلي ولقمة" in signal.expected_impact_ar
    assert signal.target_route == "/integrations"
    row = SimpleNamespace(decision_type=signal.decision_type, payload_json=signal.payload_json)
    evidence = build_decision_evidence(row)
    assert (evidence.kind, evidence.current, evidence.at_hour) == ("TODAY", 3, 16)
    assert sum(app.orders for app in evidence.apps) == 3
    # Hours that have not come show only what is expected.
    assert [p.hour for p in evidence.hours if p.orders is None] == list(range(17, 25))
    assert evidence.hours[-1].expected == pace.expected_total


def test_a_busy_day_projects_the_rest_of_the_day_on_top_of_what_arrived() -> None:
    pace = _pace("sanaa-castle", date(2027, 1, 17), 13)
    signal = build_pace_signal(TodayPace(pace, NAMES, (("فتة بر", 10),)), branch_id=BRANCH)
    assert pace.status == "ABOVE"
    assert pace.projected_total == round(pace.orders + pace.expected_total - pace.expected_so_far)
    assert signal.payload_json["dishes"] == [{"name": "فتة بر", "quantity": 10}]


def test_every_restaurant_has_a_pace_and_few_days_raise_an_alert() -> None:
    days = [date(2026, 12, 30) + timedelta(days=i) for i in range(28)]
    for slug, _ in training.SCOPES.values():
        orders = _orders(slug, days[0] - timedelta(days=181), days[-1])
        found = [compute_day_pace(orders, orders, today=d, hour=19, apps=training.CODES) for d in days]
        assert all(found), slug
        assert sum(p.status != "USUAL" for p in found) <= 5, slug


def test_no_pace_without_enough_history() -> None:
    today = date(2027, 1, 17)
    recent = [o for o in _orders("sanaa-castle", today - timedelta(days=30), today)]
    assert compute_day_pace(recent, recent, today=today, hour=15, apps=training.CODES) is None


def test_the_first_days_of_ramadan_are_not_judged_by_ordinary_hours() -> None:
    assert _pace("sanaa-castle", date(2027, 2, 10), 15) is None
    assert _pace("sanaa-castle", date(2027, 2, 24), 15).expected_so_far < 6


@pytest.mark.parametrize(("status", "over"), [("PENDING", True), ("SNOOZED", True), ("ACCEPTED", False)])
def test_an_alert_about_a_day_ends_with_it(status, over) -> None:
    now = datetime(2027, 1, 18, 7, tzinfo=timezone.utc)
    row = SimpleNamespace(
        id=uuid.uuid4(), status=status, decision_type="DEMAND_ANOMALY", source_type="TODAY_PACE", updated_at=now,
        payload_json={"indicator": "TODAY_PACE", "local_date": "2027-01-17"},
    )
    assert is_outdated_signal(row, seen_ids=set(), checked_sources=frozenset(), now=now) is over
    row.payload_json["local_date"] = "2027-01-18"
    if status == "SNOOZED":
        assert not is_outdated_signal(row, seen_ids=set(), checked_sources=frozenset(), now=now)
