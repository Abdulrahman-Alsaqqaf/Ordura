import { describe, expect, it } from "vitest";
import { compare_money_strings, format_money, sum_money_strings } from "@/lib/format_money";

describe("format_money", () => {
  it("formats Yemeni Rial (YER) cleanly without losing non-zero decimals", () => {
    expect(format_money("6500.000", { currency: "YER" })).toBe("6,500 ر.ي");
    expect(format_money("6500.000", { currency: "YER", fractionDigits: 3 })).toBe("6,500.000 ر.ي");
    expect(format_money("6500.250", { currency: "YER" })).toBe("6,500.250 ر.ي");
    expect(format_money("12300.000", { currency: "YER", useArabicCurrencySymbol: false })).toBe(
      "12,300 YER",
    );
  });

  it("sums NUMERIC(14, 3) strings accurately with BigInt scaled precision", () => {
    expect(sum_money_strings(["6500.000", "4200.500", "800.500"])).toBe("11501.000");
    expect(sum_money_strings([])).toBe("0.000");
  });

  it("formats NUMERIC(14, 3) strings accurately without floating-point drift", () => {
    expect(format_money("95.500", { currency: "SAR" })).toBe("95.500 ر.س");
    expect(format_money("12500.005", { currency: "SAR" })).toBe("12,500.005 ر.س");
    expect(format_money("99999999999.999")).toBe("99,999,999,999.999");
    expect(format_money("95.500", { currency: "SAR", fractionDigits: 2 })).toBe("95.50 ر.س");
  });

  it("returns placeholder for null, undefined, or non-conforming strings", () => {
    expect(format_money(null)).toBe("—");
    expect(format_money(undefined)).toBe("—");
    expect(format_money("95.5")).toBe("—");
    expect(format_money("invalid")).toBe("—");
  });

  it("compares NUMERIC(14, 3) strings deterministically using exact scaled BigInt", () => {
    expect(compare_money_strings("95.500", "95.501")).toBe(-1);
    expect(compare_money_strings("100.000", "99.999")).toBe(1);
    expect(compare_money_strings("99999999999.999", "99999999999.998")).toBe(1);
    expect(compare_money_strings("48.000", "48.000")).toBe(0);
  });
});
