import { describe, expect, it, vi } from "vitest";
import {
  DEFAULT_ORDERS_FILTER_STATE,
  get_date_range_error_ar,
  is_valid_uuid,
  iso_offset_to_local_datetime_input,
  local_datetime_input_to_iso_offset,
  parse_orders_search_params,
  serialize_orders_filter_state,
  to_orders_api_query,
} from "@/features/orders/order_filters";
import { format_order_item_option_safe } from "@/features/orders/order_items_table";
import { format_clock_skew_ar } from "@/features/orders/order_labels";
import { has_explicit_timezone_offset } from "@/lib/format_datetime";

describe("order_filters & defensive option formatter (F2)", () => {
  it("parses and serializes repeated status params (never CSV) and enforces source_code/source_id mutual exclusion", () => {
    const params = new URLSearchParams(
      "page=2&page_size=10&status=PREPARING&status=READY&status=INVALID&status=PREPARING,READY&source_code=mock_partner_a&source_id=44444444-4444-4444-8444-444444444401&has_quality_warning=true&status_conflict=false&sort_by=total_amount&sort_order=asc&search=MPA-2026",
    );

    const state = parse_orders_search_params(params);
    expect(state.page).toBe(2);
    expect(state.page_size).toBe(10);
    expect(state.status).toEqual(["PREPARING", "READY"]);
    expect(state.source_code).toBe("mock_partner_a");
    expect(state.source_id).toBeNull();
    expect(state.has_quality_warning).toBe(true);
    expect(state.status_conflict).toBe(false);
    expect(state.sort_by).toBe("total_amount");
    expect(state.sort_order).toBe("asc");
    expect(state.search).toBe("MPA-2026");

    const serialized = serialize_orders_filter_state(state);
    expect(serialized.getAll("status")).toEqual(["PREPARING", "READY"]);
    expect(serialized.get("source_code")).toBe("mock_partner_a");
    expect(serialized.get("source_id")).toBeNull();

    const apiQuery = to_orders_api_query(state);
    expect(apiQuery.status).toEqual(["PREPARING", "READY"]);
    expect(apiQuery.source_code).toBe("mock_partner_a");
    expect("source_id" in apiQuery).toBe(false);
  });

  it("ignores naive datetimes in URL and detects reversed timezone-aware ranges", () => {
    const naiveParams = new URLSearchParams(
      "placed_from=2026-12-19T10:00:00&placed_to=2026-12-19T12:00:00Z",
    );
    const parsedNaive = parse_orders_search_params(naiveParams);
    expect(parsedNaive.placed_from).toBeNull();
    expect(parsedNaive.placed_to).toBe("2026-12-19T12:00:00Z");

    const reversedError = get_date_range_error_ar(
      "2026-12-19T15:00:00Z",
      "2026-12-19T10:00:00Z",
    );
    expect(reversedError).toContain("تاريخ البداية");
    expect(
      get_date_range_error_ar("2026-12-19T10:00:00Z", "2026-12-19T15:00:00Z"),
    ).toBeNull();
  });

  it("converts datetime-local values to strict TIMESTAMPTZ offsets and round-trips cleanly", () => {
    const iso = local_datetime_input_to_iso_offset("2026-12-19T14:30");
    expect(iso).not.toBeNull();
    expect(has_explicit_timezone_offset(iso!)).toBe(true);
    expect(iso_offset_to_local_datetime_input(iso)).toBe("2026-12-19T14:30");

    expect(local_datetime_input_to_iso_offset("")).toBeNull();
    expect(local_datetime_input_to_iso_offset("invalid-date")).toBeNull();
    expect(iso_offset_to_local_datetime_input(null)).toBe("");
    expect(serialize_orders_filter_state(DEFAULT_ORDERS_FILTER_STATE).toString()).toBe("");
  });

  it("rejects out-of-range clock/calendar values and handles DST spring-forward without offset drift (F2-MIN-1)", () => {
    // Out-of-range hours, minutes, seconds
    expect(local_datetime_input_to_iso_offset("2026-12-19T00:99")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-12-19T00:00:99")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-12-19T24:00")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-12-19T25:30")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-12-19T12:60")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-12-19T12:00:60")).toBeNull();

    // Invalid calendar dates vs valid leap day
    expect(local_datetime_input_to_iso_offset("2026-00-10T10:00")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-13-10T10:00")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-02-29T10:00")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-02-30T10:00")).toBeNull();
    expect(local_datetime_input_to_iso_offset("2026-04-31T10:00")).toBeNull();

    const leapIso = local_datetime_input_to_iso_offset("2024-02-29T23:59:59");
    expect(leapIso).not.toBeNull();
    expect(has_explicit_timezone_offset(leapIso!)).toBe(true);
    expect(Date.parse(leapIso!)).toBe(new Date(2024, 1, 29, 23, 59, 59).getTime());

    // Simulate DST spring-forward gap (e.g. America/New_York 2026-03-08 02:30 -> 03:30 EDT -04:00)
    const RealDate = Date;
    const resolvedInstantMs = RealDate.UTC(2026, 2, 8, 7, 30, 0); // 03:30-04:00

    class DstSpringForwardDate extends RealDate {
      constructor(...args: unknown[]) {
        if (
          args.length >= 6 &&
          args[0] === 2026 &&
          args[1] === 2 &&
          args[2] === 8 &&
          args[3] === 2 &&
          args[4] === 30
        ) {
          super(resolvedInstantMs);
        } else {
          // @ts-expect-error Forwarding variadic Date constructor args in test double
          super(...args);
        }
      }

      override getFullYear(): number {
        return this.getTime() === resolvedInstantMs ? 2026 : super.getFullYear();
      }
      override getMonth(): number {
        return this.getTime() === resolvedInstantMs ? 2 : super.getMonth();
      }
      override getDate(): number {
        return this.getTime() === resolvedInstantMs ? 8 : super.getDate();
      }
      override getHours(): number {
        return this.getTime() === resolvedInstantMs ? 3 : super.getHours();
      }
      override getMinutes(): number {
        return this.getTime() === resolvedInstantMs ? 30 : super.getMinutes();
      }
      override getSeconds(): number {
        return this.getTime() === resolvedInstantMs ? 0 : super.getSeconds();
      }
      override getTimezoneOffset(): number {
        return this.getTime() === resolvedInstantMs ? 240 : super.getTimezoneOffset();
      }
    }

    vi.stubGlobal("Date", DstSpringForwardDate);
    try {
      const dstIso = local_datetime_input_to_iso_offset("2026-03-08T02:30");
      expect(dstIso).toBe("2026-03-08T03:30:00-04:00");
      expect(RealDate.parse(dstIso!)).toBe(resolvedInstantMs);
    } finally {
      vi.unstubAllGlobals();
    }

    // UUID helper sanity check (F2-MIN-4 / F2-OBS-3)
    expect(is_valid_uuid("11111111-1111-4111-8111-111111111101")).toBe(true);
    expect(is_valid_uuid("not-a-valid-uuid")).toBe(false);
    expect(is_valid_uuid("")).toBe(false);
  });

  it("defensively formats arbitrary OrderItemDTO.options entries without throwing", () => {
    expect(
      format_order_item_option_safe(
        { name: "جبن إضافي", price_delta: "4.000", quantity: 2 },
        "SAR",
      ),
    ).toBe("جبن إضافي ×2 (+4.000 ر.س)");

    expect(format_order_item_option_safe("بدون بصل", "SAR")).toBe("بدون بصل");
    expect(format_order_item_option_safe(42, "SAR")).toBe("42");
    expect(format_order_item_option_safe(true, "SAR")).toBe("true");
    expect(format_order_item_option_safe(null, "SAR")).toBeNull();
    expect(format_order_item_option_safe(undefined, "SAR")).toBeNull();
    expect(format_order_item_option_safe("   ", "SAR")).toBeNull();
    expect(format_order_item_option_safe({ label: "حار", price_delta: "2.500" }, "SAR")).toBe(
      "حار (+2.500 ر.س)",
    );
    expect(format_order_item_option_safe({ unknown_key: "val" }, "SAR")).toBe(
      '{"unknown_key":"val"}',
    );
    expect(format_order_item_option_safe(["nested", 1], "SAR")).toBe('["nested",1]');

    // Circular object MUST never throw
    const circular: Record<string, unknown> = {};
    circular.self = circular;
    expect(format_order_item_option_safe(circular, "SAR")).toBe("خيار مخصّص");
  });

  it("formats positive, negative, and zero clock skew clearly", () => {
    expect(format_clock_skew_ar(0)).toBe("0 مللي ثانية");
    expect(format_clock_skew_ar(250)).toBe("+250 مللي ثانية");
    expect(format_clock_skew_ar(-1200)).toBe("-1.2 ثانية (-1200 ms)");
    expect(format_clock_skew_ar(2000)).toBe("+2 ثانية (+2000 ms)");
  });

  it("caps Orders search by Unicode code points without splitting surrogate pairs and preserves U+FEFF BOM (F4.5-B4-MIN-2)", () => {
    // 128 non-BMP astral code points (256 UTF-16 code units) must stay intact (Python len() === 128)
    const astral128 = "🍔".repeat(128);
    expect(astral128.length).toBe(256);

    const parsedExact = parse_orders_search_params(
      new URLSearchParams({ search: `  ${astral128}  ` }),
    );
    expect(parsedExact.search).toBe(astral128);

    // 135 astral code points cap cleanly to 128 without leaving a lone surrogate
    const parsedOver = parse_orders_search_params(
      new URLSearchParams({ search: "🍔".repeat(135) }),
    );
    expect(parsedOver.search).toBe(astral128);

    const serialized = serialize_orders_filter_state({
      ...DEFAULT_ORDERS_FILTER_STATE,
      search: `  ${"🍔".repeat(130)}  `,
    });
    expect(serialized.get("search")).toBe(astral128);

    // Leading/trailing U+FEFF BOM is NOT silently stripped by Python-compatible whitespace trim
    const parsedBom = parse_orders_search_params(
      new URLSearchParams({ search: "\ufeffORD-42\ufeff" }),
    );
    expect(parsedBom.search).toBe("\ufeffORD-42\ufeff");
    expect(to_orders_api_query(parsedBom).search).toBe("\ufeffORD-42\ufeff");

    // Orders search does NOT apply NFC mutation (matches Backend OrderListFilterParams._val_search)
    const nfdOrderId = "ORD-ا\u0654-01";
    const parsedNfd = parse_orders_search_params(new URLSearchParams({ search: nfdOrderId }));
    expect(parsedNfd.search).toBe(nfdOrderId);
  });
});
