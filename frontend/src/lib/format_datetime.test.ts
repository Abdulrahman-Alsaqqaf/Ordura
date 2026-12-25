import { describe, expect, it } from "vitest";
import {
  format_datetime_ar,
  has_explicit_timezone_offset,
  validate_timezone_date_range,
} from "@/lib/format_datetime";
import { sanitize_redirect_path } from "@/lib/rtl_utils";

describe("format_datetime & rtl_utils", () => {
  it("validates explicit timezone offsets required by Backend TIMESTAMPTZ filters", () => {
    expect(has_explicit_timezone_offset("2026-12-19T12:00:00Z")).toBe(true);
    expect(has_explicit_timezone_offset("2026-12-19T15:00:00+03:00")).toBe(true);
    expect(has_explicit_timezone_offset("2026-12-19T12:00:00")).toBe(false);
    expect(has_explicit_timezone_offset("not-a-date")).toBe(false);
  });

  it("detects naive and reversed date ranges", () => {
    expect(
      validate_timezone_date_range("2026-12-19T10:00:00Z", "2026-12-19T12:00:00Z"),
    ).toEqual({ valid: true });

    expect(validate_timezone_date_range("2026-12-19T10:00:00", null)).toEqual({
      valid: false,
      errorCode: "NAIVE_DATETIME",
    });

    expect(
      validate_timezone_date_range("2026-12-19T14:00:00Z", "2026-12-19T12:00:00Z"),
    ).toEqual({
      valid: false,
      errorCode: "REVERSED_RANGE",
    });
  });

  it("formats valid timestamps in Arabic Yemen locale (Asia/Aden default, Latin digits) and falls back on invalid inputs", () => {
    const formattedUtc = format_datetime_ar("2026-12-19T12:30:00Z", { timeZone: "UTC" });
    expect(formattedUtc).toContain("2026");
    expect(formattedUtc).toContain("12:30");

    const formattedAden = format_datetime_ar("2026-12-19T12:30:00Z");
    expect(formattedAden).toContain("15:30");

    expect(format_datetime_ar(null)).toBe("—");
    expect(format_datetime_ar("invalid")).toBe("—");
  });

  it("blocks open-redirect candidates including post-normalization dot-segments and allows safe internal paths (MAJ-1)", () => {
    expect(sanitize_redirect_path("/orders?page=2")).toBe("/orders?page=2");
    expect(sanitize_redirect_path("/catalog/items/123?tab=info#top")).toBe(
      "/catalog/items/123?tab=info#top",
    );
    expect(sanitize_redirect_path("//evil.example/phish", "/orders")).toBe("/orders");
    expect(sanitize_redirect_path("https://evil.example", "/orders")).toBe("/orders");
    expect(sanitize_redirect_path("/\\evil.example", "/orders")).toBe("/orders");
    expect(sanitize_redirect_path("javascript:alert(1)", "/orders")).toBe("/orders");
    // Post-URL-normalization bypass attempts (MAJ-1)
    expect(sanitize_redirect_path("/..//evil.example", "/orders")).toBe("/orders");
    expect(sanitize_redirect_path("/.//evil.example", "/orders")).toBe("/orders");
    expect(sanitize_redirect_path("/a/..//evil.example", "/orders")).toBe("/orders");
    expect(sanitize_redirect_path("/orders\\..\\evil", "/orders")).toBe("/orders");
    expect(sanitize_redirect_path("/orders\x00evil", "/orders")).toBe("/orders");
  });
});
