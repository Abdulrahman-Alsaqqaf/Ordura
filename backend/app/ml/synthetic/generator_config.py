"""
Configuration & Timezone/Precision Helpers for the ORDURA 180-Day Synthetic Generator.

Enforces:
- Deterministic `seed` (default `20261225`) and fixed calendar window (`days=180`,
  defaulting to local end date `2026-12-24` in `Asia/Aden`) so runs on different
  wall-clock dates produce identical byte-for-byte outputs.
- Yemeni market localization (`currency="YER"`, `Asia/Aden` UTC+03:00 converted to
  UTC `TIMESTAMPTZ` with `microsecond % 1000 == 0` so `content_hash v1` millisecond
  truncation and PostgreSQL `R1` microsecond equality never drift).
- Strictly whole-integer `YER` monetary validation (zero fractional rials).
- Zero external dependencies and zero bare `assert` statements.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_SEED: int = 20261225
DEFAULT_DAYS: int = 180
DEFAULT_ANCHOR_END_LOCAL_DATE: date = date(2026, 12, 24)

YEMEN_CURRENCY: str = "YER"
YEMEN_TIMEZONE_NAME: str = "Asia/Aden"
SYNTHETIC_EMAIL_DOMAIN: str = "ordura.example"

# Yemen (`Asia/Aden`) uses a permanent fixed UTC+03:00 offset with zero DST transitions.
ADEN_FIXED_TIMEZONE: timezone = timezone(timedelta(hours=3), name=YEMEN_TIMEZONE_NAME)


def resolve_aden_timezone() -> tzinfo:
    """Resolves IANA `Asia/Aden` when system tzdata exists, falling back cleanly to UTC+03:00."""
    try:
        return ZoneInfo(YEMEN_TIMEZONE_NAME)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return ADEN_FIXED_TIMEZONE


def ensure_utc_millisecond_precision(dt: datetime) -> datetime:
    """
    Normalizes a timezone-aware `datetime` to UTC and enforces `microsecond % 1000 == 0`
    so `TIMESTAMPTZ` values match `content_hash v1` (`YYYY-MM-DDTHH:MM:SS.sssZ`) identically.
    """
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware before UTC normalization.")
    utc_dt = dt.astimezone(timezone.utc)
    ms_micro = (utc_dt.microsecond // 1000) * 1000
    return utc_dt.replace(microsecond=ms_micro)


def local_aden_to_utc_ms(
    local_day: date,
    *,
    hour: int,
    minute: int,
    second: int = 0,
    millisecond: int = 0,
    aden_tz: tzinfo | None = None,
) -> datetime:
    """Constructs a local `Asia/Aden` timestamp and converts it to millisecond-aligned UTC."""
    if millisecond < 0 or millisecond >= 1000:
        raise ValueError(f"millisecond must be in 0..999, got {millisecond}.")
    tz = aden_tz if aden_tz is not None else resolve_aden_timezone()
    local_dt = datetime.combine(
        local_day,
        time(
            hour=hour,
            minute=minute,
            second=second,
            microsecond=millisecond * 1000,
        ),
        tzinfo=tz,
    )
    return ensure_utc_millisecond_precision(local_dt)


def format_utc_ms_iso(dt: datetime) -> str:
    """
    Formats a timezone-aware `datetime` strictly as UTC ISO-8601 with millisecond precision:
    `YYYY-MM-DDTHH:MM:SS.sssZ` (exact parity with `OrderManagementService.format_utc_ms_iso`).
    """
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware UTC before ISO formatting.")
    utc_dt = dt.astimezone(timezone.utc)
    if utc_dt.microsecond % 1000 != 0:
        raise ValueError(
            f"Sub-millisecond microsecond drift detected in timestamp: {utc_dt.isoformat()}"
        )
    ms = utc_dt.microsecond // 1000
    return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{ms:03d}Z"


def validate_whole_yer_amount(amount: int, *, field_name: str, allow_zero: bool = True) -> int:
    """Validates that a monetary amount is a strict Python `int` (not `bool`/`float`) in whole YER."""
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise ValueError(
            f"Monetary field '{field_name}' must be a whole integer YER amount, got {type(amount).__name__}."
        )
    min_allowed = 0 if allow_zero else 1
    if amount < min_allowed:
        raise ValueError(
            f"Monetary field '{field_name}' must be >= {min_allowed} YER, got {amount}."
        )
    if amount > 99_999_999_999:
        raise ValueError(
            f"Monetary field '{field_name}' exceeds NUMERIC(14, 3) integer bound: {amount}."
        )
    return amount


@dataclass(frozen=True)
class SyntheticGeneratorConfig:
    """Immutable configuration for the deterministic ORDURA synthetic dataset generator."""

    seed: int = DEFAULT_SEED
    days: int = DEFAULT_DAYS
    end_local_date: date = DEFAULT_ANCHOR_END_LOCAL_DATE
    currency: str = YEMEN_CURRENCY
    local_timezone: str = YEMEN_TIMEZONE_NAME
    base_cancellation_rate: float = 0.072
    skipped_states_rate: float = 0.042
    unmapped_item_order_rate: float = 0.125
    unapplied_duplicate_event_rate: float = 0.022
    promo_discount_order_rate: float = 0.185

    def __post_init__(self) -> None:
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError("seed must be an integer.")
        if isinstance(self.days, bool) or not isinstance(self.days, int) or self.days < 7 or self.days > 730:
            raise ValueError("days must be an integer between 7 and 730.")
        if not isinstance(self.end_local_date, date) or isinstance(self.end_local_date, datetime):
            raise ValueError("end_local_date must be a datetime.date instance.")
        if self.currency != YEMEN_CURRENCY:
            raise ValueError(f"currency must be '{YEMEN_CURRENCY}', got {self.currency!r}.")
        if self.local_timezone != YEMEN_TIMEZONE_NAME:
            raise ValueError(
                f"local_timezone must be '{YEMEN_TIMEZONE_NAME}', got {self.local_timezone!r}."
            )
        for rate_name in (
            "base_cancellation_rate",
            "skipped_states_rate",
            "unmapped_item_order_rate",
            "unapplied_duplicate_event_rate",
            "promo_discount_order_rate",
        ):
            val = getattr(self, rate_name)
            if not isinstance(val, (int, float)) or isinstance(val, bool) or val < 0.0 or val > 0.8:
                raise ValueError(f"Invalid probability rate for {rate_name}: {val!r}.")

    @property
    def start_local_date(self) -> date:
        """Inclusive start date of the `days`-long local `Asia/Aden` window."""
        return self.end_local_date - timedelta(days=self.days - 1)


__all__ = [
    "ADEN_FIXED_TIMEZONE",
    "DEFAULT_ANCHOR_END_LOCAL_DATE",
    "DEFAULT_DAYS",
    "DEFAULT_SEED",
    "SYNTHETIC_EMAIL_DOMAIN",
    "SyntheticGeneratorConfig",
    "YEMEN_CURRENCY",
    "YEMEN_TIMEZONE_NAME",
    "ensure_utc_millisecond_precision",
    "format_utc_ms_iso",
    "local_aden_to_utc_ms",
    "resolve_aden_timezone",
    "validate_whole_yer_amount",
]
