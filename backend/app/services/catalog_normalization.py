"""
ORDURA Deterministic Catalog Name & External Item ID Normalization (Phase 3 Backend Prep — P3-BP-1, OAD-01).

Implements the two strictly separated pure normalization functions approved in
`docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md §3.1`:

1. `normalize_catalog_item_name(raw: str) -> str`:
   - Used exclusively for computing `partner_menu_item_mappings.normalized_name_key` during
     mapping creation (`P3-BP-2`) and `APPLY_EVENT` fallback catalog lookup (`P3-BP-3`).
   - NEVER alters displayed product names (`order_items.item_name`, `menu_items.canonical_name_ar`).
   - Enforces the exact 8-step order:
     (1) Unicode NFC (NO NFKC, NO NFKD, NO fuzzy matching)
     (2) Permitted Unicode whitespace (ASCII space, NBSP, \\t, \\n, \\r, \\v, \\f, NEL, Zs, Zl, Zp) -> `' '`
     (3) Collapse consecutive `' '` and strip leading/trailing `' '`
     (4) Reject remaining control characters (`Cc`, including `NUL` and non-whitespace C0/C1) and surrogates (`Cs`)
     (5) Explicit `Cf` handling: PRESERVE `ZWNJ` (`\\u200C`) and `ZWJ` (`\\u200D`); REJECT all other `Cf`
         (Bidi controls, ZWSP, BOM, Soft Hyphen, Word Joiner, etc.)
     (6) Deterministic `str.casefold()`
     (7) Reject empty result (`""`)
     (8) Enforce post-normalization max length `<= 255` (`VARCHAR(255)`)
   - Preserves 100% of Arabic spelling distinctions: diacritics, Tatweel (`\\u0640`), hamza variants
     (`أ`/`إ`/`آ`/`ا`), `ة` vs `ه`, and `ى` vs `ي`.

2. `normalize_optional_external_item_id(raw: Optional[str]) -> Optional[str]`:
   - Used strictly for catalog mapping key configuration and catalog lookup eligibility — NEVER
     modifies or tightens the existing inbound ingestion contract.
   - Applies ONLY boundary `unicodedata.normalize("NFC", raw).strip()`.
   - Strictly forbids `casefold()`, removing leading zeros, altering punctuation, or collapsing/mutating
     internal characters or internal spaces.
   - Rejects non-strings, empty after strip, length > 128 (`VARCHAR(128)`), `NUL`, all `Cc`
     (including internal `\\n`/`\\r`/`\\t` and C0/C1 control characters), `Cs`, and ALL `Cf`
     characters (Bidi controls, ZWSP, BOM, Soft Hyphen, Word Joiner, AND conservatively `ZWNJ`/`ZWJ`).

Architectural Boundaries:
- Pure domain module: ZERO FastAPI, Starlette, SQLAlchemy, asyncpg, adapters, or workers imports.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional
import unicodedata

from backend.app.core.exceptions import OrduraDomainError

MAX_NORMALIZED_NAME_KEY_LENGTH: int = 255
MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH: int = 128

# Explicit Cf preservation set for Arabic/Persian catalog names (`OAD-01 §3.1.أ` Step 5)
ALLOWED_CATALOG_NAME_CF_CODEPOINTS: frozenset[str] = frozenset({"\u200c", "\u200d"})

# Explicitly permitted catalog whitespace characters (excludes non-whitespace C0 controls like \x1c..\x1f)
_EXPLICIT_PERMITTED_WHITESPACE: frozenset[str] = frozenset(
    {" ", "\t", "\n", "\r", "\v", "\f", "\u0085", "\u00a0"}
)
_WHITESPACE_UNICODE_CATEGORIES: frozenset[str] = frozenset({"Zs", "Zl", "Zp"})
_MULTI_SPACE_RE = re.compile(r" +")


class CatalogNormalizationError(ValueError, OrduraDomainError):
    """
    Domain validation error raised when a catalog name or external item identifier violates
    `OAD-01` deterministic normalization rules (subclasses both `ValueError` and `OrduraDomainError`).
    """

    default_reason_code: str = "CATALOG_NORMALIZATION_ERROR"

    def __init__(
        self,
        message: str,
        *,
        reason_code: Optional[str] = None,
        details: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.reason_code = (reason_code or self.default_reason_code).strip()
        self.message = message
        self.details = dict(details) if details is not None else {}
        ValueError.__init__(self, message)


def _is_permitted_catalog_whitespace(ch: str) -> bool:
    """Returns True strictly for explicitly permitted Unicode whitespace characters."""
    if ch in _EXPLICIT_PERMITTED_WHITESPACE:
        return True
    return unicodedata.category(ch) in _WHITESPACE_UNICODE_CATEGORIES


def _is_non_whitespace_c0_or_del_control(ch: str) -> bool:
    """Returns True for C0/DEL control characters that are NOT standard boundary whitespace."""
    code = ord(ch)
    if code == 0x7F:
        return True
    if 0x00 <= code <= 0x1F and ch not in {"\t", "\n", "\r", "\v", "\f"}:
        return True
    return False


def normalize_catalog_item_name(raw: str) -> str:
    """
    Normalizes a raw partner item name into a deterministic `normalized_name_key` per `OAD-01 §3.1.أ`.

    Raises `CatalogNormalizationError` (a `ValueError` & `OrduraDomainError` subclass) on
    non-string inputs, forbidden `Cc`/`Cs`/disallowed `Cf` characters, empty normalized keys,
    or normalized length > 255 characters.
    """
    if not isinstance(raw, str):
        raise CatalogNormalizationError(
            "Catalog item name must be a string.",
            reason_code="INVALID_TYPE",
        )

    # Step 1: Unicode NFC (strictly NO NFKC / NFKD)
    text = unicodedata.normalize("NFC", raw)

    # Step 2: Normalize all permitted Unicode whitespace into a single ASCII space
    text = "".join(" " if _is_permitted_catalog_whitespace(ch) else ch for ch in text)

    # Step 3: Collapse repeated ASCII spaces and trim boundaries
    text = _MULTI_SPACE_RE.sub(" ", text).strip(" ")

    # Steps 4 & 5: Reject remaining Cc / Cs, and enforce explicit Cf policy (preserve ZWNJ/ZWJ only)
    for ch in text:
        cat = unicodedata.category(ch)
        if ch == "\x00" or cat == "Cc":
            raise CatalogNormalizationError(
                f"Catalog item name contains prohibited control character U+{ord(ch):04X}.",
                reason_code="FORBIDDEN_CONTROL_CHAR",
                details={"codepoint": f"U+{ord(ch):04X}"},
            )
        if cat == "Cs":
            raise CatalogNormalizationError(
                f"Catalog item name contains prohibited surrogate codepoint U+{ord(ch):04X}.",
                reason_code="FORBIDDEN_SURROGATE_CHAR",
                details={"codepoint": f"U+{ord(ch):04X}"},
            )
        if cat == "Cf" and ch not in ALLOWED_CATALOG_NAME_CF_CODEPOINTS:
            raise CatalogNormalizationError(
                f"Catalog item name contains prohibited format character U+{ord(ch):04X}.",
                reason_code="FORBIDDEN_FORMAT_CHAR",
                details={"codepoint": f"U+{ord(ch):04X}"},
            )

    # Step 6: Deterministic Unicode casefold (preserves all Arabic distinctions verbatim)
    text = text.casefold()

    # Step 7: Reject empty normalized key
    if not text:
        raise CatalogNormalizationError(
            "Normalized catalog item name cannot be empty.",
            reason_code="EMPTY_NORMALIZED_NAME",
        )

    # Step 8: Enforce max length after full normalization (`VARCHAR(255)`)
    if len(text) > MAX_NORMALIZED_NAME_KEY_LENGTH:
        raise CatalogNormalizationError(
            f"Normalized catalog item name exceeds maximum length of "
            f"{MAX_NORMALIZED_NAME_KEY_LENGTH} characters (got {len(text)}).",
            reason_code="NORMALIZED_NAME_TOO_LONG",
            details={"length": len(text), "max_length": MAX_NORMALIZED_NAME_KEY_LENGTH},
        )

    return text


def normalize_optional_external_item_id(raw: Optional[str]) -> Optional[str]:
    """
    Validates and boundary-normalizes an opaque partner `external_item_id` for catalog mapping
    configuration and catalog resolution eligibility (`OAD-01 §3.1.ب`).

    Guarantees:
    - `None` returns `None`.
    - Applies ONLY `unicodedata.normalize("NFC", raw).strip()`.
    - NEVER applies `casefold()`, NEVER strips leading zeros, NEVER alters punctuation, and
      NEVER collapses or mutates internal whitespace or characters.
    - Rejects non-strings, empty strings, length > 128 (`VARCHAR(128)`), `NUL`, all `Cc`
      (including internal `\\n`/`\\r`/`\\t` and non-whitespace C0/C1 controls), `Cs`, and ALL
      `Cf` characters (including Bidi controls, ZWSP, BOM, Soft Hyphen, Word Joiner, and
      conservatively `ZWNJ`/`ZWJ`).
    """
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise CatalogNormalizationError(
            "External item ID must be a string or null.",
            reason_code="INVALID_TYPE",
        )

    # Step 1: Unicode NFC
    nfc_raw = unicodedata.normalize("NFC", raw)

    # Prevent Python's str.strip() from silently removing non-standard C0 controls (\x1c..\x1f)
    for ch in nfc_raw:
        if _is_non_whitespace_c0_or_del_control(ch):
            raise CatalogNormalizationError(
                f"External item ID contains prohibited control character U+{ord(ch):04X}.",
                reason_code="FORBIDDEN_CONTROL_CHAR",
                details={"codepoint": f"U+{ord(ch):04X}"},
            )

    # Step 2: Boundary whitespace strip ONLY (preserves all internal characters verbatim)
    cleaned = nfc_raw.strip()

    if not cleaned:
        raise CatalogNormalizationError(
            "External item ID cannot be empty after trimming.",
            reason_code="EMPTY_EXTERNAL_ITEM_ID",
        )

    # Step 3: Validate every remaining character strictly (Cc, Cs, and ALL Cf rejected)
    for ch in cleaned:
        cat = unicodedata.category(ch)
        if ch == "\x00" or cat == "Cc":
            raise CatalogNormalizationError(
                f"External item ID contains prohibited control character U+{ord(ch):04X}.",
                reason_code="FORBIDDEN_CONTROL_CHAR",
                details={"codepoint": f"U+{ord(ch):04X}"},
            )
        if cat == "Cs":
            raise CatalogNormalizationError(
                f"External item ID contains prohibited surrogate codepoint U+{ord(ch):04X}.",
                reason_code="FORBIDDEN_SURROGATE_CHAR",
                details={"codepoint": f"U+{ord(ch):04X}"},
            )
        if cat == "Cf":
            raise CatalogNormalizationError(
                f"External item ID contains prohibited format character U+{ord(ch):04X}.",
                reason_code="FORBIDDEN_FORMAT_CHAR",
                details={"codepoint": f"U+{ord(ch):04X}"},
            )

    # Step 4: Enforce max length (`VARCHAR(128)`)
    if len(cleaned) > MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH:
        raise CatalogNormalizationError(
            f"External item ID exceeds maximum length of "
            f"{MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH} characters (got {len(cleaned)}).",
            reason_code="EXTERNAL_ITEM_ID_TOO_LONG",
            details={"length": len(cleaned), "max_length": MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH},
        )

    return cleaned


__all__ = [
    "MAX_NORMALIZED_NAME_KEY_LENGTH",
    "MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH",
    "ALLOWED_CATALOG_NAME_CF_CODEPOINTS",
    "CatalogNormalizationError",
    "normalize_catalog_item_name",
    "normalize_optional_external_item_id",
]
