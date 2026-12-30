"""Yemen (Sana'a) calendar used by the demand model and by the operations simulation.

Pure standard library. Lunar dates are astronomical expectations: the announced date can move by
one day, so confirm them each year. A date outside the table is treated as an ordinary day.
"""

from __future__ import annotations

from datetime import date, timedelta

# Published 2026 list: https://en.wikipedia.org/wiki/2026_in_Yemen. 2027 lunar dates are expected dates.
RAMADAN_PERIODS: tuple[tuple[date, date], ...] = (
    (date(2026, 2, 18), date(2026, 3, 19)),
    (date(2027, 2, 8), date(2027, 3, 9)),
)
EID_PERIODS: tuple[tuple[date, date], ...] = (
    (date(2026, 3, 20), date(2026, 3, 23)),
    (date(2026, 5, 27), date(2026, 5, 30)),
    (date(2027, 3, 10), date(2027, 3, 13)),
    (date(2027, 5, 16), date(2027, 5, 19)),
)
PUBLIC_HOLIDAYS: frozenset[date] = frozenset(
    {
        date(2026, 5, 1), date(2026, 5, 22), date(2026, 6, 16), date(2026, 8, 25),
        date(2026, 9, 26), date(2026, 10, 14), date(2026, 11, 30),
        date(2027, 5, 1), date(2027, 5, 22), date(2027, 6, 6),
    }
)


def is_ramadan(day: date) -> bool:
    return any(start <= day <= end for start, end in RAMADAN_PERIODS)


def is_eid_first_day(day: date) -> bool:
    return any(day == start for start, _ in EID_PERIODS)


def is_eid(day: date) -> bool:
    return any(start <= day <= end for start, end in EID_PERIODS)


def is_public_holiday(day: date) -> bool:
    return day in PUBLIC_HOLIDAYS


def is_early_month(day: date) -> bool:
    """First week of the month, when salaries that are paid monthly are usually spent."""
    return day.day <= 7


def is_late_month(day: date) -> bool:
    return (day + timedelta(days=7)).month != day.month


__all__ = [
    "EID_PERIODS", "PUBLIC_HOLIDAYS", "RAMADAN_PERIODS", "is_early_month", "is_eid",
    "is_eid_first_day", "is_late_month", "is_public_holiday", "is_ramadan",
]
