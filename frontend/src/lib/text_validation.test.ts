import { describe, expect, it } from "vitest";
import {
  bool_filter_to_select_value,
  parse_optional_boolean,
  parse_positive_int,
  select_value_to_bool_filter,
} from "@/lib/filter_utils";
import {
  count_unicode_code_points,
  find_prohibited_char_kind,
  has_non_whitespace_c0_or_del,
  is_permitted_catalog_whitespace,
  is_strict_uuid,
  is_valid_uuid,
  normalize_uuid,
  slice_unicode_code_points,
  trim_python_whitespace,
} from "@/lib/text_validation";

describe("F4.6 / R2 — Shared Unicode Text Validation & Filter Utilities", () => {
  it("counts and slices Unicode code points accurately for BMP, NFD/NFC, and surrogate pairs", () => {
    // Non-BMP astral characters (2 UTF-16 code units = 1 Unicode code point)
    expect(count_unicode_code_points("🍔🍕🌮")).toBe(3);
    expect("🍔🍕🌮".length).toBe(6);
    expect(slice_unicode_code_points("🍔🍕🌮", 2)).toBe("🍔🍕");
    expect(slice_unicode_code_points("🍔🍕🌮", 0)).toBe("");
    expect(slice_unicode_code_points("🍔🍕🌮", 10)).toBe("🍔🍕🌮");

    // Multi-codepoint ZWJ emoji sequence: each scalar counts as 1 code point (matches Python len())
    const zwjEmoji = "👨\u200d👩\u200d👧";
    expect(count_unicode_code_points(zwjEmoji)).toBe(5);
    expect(slice_unicode_code_points(zwjEmoji, 3)).toBe("👨\u200d👩");

    // NFD vs NFC code-point difference (ا + U+0654 = 2 code points; أ = 1 code point)
    const nfd = "ا\u0654رز";
    const nfc = nfd.normalize("NFC");
    expect(count_unicode_code_points(nfd)).toBe(4);
    expect(count_unicode_code_points(nfc)).toBe(3);
    expect(nfc).toBe("أرز");
  });

  it("trims Python-compatible Unicode whitespace WITHOUT removing U+FEFF BOM", () => {
    expect(trim_python_whitespace(" \t\n\r\v\f\u0085\u00a0\u2000ORD-1\u3000\u2028\u2029 ")).toBe(
      "ORD-1",
    );

    // U+FEFF (BOM) is Unicode category Cf, NOT stripped by Python str.strip()
    expect(trim_python_whitespace("\ufeffSKU-1")).toBe("\ufeffSKU-1");
    expect(trim_python_whitespace("SKU-1\ufeff")).toBe("SKU-1\ufeff");
    expect(trim_python_whitespace("  \ufeff  ")).toBe("\ufeff");

    // Internal spaces, leading zeros, and case are preserved verbatim
    expect(trim_python_whitespace("  0042-AbC  Def  ")).toBe("0042-AbC  Def");

    expect(is_permitted_catalog_whitespace(" ")).toBe(true);
    expect(is_permitted_catalog_whitespace("\u00a0")).toBe(true);
    expect(is_permitted_catalog_whitespace("\u3000")).toBe(true);
    expect(is_permitted_catalog_whitespace("\ufeff")).toBe(false);
    expect(is_permitted_catalog_whitespace("a")).toBe(false);
  });

  it("detects non-whitespace C0/DEL controls, lone surrogates, BOM/format chars, and enforces ZWNJ/ZWJ policy", () => {
    // Allowed boundary whitespace C0 chars do not trigger C0/DEL failure
    expect(has_non_whitespace_c0_or_del(" \t\n\r\v\fhello")).toBe(false);
    // NUL, non-whitespace C0 (\x1c..\x1f), and DEL (\x7f) trigger failure
    for (const bad of ["\x00", "\x07", "\x1c", "\x1d", "\x1e", "\x1f", "\x7f"]) {
      expect(has_non_whitespace_c0_or_del(`a${bad}b`)).toBe(true);
    }

    // Lone high & low UTF-16 surrogates -> "surrogate"
    expect(find_prohibited_char_kind("ab\uD800cd", true)).toBe("surrogate");
    expect(find_prohibited_char_kind("ab\uDFFFcd", false)).toBe("surrogate");
    // Valid surrogate pair (🍔) -> null
    expect(find_prohibited_char_kind("برجر 🍔", false)).toBeNull();

    // Control characters -> "control"
    expect(find_prohibited_char_kind("a\x00b", true)).toBe("control");
    expect(find_prohibited_char_kind("a\nb", true)).toBe("control");
    expect(find_prohibited_char_kind("a\x7fb", true)).toBe("control");

    // BOM (\uFEFF), ZWSP (\u200B), Bidi (\u202E), Soft Hyphen (\u00AD) -> ALWAYS "format"
    for (const formatCh of ["\ufeff", "\u200b", "\u202e", "\u00ad"]) {
      expect(find_prohibited_char_kind(`x${formatCh}y`, true)).toBe("format");
      expect(find_prohibited_char_kind(`x${formatCh}y`, false)).toBe("format");
    }

    // ZWNJ (\u200C) and ZWJ (\u200D): allowed ONLY when allowZwnjZwj is true
    expect(find_prohibited_char_kind("مي\u200cخواهم\u200d", true)).toBeNull();
    expect(find_prohibited_char_kind("SKU\u200c01", false)).toBe("format");
    expect(find_prohibited_char_kind("SKU\u200d01", false)).toBe("format");
  });

  it("validates strict vs trimmed UUIDs and normalizes to lowercase", () => {
    const upper = "AAAAAAAA-AAAA-4AAA-8AAA-000000000001";
    expect(is_strict_uuid(upper)).toBe(true);
    expect(is_strict_uuid(` ${upper} `)).toBe(false);

    expect(is_valid_uuid(`  ${upper}  `)).toBe(true);
    expect(is_valid_uuid(`\ufeff${upper}`)).toBe(false);
    expect(normalize_uuid(`  ${upper}  `)).toBe(upper.toLowerCase());
    expect(normalize_uuid("  invalid-id  ")).toBe("invalid-id");
  });

  it("parses and converts optional boolean and positive integer filter values safely", () => {
    expect(parse_optional_boolean("true")).toBe(true);
    expect(parse_optional_boolean("false")).toBe(false);
    expect(parse_optional_boolean("TRUE")).toBeNull();
    expect(parse_optional_boolean(null)).toBeNull();

    expect(parse_positive_int("15", 20, 100)).toBe(15);
    expect(parse_positive_int("250", 20, 100)).toBe(100);
    expect(parse_positive_int("0", 1)).toBe(1);
    expect(parse_positive_int("-3", 1)).toBe(1);
    expect(parse_positive_int("999999999999999999999", 1)).toBe(1);
    expect(parse_positive_int("abc", 20)).toBe(20);
    expect(parse_positive_int(null, 20)).toBe(20);

    expect(bool_filter_to_select_value(true)).toBe("true");
    expect(bool_filter_to_select_value(false)).toBe("false");
    expect(bool_filter_to_select_value(null)).toBe("");

    expect(select_value_to_bool_filter("true")).toBe(true);
    expect(select_value_to_bool_filter("false")).toBe(false);
    expect(select_value_to_bool_filter("")).toBeNull();
    expect(select_value_to_bool_filter("other")).toBeNull();
  });
});
