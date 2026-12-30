"""Weighted ridge regression over the Yemen calendar: the machine-learning model served by the API.

The weights are learned per series from that series' own history. Standard library only, so it runs in the
512 MB API process (`DEC-03` keeps numpy and scikit-learn out of it). Features are known in advance for any
future date, therefore a forecast never needs an observation from the forecast window.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from typing import Sequence

from backend.app.ml import yemen_calendar as cal
from backend.app.ml.contracts import DailySeriesPoint

CALENDAR_RIDGE_MODEL: str = "YemenCalendarRidge"
MIN_TRAINING_DAYS: int = 28
HALF_LIFE_DAYS: float = 45.0
RIDGE_PENALTY: float = 2.0
RECENT_DAYS: int = 14
WEEKDAY_CODES: tuple[str, ...] = (
    "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY",
)


def calendar_features(day: date) -> tuple[float, ...]:
    weekday = day.weekday()
    ramadan = cal.is_ramadan(day)
    return (
        1.0,
        *(float(weekday == k and not ramadan) for k in range(7)),
        float(ramadan),
        float(cal.is_eid_first_day(day)),
        float(cal.is_eid(day) and not cal.is_eid_first_day(day)),
        float(cal.is_public_holiday(day)),
        float(cal.is_early_month(day)),
        float(cal.is_late_month(day)),
    )


def _cholesky(matrix: list[list[float]]) -> tuple[tuple[float, ...], ...]:
    size = len(matrix)
    lower = [[0.0] * size for _ in range(size)]
    for i in range(size):
        for j in range(i + 1):
            rest = matrix[i][j] - sum(lower[i][k] * lower[j][k] for k in range(j))
            lower[i][j] = rest ** 0.5 if i == j else rest / lower[j][j]
    return tuple(tuple(row) for row in lower)


@lru_cache(maxsize=32)
def _design(start: date, days: int):
    """Rows, weights and factorised normal matrix. Series of one branch share the same dates."""
    rows = tuple(calendar_features(start + timedelta(days=i)) for i in range(days))
    weights = tuple(0.5 ** ((days - 1 - i) / HALF_LIFE_DAYS) for i in range(days))
    size = len(rows[0])
    gram = [[0.0] * size for _ in range(size)]
    for row, weight in zip(rows, weights):
        active = [k for k in range(size) if row[k]]
        for i in active:
            for j in active:
                gram[i][j] += weight
    for i in range(size):
        gram[i][i] += RIDGE_PENALTY if i else 1e-6  # the intercept is not shrunk
    return rows, weights, _cholesky(gram)


def _fit(points: Sequence[DailySeriesPoint]) -> list[float]:
    """Learns one weight per calendar feature from `points` (consecutive days)."""
    if len(points) < MIN_TRAINING_DAYS:
        raise ValueError(f"{CALENDAR_RIDGE_MODEL} requires at least {MIN_TRAINING_DAYS} history days.")
    values = [float(p.value) for p in points]
    rows, weights, lower = _design(points[0].local_date, len(points))
    size = len(lower)
    target = [sum(w * r[k] * y for r, w, y in zip(rows, weights, values) if r[k]) for k in range(size)]
    forward: list[float] = []
    for i in range(size):
        forward.append((target[i] - sum(lower[i][k] * forward[k] for k in range(i))) / lower[i][i])
    beta = [0.0] * size
    for i in reversed(range(size)):
        beta[i] = (forward[i] - sum(lower[k][i] * beta[k] for k in range(i + 1, size))) / lower[i][i]
    return beta


def predict_calendar_ridge(points: Sequence[DailySeriesPoint], *, horizon_days: int) -> list[float]:
    """Fits on `points` (consecutive days) and predicts the following `horizon_days`, never below zero."""
    beta = _fit(points)
    values = [float(p.value) for p in points]
    rows = _design(points[0].local_date, len(points))[0]

    def fitted(row: Sequence[float]) -> float:
        return sum(b * x for b, x in zip(beta, row))

    recent = range(len(values) - RECENT_DAYS, len(values))
    shift = 0.5 * sum(values[i] - fitted(rows[i]) for i in recent) / RECENT_DAYS
    last = points[-1].local_date
    return [
        max(0.0, fitted(calendar_features(last + timedelta(days=step))) + shift)
        for step in range(1, horizon_days + 1)
    ]


def calendar_effects(points: Sequence[DailySeriesPoint]) -> list[tuple[str, float]]:
    """
    What the model learned, as `(code, change against an average day)`: 0.2 means 20% more orders.

    Weekdays are compared with the average weekday. Other effects come on top of the weekday, and are left
    out when the history holds fewer than two such days, because then nothing was learned about them.
    """
    beta = _fit(points)
    rows = _design(points[0].local_date, len(points))[0]
    mean_weekday = sum(beta[1:8]) / 7
    average = beta[0] + mean_weekday
    if average <= 0:
        return []
    effects = [(code, (beta[k] - mean_weekday) / average) for k, code in enumerate(WEEKDAY_CODES, 1)]
    for code, k in (("PUBLIC_HOLIDAY", 11), ("EARLY_MONTH", 12), ("LATE_MONTH", 13)):
        if sum(row[k] for row in rows) >= 2:
            effects.append((code, beta[k] / average))
    return effects


__all__ = ["CALENDAR_RIDGE_MODEL", "MIN_TRAINING_DAYS", "calendar_effects", "calendar_features", "predict_calendar_ridge"]
