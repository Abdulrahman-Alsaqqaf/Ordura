"""Simulated operation of the seven Sana'a restaurants. NOT real sales.

Every order produced here is synthetic: ids start with ``SIM-`` and the exported file carries a
``provenance`` block. Menu names and prices come from published menus
(``docs/development/sanaa_menu_research.md``). Demand levels and effect sizes are assumptions, listed in
``docs/development/sanaa_operations_simulation.md``; no restaurant supplied sales records.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import math
from random import Random
from typing import Sequence

from backend.app.ml import yemen_calendar as cal

FIRST_HOUR = 7
LAST_HOUR = 22

# Local-hour weights 07:00..22:00. Lunch leads, demand sinks during the afternoon qat session, then dinner.
_LUNCH_HOUSE = (1, 2, 2, 2, 5, 14, 20, 15, 6, 2, 2, 4, 7, 8, 6, 3)
_FAST_FOOD = (0, 0, 1, 2, 4, 9, 12, 9, 5, 3, 4, 8, 13, 15, 11, 6)
_CAFE = (0, 1, 2, 3, 3, 4, 5, 5, 6, 9, 11, 12, 13, 13, 10, 6)
_FRIDAY_LUNCH = (0, 0, 1, 1, 1, 8, 26, 24, 9, 2, 2, 4, 6, 7, 5, 2)  # after Friday prayer
# Restaurants work from shortly before iftar; orders after 22:59 are outside the simulated range.
_RAMADAN = (0, 0, 0, 0, 0, 0, 0, 0, 3, 14, 24, 8, 9, 14, 15, 10)

_FAMILY_WEEK = (0.92, 0.93, 0.98, 1.14, 1.42, 1.02, 0.90)  # Monday..Sunday
_EVENING_WEEK = (0.90, 0.91, 0.98, 1.38, 1.22, 1.03, 0.92)

# Average rainy days per month in Sana'a (weatherspark.com/y/103163).
_RAINY_DAYS = {1: .4, 2: .3, 3: .5, 4: .7, 5: .5, 6: .3, 7: .8, 8: 1.1, 9: .4, 10: .4, 11: .4, 12: .4}


@dataclass(frozen=True)
class RestaurantProfile:
    orders_per_day: float
    yearly_growth: float
    week: tuple[float, ...]
    hours: tuple[int, ...]
    mains: dict[int, float]
    sides: dict[int, float] = field(default_factory=dict)  # probability next to any main dish
    pairs: dict[int, tuple[int, float]] = field(default_factory=dict)  # main -> (companion, probability)
    item_growth: dict[int, float] = field(default_factory=dict)  # multiplier reached after a year
    friday_items: dict[int, float] = field(default_factory=dict)
    cold_items: frozenset[int] = frozenset()
    ramadan: float = 0.85
    partner_a_share: float = 0.5


PROFILES: dict[str, RestaurantProfile] = {
    "sanaa-shaibani-golden": RestaurantProfile(
        22, .16, _FAMILY_WEEK, _LUNCH_HOUSE, {0: 10, 1: 3.5, 2: 6}, {3: .40, 4: .34, 5: .16},
        item_growth={2: 1.5, 1: .6}, partner_a_share=.54),
    "sanaa-shawaya-altazaj": RestaurantProfile(
        17, .10, _FAMILY_WEEK, _LUNCH_HOUSE, {0: 6, 1: 5, 2: 5, 4: 4, 5: 3.5}, {3: .55},
        item_growth={1: 1.4, 4: .7}, friday_items={0: 1.35, 1: 1.35}, partner_a_share=.49),
    "sanaa-pastry-pioneer": RestaurantProfile(
        11, .22, _EVENING_WEEK, _FAST_FOOD, {0: 5, 1: 6, 2: 5, 3: 4, 4: 1.4, 5: 1.2},
        pairs={1: (2, .32), 0: (3, .22)}, item_growth={4: 1.8, 3: .65}, ramadan=.95, partner_a_share=.44),
    "sanaa-almathaq-alraqi": RestaurantProfile(
        8, .05, _FAMILY_WEEK, _LUNCH_HOUSE, {0: 7, 1: 5.5, 2: 4, 4: 3}, {3: .42},
        item_growth={0: .75, 4: 1.3}, friday_items={1: 1.6}, cold_items=frozenset({3}), partner_a_share=.39),
    "sanaa-castle": RestaurantProfile(
        26, .12, _FAMILY_WEEK, _LUNCH_HOUSE, {0: 8, 1: 3, 2: 4, 4: 1.8, 5: 1}, {3: .36},
        item_growth={2: .7, 4: 1.5}, friday_items={1: 1.9, 5: 1.6}, partner_a_share=.55),
    "sanaa-hazem": RestaurantProfile(
        20, .18, _EVENING_WEEK, _FAST_FOOD, {0: 8, 1: 6, 2: 4, 3: 4, 4: 1.8, 5: 1.2},
        pairs={3: (1, .24)}, item_growth={1: 1.5, 2: .6}, ramadan=.90, partner_a_share=.50),
    "sanaa-downtown": RestaurantProfile(
        13, .14, _EVENING_WEEK, _CAFE, {0: 5, 1: 4, 2: 4, 3: 4.5, 4: 3, 7: 1.5}, {6: .20, 5: .14},
        pairs={0: (3, .30)}, item_growth={4: 1.4, 1: .7}, cold_items=frozenset({0, 1, 2, 4}),
        ramadan=1.10, partner_a_share=.45),
}


@dataclass(frozen=True)
class SimulatedDay:
    day: date
    delivered: int
    cancelled: int
    tokens: tuple[str, ...]  # delivered orders first; see `encode_order`


def _poisson(rng: Random, mean: float) -> int:
    limit, product, count = math.exp(-mean), rng.random(), 0
    while product > limit:
        product *= rng.random()
        count += 1
    return count


def encode_order(channel: int, utc_second: int, lines: Sequence[tuple[int, int]]) -> str:
    """Channel digit + five UTC seconds digits + one (item index, quantity) digit pair per line."""
    return f"{channel}{utc_second:05}" + "".join(f"{item}{qty}" for item, qty in lines)


def city_events(start: date, days: int, seed: str) -> tuple[set[date], dict[date, int]]:
    """Events shared by all restaurants: rainy days, and days when one delivery app was down."""
    rng = Random(f"{seed}:city")
    rain, outages = set(), {}
    for offset in range(days):
        day = start + timedelta(days=offset)
        if rng.random() < _RAINY_DAYS[day.month] / 30:
            rain.add(day)
        if rng.random() < 1 / 60:
            outages[day] = rng.randrange(2)
    return rain, outages


def calendar_multiplier(profile: RestaurantProfile, day: date) -> float:
    value = 1.0
    if cal.is_ramadan(day):
        value *= profile.ramadan
    else:
        value *= profile.week[day.weekday()]
    if cal.is_eid_first_day(day):
        value *= 0.45
    elif cal.is_eid(day):
        value *= 1.25
    elif cal.is_public_holiday(day):
        value *= 1.12
    if cal.is_early_month(day):
        value *= 1.10
    elif cal.is_late_month(day):
        value *= 0.93
    return value


def _hours(profile: RestaurantProfile, day: date) -> tuple[int, ...]:
    if cal.is_ramadan(day):
        return _RAMADAN
    if day.weekday() == 4 and profile.hours is _LUNCH_HOUSE:
        return _FRIDAY_LUNCH
    return profile.hours


def simulate_restaurant(
    slug: str, *, item_count: int, start: date, days: int, seed: str
) -> tuple[SimulatedDay, ...]:
    """Simulates one restaurant day by day. A longer run keeps every earlier day unchanged."""
    profile = PROFILES[slug]
    used = {*profile.mains, *profile.sides, *(c for c, _ in profile.pairs.values())}
    if used != set(range(item_count)):
        raise ValueError(f"Profile items for {slug} do not match the catalog")
    rng = Random(f"{seed}:{slug}")
    rain, outages = city_events(start, days, seed)
    level, campaign_item, campaign_left = 0.0, -1, 0
    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        progress = offset / 365
        # Slowly moving local conditions that no calendar explains.
        level = 0.75 * level + rng.gauss(0, 0.06)
        mean = (profile.orders_per_day * (1 + profile.yearly_growth * progress)
                * calendar_multiplier(profile, day) * math.exp(level))
        if day in rain:
            mean *= 1.10
        if day in outages:
            mean *= 0.72
        if campaign_left:
            campaign_left -= 1
            mean *= 1.08
        elif rng.random() < 1 / 45:
            campaign_item, campaign_left = rng.choice(list(profile.mains)), 6
        sold_out = {i for i in range(item_count) if rng.random() < 0.012}
        count = _poisson(rng, mean)
        cancel_rate = 0.045 + 0.03 * (day in rain) + 0.04 * (day in outages)
        cancelled = sum(rng.random() < cancel_rate for _ in range(count))
        hours = _hours(profile, day)
        weights = {}
        for item, weight in profile.mains.items():
            weight *= 1 + (profile.item_growth.get(item, 1) - 1) * progress
            if day.weekday() == 4:
                weight *= profile.friday_items.get(item, 1)
            if item in profile.cold_items and day.month in (11, 12, 1, 2):
                weight *= 0.65
            if campaign_left and item == campaign_item:
                weight *= 1.45
            weights[item] = weight
        tokens = []
        for _ in range(count + cancelled):
            hour = rng.choices(range(FIRST_HOUR, LAST_HOUR + 1), hours)[0]
            # Sana'a is UTC+3, so 07:00..22:59 local stays on the same UTC date.
            second = (hour - 3) * 3600 + rng.randrange(3600)
            channel = int(rng.random() >= profile.partner_a_share)
            if day in outages:
                channel = 1 - outages[day]
            open_mains = [i for i in weights if i not in sold_out or hour < 13] or list(weights)
            main = rng.choices(open_mains, [weights[i] for i in open_mains])[0]
            chosen = [main]
            companion = profile.pairs.get(main)
            if companion and companion[0] not in sold_out and rng.random() < companion[1]:
                chosen.append(companion[0])
            for side, chance in profile.sides.items():
                if side in profile.cold_items and day.month in (11, 12, 1, 2):
                    chance *= 0.7
                if len(chosen) < 3 and side not in sold_out and rng.random() < chance:
                    chosen.append(side)
            group = 1.5 if day.weekday() == 4 or cal.is_eid(day) else 1
            lines = [(i, rng.choices((1, 2, 3), (76, 19 * group, 5 * group))[0]) for i in chosen]
            tokens.append(encode_order(channel, second, lines))
        result.append(SimulatedDay(day, count, cancelled, tuple(tokens)))
    return tuple(result)


__all__ = ["PROFILES", "RestaurantProfile", "SimulatedDay", "encode_order", "simulate_restaurant"]
