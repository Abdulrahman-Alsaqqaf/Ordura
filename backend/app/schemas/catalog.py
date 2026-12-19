"""
ORDURA Canonical Catalog API Schemas & Query Contracts (Phase 3 Backend Prep — P3-BP-1).

Defines strict, immutable Pydantic v2 DTOs and request/filter contracts for tenant-owned
canonical menu items (`public.menu_items`, Migration 005):
- `MenuItemDTO`: exact 8 public fields (`id`, `internal_sku`, `canonical_name_ar`,
  `canonical_name_en`, `category`, `is_active`, `created_at`, `updated_at`); explicitly
  excludes internal `tenant_id`.
- `MenuItemCreateRequest`: strict creation payload (`extra="forbid"`) covering ONLY the
  5 caller-supplied columns permitted by Migration 005 (`tenant_id` is always derived
  server-side from `principal.tenant_id`).
- `MenuItemUpdateRequest`: strict partial update payload (`extra="forbid"`) covering ONLY
  the 5 updatable columns permitted by Migration 005 (`internal_sku`, `canonical_name_ar`,
  `canonical_name_en`, `category`, `is_active`), rejecting empty bodies and null values on
  non-nullable columns while allowing explicit `null` to clear nullable `canonical_name_en`
  and `category`.
- `MenuItemListFilterParams`: paginated listing filters (`page`, `page_size`, `is_active`,
  `category`, `search`).

Architectural Boundaries:
- Pure schema module: ZERO imports from SQLAlchemy, FastAPI, Starlette, asyncpg,
  adapters, or workers.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
import unicodedata
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.schemas.common import (
    PaginatedResponse,
    validate_nonempty_trimmed_str,
    validate_strict_int,
    validate_strict_utc_datetime,
)
from backend.app.services.catalog_normalization import (
    ALLOWED_CATALOG_NAME_CF_CODEPOINTS,
    MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH,
    MAX_NORMALIZED_NAME_KEY_LENGTH,
    normalize_catalog_item_name,
    normalize_optional_external_item_id,
)

MAX_MENU_ITEM_SKU_LENGTH: int = 64
MAX_MENU_ITEM_NAME_LENGTH: int = 255
MAX_MENU_ITEM_CATEGORY_LENGTH: int = 100
MAX_CATALOG_SEARCH_LENGTH: int = 128
MAX_EXTERNAL_STORE_ID_LENGTH: int = 150
MAX_RAW_ITEM_NAME_INPUT_LENGTH: int = 1024

PARTNER_ITEM_MATCH_METHODS: tuple[str, ...] = ("EXTERNAL_ID", "NORMALIZED_NAME")
PartnerItemMatchMethod = Literal["EXTERNAL_ID", "NORMALIZED_NAME"]

_NON_NULLABLE_UPDATE_FIELDS: tuple[str, ...] = (
    "internal_sku",
    "canonical_name_ar",
    "is_active",
)
_NON_NULLABLE_MAPPING_UPDATE_FIELDS: tuple[str, ...] = (
    "menu_item_id",
    "is_active",
)


def _is_non_whitespace_c0_or_del(ch: str) -> bool:
    code = ord(ch)
    if code == 0x7F:
        return True
    if 0x00 <= code <= 0x1F and ch not in {"\t", "\n", "\r", "\v", "\f"}:
        return True
    return False


def _validate_strict_bool(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{field_name}' must be a boolean.")
    return value


def _validate_catalog_sku(value: Any, *, field_name: str = "internal_sku") -> str:
    """
    Validates a tenant-scoped catalog `internal_sku` (NFC + trim, max 64 chars, preserves
    case, leading zeros, and punctuation; rejects NUL, Cc, Cs, and all Cf).
    """
    if not isinstance(value, str):
        raise ValueError(f"'{field_name}' must be a string.")
    nfc_raw = unicodedata.normalize("NFC", value)
    for ch in nfc_raw:
        if _is_non_whitespace_c0_or_del(ch):
            raise ValueError(
                f"'{field_name}' contains prohibited control character U+{ord(ch):04X}."
            )
    cleaned = nfc_raw.strip()
    if not cleaned:
        raise ValueError(f"'{field_name}' must be non-empty.")
    for ch in cleaned:
        cat = unicodedata.category(ch)
        if ch == "\x00" or cat == "Cc":
            raise ValueError(
                f"'{field_name}' contains prohibited control character U+{ord(ch):04X}."
            )
        if cat == "Cs":
            raise ValueError(
                f"'{field_name}' contains prohibited surrogate codepoint U+{ord(ch):04X}."
            )
        if cat == "Cf":
            raise ValueError(
                f"'{field_name}' contains prohibited format character U+{ord(ch):04X}."
            )
    if len(cleaned) > MAX_MENU_ITEM_SKU_LENGTH:
        raise ValueError(
            f"'{field_name}' exceeds maximum length of {MAX_MENU_ITEM_SKU_LENGTH} characters."
        )
    return cleaned


def _validate_catalog_display_text(
    value: Any,
    *,
    field_name: str,
    max_length: int,
) -> str:
    """
    Validates display text fields (`canonical_name_ar`, `canonical_name_en`, `category`):
    - Applies NFC + trim without casefolding or mutating Arabic diacritics/Tatweel/letters.
    - Preserves `ZWNJ` (`\\u200C`) and `ZWJ` (`\\u200D`); rejects all other `Cf` (Bidi, ZWSP,
      BOM, Soft Hyphen, Word Joiner), `Cc`, `Cs`, empty strings, and lengths > `max_length`.
    """
    if not isinstance(value, str):
        raise ValueError(f"'{field_name}' must be a string.")
    nfc_raw = unicodedata.normalize("NFC", value)
    for ch in nfc_raw:
        if _is_non_whitespace_c0_or_del(ch):
            raise ValueError(
                f"'{field_name}' contains prohibited control character U+{ord(ch):04X}."
            )
    cleaned = nfc_raw.strip()
    if not cleaned:
        raise ValueError(f"'{field_name}' must be non-empty.")
    for ch in cleaned:
        cat = unicodedata.category(ch)
        if ch == "\x00" or cat == "Cc":
            raise ValueError(
                f"'{field_name}' contains prohibited control character U+{ord(ch):04X}."
            )
        if cat == "Cs":
            raise ValueError(
                f"'{field_name}' contains prohibited surrogate codepoint U+{ord(ch):04X}."
            )
        if cat == "Cf" and ch not in ALLOWED_CATALOG_NAME_CF_CODEPOINTS:
            raise ValueError(
                f"'{field_name}' contains prohibited format character U+{ord(ch):04X}."
            )
    if len(cleaned) > max_length:
        raise ValueError(f"'{field_name}' exceeds maximum length of {max_length} characters.")
    return cleaned


class MenuItemDTO(BaseModel):
    """
    Public representation of a tenant-owned canonical menu item (`public.menu_items`).

    Exposes strictly 8 allowlisted fields and excludes internal `tenant_id`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    canonical_name_en: Optional[str] = None
    category: Optional[str] = None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    @field_validator("internal_sku", mode="before")
    @classmethod
    def _val_sku(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(
            v,
            field_name="internal_sku",
            max_length=MAX_MENU_ITEM_SKU_LENGTH,
        )

    @field_validator("canonical_name_ar", mode="before")
    @classmethod
    def _val_name_ar(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(
            v,
            field_name="canonical_name_ar",
            max_length=MAX_MENU_ITEM_NAME_LENGTH,
        )

    @field_validator("canonical_name_en", mode="before")
    @classmethod
    def _val_name_en(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return validate_nonempty_trimmed_str(
            v,
            field_name="canonical_name_en",
            max_length=MAX_MENU_ITEM_NAME_LENGTH,
        )

    @field_validator("category", mode="before")
    @classmethod
    def _val_category(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return validate_nonempty_trimmed_str(
            v,
            field_name="category",
            max_length=MAX_MENU_ITEM_CATEGORY_LENGTH,
        )

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> bool:
        return _validate_strict_bool(v, field_name="is_active")

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def _val_timestamps(cls, v: Any, info: Any) -> datetime:
        return validate_strict_utc_datetime(v, field_name=str(info.field_name))


class MenuItemCreateRequest(BaseModel):
    """
    Request contract for `POST /api/v1/catalog/items`.

    Forbids extra fields (including `id`, `tenant_id`, `created_at`, `updated_at`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    internal_sku: str = Field(..., min_length=1, max_length=MAX_MENU_ITEM_SKU_LENGTH)
    canonical_name_ar: str = Field(..., min_length=1, max_length=MAX_MENU_ITEM_NAME_LENGTH)
    canonical_name_en: Optional[str] = Field(
        default=None,
        max_length=MAX_MENU_ITEM_NAME_LENGTH,
    )
    category: Optional[str] = Field(
        default=None,
        max_length=MAX_MENU_ITEM_CATEGORY_LENGTH,
    )
    is_active: bool = Field(default=True)

    @field_validator("internal_sku", mode="before")
    @classmethod
    def _val_sku(cls, v: Any) -> str:
        return _validate_catalog_sku(v, field_name="internal_sku")

    @field_validator("canonical_name_ar", mode="before")
    @classmethod
    def _val_name_ar(cls, v: Any) -> str:
        return _validate_catalog_display_text(
            v,
            field_name="canonical_name_ar",
            max_length=MAX_MENU_ITEM_NAME_LENGTH,
        )

    @field_validator("canonical_name_en", mode="before")
    @classmethod
    def _val_name_en(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return _validate_catalog_display_text(
            v,
            field_name="canonical_name_en",
            max_length=MAX_MENU_ITEM_NAME_LENGTH,
        )

    @field_validator("category", mode="before")
    @classmethod
    def _val_category(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return _validate_catalog_display_text(
            v,
            field_name="category",
            max_length=MAX_MENU_ITEM_CATEGORY_LENGTH,
        )

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> bool:
        return _validate_strict_bool(v, field_name="is_active")


def _drop_openapi_default(schema: dict[str, Any]) -> None:
    """Removes implicit `default: null` from PATCH OpenAPI field schemas."""
    schema.pop("default", None)


class MenuItemUpdateRequest(BaseModel):
    """
    Partial update & activation/deactivation request for `PATCH /api/v1/catalog/items/{menu_item_id}`.

    - Covers strictly the 5 columns granted for `ordura_app` UPDATE in Migration 005.
    - All 5 fields are optional when omitted (`model_fields_set` tracks explicitly supplied fields).
    - `internal_sku`, `canonical_name_ar`, and `is_active` are strictly NON-NULLABLE in both
      OpenAPI 3.1 schema and runtime validation (`null` rejected with `422`).
    - `canonical_name_en` and `category` remain nullable so explicit `null` clears them to `NULL`.
    - Rejects empty update payloads (`{}`) and any forbidden/unknown extra fields (`422`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    internal_sku: str = Field(
        default=None,  # type: ignore[assignment]
        min_length=1,
        max_length=MAX_MENU_ITEM_SKU_LENGTH,
        json_schema_extra=_drop_openapi_default,
    )
    canonical_name_ar: str = Field(
        default=None,  # type: ignore[assignment]
        min_length=1,
        max_length=MAX_MENU_ITEM_NAME_LENGTH,
        json_schema_extra=_drop_openapi_default,
    )
    canonical_name_en: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=MAX_MENU_ITEM_NAME_LENGTH,
        json_schema_extra=_drop_openapi_default,
    )
    category: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=MAX_MENU_ITEM_CATEGORY_LENGTH,
        json_schema_extra=_drop_openapi_default,
    )
    is_active: bool = Field(
        default=None,  # type: ignore[assignment]
        json_schema_extra=_drop_openapi_default,
    )

    @field_validator("internal_sku", mode="before")
    @classmethod
    def _val_sku(cls, v: Any) -> str:
        if v is None:
            raise ValueError("'internal_sku' cannot be null.")
        return _validate_catalog_sku(v, field_name="internal_sku")

    @field_validator("canonical_name_ar", mode="before")
    @classmethod
    def _val_name_ar(cls, v: Any) -> str:
        if v is None:
            raise ValueError("'canonical_name_ar' cannot be null.")
        return _validate_catalog_display_text(
            v,
            field_name="canonical_name_ar",
            max_length=MAX_MENU_ITEM_NAME_LENGTH,
        )

    @field_validator("canonical_name_en", mode="before")
    @classmethod
    def _val_name_en(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return _validate_catalog_display_text(
            v,
            field_name="canonical_name_en",
            max_length=MAX_MENU_ITEM_NAME_LENGTH,
        )

    @field_validator("category", mode="before")
    @classmethod
    def _val_category(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return _validate_catalog_display_text(
            v,
            field_name="category",
            max_length=MAX_MENU_ITEM_CATEGORY_LENGTH,
        )

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> bool:
        if v is None:
            raise ValueError("'is_active' cannot be null.")
        return _validate_strict_bool(v, field_name="is_active")

    @model_validator(mode="after")
    def _val_nonempty_and_nonnull(self) -> "MenuItemUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one updatable field must be provided.")
        for field_name in _NON_NULLABLE_UPDATE_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"'{field_name}' cannot be null.")
        return self


class MenuItemListFilterParams(BaseModel):
    """Validated query filter & pagination parameters for `GET /api/v1/catalog/items`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    is_active: Optional[bool] = None
    category: Optional[str] = None
    search: Optional[str] = None

    @field_validator("page", mode="before")
    @classmethod
    def _val_page(cls, v: Any) -> int:
        return validate_strict_int(v, field_name="page", min_value=1)

    @field_validator("page_size", mode="before")
    @classmethod
    def _val_page_size(cls, v: Any) -> int:
        val = validate_strict_int(v, field_name="page_size", min_value=1)
        if val > 100:
            raise ValueError("'page_size' must be <= 100.")
        return val

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> Optional[bool]:
        if v is None:
            return None
        return _validate_strict_bool(v, field_name="is_active")

    @field_validator("category", mode="before")
    @classmethod
    def _val_category(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("'category' must be a string.")
        if "\x00" in v:
            raise ValueError("'category' must not contain NUL bytes.")
        cleaned = unicodedata.normalize("NFC", v).strip()
        if not cleaned:
            return None
        if len(cleaned) > MAX_MENU_ITEM_CATEGORY_LENGTH:
            raise ValueError(
                f"'category' exceeds maximum length of {MAX_MENU_ITEM_CATEGORY_LENGTH} characters."
            )
        return cleaned

    @field_validator("search", mode="before")
    @classmethod
    def _val_search(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("'search' must be a string.")
        if "\x00" in v:
            raise ValueError("'search' must not contain NUL bytes.")
        cleaned = unicodedata.normalize("NFC", v).strip()
        if not cleaned:
            return None
        if len(cleaned) > MAX_CATALOG_SEARCH_LENGTH:
            raise ValueError(
                f"'search' exceeds maximum length of {MAX_CATALOG_SEARCH_LENGTH} characters."
            )
        return cleaned


PaginatedMenuItemsResponse = PaginatedResponse[MenuItemDTO]


# =============================================================================
# Trusted Stores & Partner Item Mappings Schemas (`P3-BP-2`, Option A)
# =============================================================================


def _validate_external_store_id_input(
    value: Any,
    *,
    field_name: str = "external_store_id",
) -> str:
    """
    Validates an opaque trusted `external_store_id` identifier (`VARCHAR(150)`):
    applies NFC + boundary strip, preserves case/punctuation/leading zeros, rejects empty,
    NUL, `Cc`, `Cs`, all `Cf`, and length > 150.
    """
    if not isinstance(value, str):
        raise ValueError(f"'{field_name}' must be a string.")
    nfc_raw = unicodedata.normalize("NFC", value)
    for ch in nfc_raw:
        if _is_non_whitespace_c0_or_del(ch):
            raise ValueError(
                f"'{field_name}' contains prohibited control character U+{ord(ch):04X}."
            )
    cleaned = nfc_raw.strip()
    if not cleaned:
        raise ValueError(f"'{field_name}' must be non-empty.")
    for ch in cleaned:
        cat = unicodedata.category(ch)
        if ch == "\x00" or cat == "Cc":
            raise ValueError(
                f"'{field_name}' contains prohibited control character U+{ord(ch):04X}."
            )
        if cat == "Cs":
            raise ValueError(
                f"'{field_name}' contains prohibited surrogate codepoint U+{ord(ch):04X}."
            )
        if cat == "Cf":
            raise ValueError(
                f"'{field_name}' contains prohibited format character U+{ord(ch):04X}."
            )
    if len(cleaned) > MAX_EXTERNAL_STORE_ID_LENGTH:
        raise ValueError(
            f"'{field_name}' exceeds maximum length of {MAX_EXTERNAL_STORE_ID_LENGTH} characters."
        )
    return cleaned


class TrustedStoreDTO(BaseModel):
    """
    Safe, secret-free trusted store discovery DTO returned by `GET /api/v1/catalog/stores`.

    Exposes strictly display/filtering fields derived from `branch_partner_mappings` joined
    with `integrations`, `delivery_partners`, and `branches`. Explicitly excludes `tenant_id`,
    `source_configs`, `adapter_name`, `clock_skew_suspected`, and all credentials/secrets.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: uuid.UUID
    integration_id: uuid.UUID
    source_id: uuid.UUID
    source_code: str
    source_name: str
    branch_id: uuid.UUID
    branch_code: str
    branch_name: str
    external_store_id: str
    is_active: bool
    branch_is_active: bool
    integration_is_active: bool

    @field_validator("source_code", mode="before")
    @classmethod
    def _val_source_code(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="source_code", max_length=50)

    @field_validator("source_name", mode="before")
    @classmethod
    def _val_source_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="source_name", max_length=100)

    @field_validator("branch_code", mode="before")
    @classmethod
    def _val_branch_code(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="branch_code", max_length=50)

    @field_validator("branch_name", mode="before")
    @classmethod
    def _val_branch_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="branch_name", max_length=150)

    @field_validator("external_store_id", mode="before")
    @classmethod
    def _val_ext_store(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(
            v,
            field_name="external_store_id",
            max_length=MAX_EXTERNAL_STORE_ID_LENGTH,
        )

    @field_validator("is_active", "branch_is_active", "integration_is_active", mode="before")
    @classmethod
    def _val_bools(cls, v: Any, info: Any) -> bool:
        return _validate_strict_bool(v, field_name=str(info.field_name))


class TrustedStoreListFilterParams(BaseModel):
    """Validated query filter parameters for `GET /api/v1/catalog/stores`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    integration_id: Optional[uuid.UUID] = None
    branch_id: Optional[uuid.UUID] = None
    is_active: Optional[bool] = None

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> Optional[bool]:
        if v is None:
            return None
        return _validate_strict_bool(v, field_name="is_active")


class PartnerMappingDTO(BaseModel):
    """
    Safe, secret-free partner menu item mapping DTO returned by `/api/v1/catalog/mappings`.

    Exposes strictly allowlisted display and mapping identity fields; excludes internal
    `tenant_id`, `source_configs`, `adapter_name`, and all credentials/secrets.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: uuid.UUID
    integration_id: uuid.UUID
    source_id: uuid.UUID
    source_code: str
    source_name: str
    branch_id: uuid.UUID
    branch_code: str
    branch_name: str
    external_store_id: str
    match_method: PartnerItemMatchMethod
    external_item_id: Optional[str] = None
    normalized_name_key: Optional[str] = None
    menu_item_id: uuid.UUID
    menu_item_sku: str
    menu_item_name_ar: str
    menu_item_is_active: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime

    @field_validator("source_code", mode="before")
    @classmethod
    def _val_source_code(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="source_code", max_length=50)

    @field_validator("source_name", mode="before")
    @classmethod
    def _val_source_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="source_name", max_length=100)

    @field_validator("branch_code", mode="before")
    @classmethod
    def _val_branch_code(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="branch_code", max_length=50)

    @field_validator("branch_name", mode="before")
    @classmethod
    def _val_branch_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="branch_name", max_length=150)

    @field_validator("external_store_id", mode="before")
    @classmethod
    def _val_ext_store(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(
            v,
            field_name="external_store_id",
            max_length=MAX_EXTERNAL_STORE_ID_LENGTH,
        )

    @field_validator("external_item_id", mode="before")
    @classmethod
    def _val_ext_item_id(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return validate_nonempty_trimmed_str(
            v,
            field_name="external_item_id",
            max_length=MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH,
        )

    @field_validator("normalized_name_key", mode="before")
    @classmethod
    def _val_norm_name_key(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return validate_nonempty_trimmed_str(
            v,
            field_name="normalized_name_key",
            max_length=MAX_NORMALIZED_NAME_KEY_LENGTH,
        )

    @field_validator("menu_item_sku", mode="before")
    @classmethod
    def _val_menu_sku(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(
            v,
            field_name="menu_item_sku",
            max_length=MAX_MENU_ITEM_SKU_LENGTH,
        )

    @field_validator("menu_item_name_ar", mode="before")
    @classmethod
    def _val_menu_name_ar(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(
            v,
            field_name="menu_item_name_ar",
            max_length=MAX_MENU_ITEM_NAME_LENGTH,
        )

    @field_validator("menu_item_is_active", "is_active", mode="before")
    @classmethod
    def _val_bools(cls, v: Any, info: Any) -> bool:
        return _validate_strict_bool(v, field_name=str(info.field_name))

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def _val_timestamps(cls, v: Any, info: Any) -> datetime:
        return validate_strict_utc_datetime(v, field_name=str(info.field_name))


class PartnerMappingCreateRequest(BaseModel):
    """
    Request contract for `POST /api/v1/catalog/mappings` (`P3-BP-2`, Option A).

    - Enforces `OAD-01` key normalization & strict `match_method` coupling:
      * `match_method = "EXTERNAL_ID"`: requires valid `external_item_id` normalized via
        `normalize_optional_external_item_id()` and requires `raw_item_name = None`.
      * `match_method = "NORMALIZED_NAME"`: requires `external_item_id = None` and valid
        `raw_item_name` whose deterministic key is computed via `normalize_catalog_item_name()`.
    - Forbids `tenant_id`, `id`, `normalized_name_key`, `created_at`, `updated_at`, or any extra field.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    integration_id: uuid.UUID
    external_store_id: str = Field(..., min_length=1, max_length=MAX_EXTERNAL_STORE_ID_LENGTH)
    menu_item_id: uuid.UUID
    match_method: PartnerItemMatchMethod
    external_item_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH,
    )
    raw_item_name: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=MAX_RAW_ITEM_NAME_INPUT_LENGTH,
    )
    is_active: bool = Field(default=True)

    @field_validator("external_store_id", mode="before")
    @classmethod
    def _val_ext_store(cls, v: Any) -> str:
        return _validate_external_store_id_input(v, field_name="external_store_id")

    @field_validator("external_item_id", mode="before")
    @classmethod
    def _val_ext_item_id(cls, v: Any) -> Optional[str]:
        return normalize_optional_external_item_id(v)

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> bool:
        return _validate_strict_bool(v, field_name="is_active")

    @model_validator(mode="after")
    def _val_match_method_coupling(self) -> "PartnerMappingCreateRequest":
        if self.match_method == "EXTERNAL_ID":
            if self.external_item_id is None:
                raise ValueError(
                    "'external_item_id' is required when match_method is 'EXTERNAL_ID'."
                )
            if self.raw_item_name is not None:
                raise ValueError(
                    "'raw_item_name' must be null/omitted when match_method is 'EXTERNAL_ID'."
                )
        elif self.match_method == "NORMALIZED_NAME":
            if self.external_item_id is not None:
                raise ValueError(
                    "'external_item_id' must be null/omitted when match_method is 'NORMALIZED_NAME'."
                )
            if self.raw_item_name is None:
                raise ValueError(
                    "'raw_item_name' is required when match_method is 'NORMALIZED_NAME'."
                )
            # Validate deterministic OAD-01 normalization at the schema boundary
            normalize_catalog_item_name(self.raw_item_name)
        return self


class PartnerMappingUpdateRequest(BaseModel):
    """
    In-place update request for `PATCH /api/v1/catalog/mappings/{mapping_id}` (`Option A`).

    - Covers strictly the 2 columns granted for `ordura_app` UPDATE in Migration 005:
      `menu_item_id` and `is_active`.
    - Both fields are optional when omitted (`model_fields_set` tracks supplied fields) and
      strictly NON-NULLABLE in both OpenAPI 3.1 schema and runtime validation (`null` -> `422`).
    - Rejects empty body (`{}`) and any identity/scope or extra field (`422` via `extra="forbid"`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    menu_item_id: uuid.UUID = Field(
        default=None,  # type: ignore[assignment]
        json_schema_extra=_drop_openapi_default,
    )
    is_active: bool = Field(
        default=None,  # type: ignore[assignment]
        json_schema_extra=_drop_openapi_default,
    )

    @field_validator("menu_item_id", mode="before")
    @classmethod
    def _val_menu_item_id(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("'menu_item_id' cannot be null.")
        return v

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> bool:
        if v is None:
            raise ValueError("'is_active' cannot be null.")
        return _validate_strict_bool(v, field_name="is_active")

    @model_validator(mode="after")
    def _val_nonempty_and_nonnull(self) -> "PartnerMappingUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one updatable field ('menu_item_id' or 'is_active') must be provided.")
        for field_name in _NON_NULLABLE_MAPPING_UPDATE_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"'{field_name}' cannot be null.")
        return self


class PartnerMappingListFilterParams(BaseModel):
    """Validated query filter & pagination parameters for `GET /api/v1/catalog/mappings`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    integration_id: Optional[uuid.UUID] = None
    branch_id: Optional[uuid.UUID] = None
    external_store_id: Optional[str] = None
    menu_item_id: Optional[uuid.UUID] = None
    match_method: Optional[PartnerItemMatchMethod] = None
    is_active: Optional[bool] = None

    @field_validator("page", mode="before")
    @classmethod
    def _val_page(cls, v: Any) -> int:
        return validate_strict_int(v, field_name="page", min_value=1)

    @field_validator("page_size", mode="before")
    @classmethod
    def _val_page_size(cls, v: Any) -> int:
        val = validate_strict_int(v, field_name="page_size", min_value=1)
        if val > 100:
            raise ValueError("'page_size' must be <= 100.")
        return val

    @field_validator("external_store_id", mode="before")
    @classmethod
    def _val_ext_store(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("'external_store_id' must be a string.")
        if "\x00" in v:
            raise ValueError("'external_store_id' must not contain NUL bytes.")
        cleaned = unicodedata.normalize("NFC", v).strip()
        if not cleaned:
            return None
        if len(cleaned) > MAX_EXTERNAL_STORE_ID_LENGTH:
            raise ValueError(
                f"'external_store_id' exceeds maximum length of {MAX_EXTERNAL_STORE_ID_LENGTH} characters."
            )
        return cleaned

    @field_validator("is_active", mode="before")
    @classmethod
    def _val_is_active(cls, v: Any) -> Optional[bool]:
        if v is None:
            return None
        return _validate_strict_bool(v, field_name="is_active")


PaginatedPartnerMappingsResponse = PaginatedResponse[PartnerMappingDTO]

__all__ = [
    "MAX_MENU_ITEM_SKU_LENGTH",
    "MAX_MENU_ITEM_NAME_LENGTH",
    "MAX_MENU_ITEM_CATEGORY_LENGTH",
    "MAX_CATALOG_SEARCH_LENGTH",
    "MAX_EXTERNAL_STORE_ID_LENGTH",
    "MAX_RAW_ITEM_NAME_INPUT_LENGTH",
    "PARTNER_ITEM_MATCH_METHODS",
    "PartnerItemMatchMethod",
    "MenuItemDTO",
    "MenuItemCreateRequest",
    "MenuItemUpdateRequest",
    "MenuItemListFilterParams",
    "PaginatedMenuItemsResponse",
    "TrustedStoreDTO",
    "TrustedStoreListFilterParams",
    "PartnerMappingDTO",
    "PartnerMappingCreateRequest",
    "PartnerMappingUpdateRequest",
    "PartnerMappingListFilterParams",
    "PaginatedPartnerMappingsResponse",
]
