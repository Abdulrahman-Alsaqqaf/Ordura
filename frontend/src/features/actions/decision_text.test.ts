import { describe, expect, it } from "vitest";
import type { ActionFeedItemDTO } from "@/api/api_types";
import { decision_sentences, decision_time_ar, decision_wording, is_today_in_sanaa, reminder_choices, sanaa_hour } from "./decision_text";

const at = (iso: string) => Date.parse(iso);

describe("reminder_choices", () => {
  it("offers this evening only while it is still well ahead", () => {
    const morning = reminder_choices(at("2026-12-31T10:00:00+03:00"));
    expect(morning.map((choice) => choice.until)).toEqual([
      "2026-12-31T12:00:00+03:00",
      "2026-12-31T18:00:00+03:00",
      "2027-01-01T09:00:00+03:00",
      "2027-01-07T09:00:00+03:00",
    ]);
    const evening = reminder_choices(at("2026-12-31T17:00:00+03:00"));
    expect(evening.map((choice) => choice.label)).toEqual(["بعد ساعتين", "غدًا 9 صباحًا", "بعد أسبوع"]);
  });

  it("counts days by the Sanaa date after midnight there", () => {
    const night = at("2026-12-31T01:00:00+03:00");
    expect(reminder_choices(night)[2]!.until).toBe("2027-01-01T09:00:00+03:00");
    expect(is_today_in_sanaa("2026-12-30T22:30:00Z", night)).toBe(true);
    expect(is_today_in_sanaa("2026-12-30T20:30:00Z", night)).toBe(false);
    expect(sanaa_hour(night)).toBeCloseTo(1);
  });
});

describe("decision_time_ar", () => {
  const peak = (start_hour: number, end_hour: number) =>
    ({ created_at: "2026-12-30T17:00:00Z", evidence: { kind: "PEAK", start_hour, end_hour } }) as ActionFeedItemDTO;
  const night = at("2026-12-31T02:23:00+03:00");

  it("counts down to a rush instead of telling the age of the alert", () => {
    expect(decision_time_ar(peak(12, 16), night)).toBe("تبدأ بعد نحو 10 ساعات");
    expect(decision_time_ar(peak(12, 16), at("2026-12-31T11:40:00+03:00"))).toBe("تبدأ بعد 20 دقيقة");
    expect(decision_time_ar(peak(12, 16), at("2026-12-31T12:00:00+03:00"))).toBe("الزحمة الآن");
    // The late shift crosses midnight.
    expect(decision_time_ar(peak(23, 6), night)).toBe("الزحمة الآن");
  });

  it("says when any other alert appeared", () => {
    expect(decision_time_ar({ ...peak(0, 0), evidence: null }, night)).toBe("ظهر قبل 6 ساعات");
  });
});

describe("promotion advice", () => {
  const promo = (extra: Partial<ActionFeedItemDTO>) =>
    ({ decision_type: "PROMO_RECOMMENDATION", rule_code: "R1_DECLINING_RECOVERY_PROMO", suggested_discount_pct: "10.000", ...extra }) as ActionFeedItemDTO;

  it("says when the profit of an offer could not be checked", () => {
    const missing = decision_sentences(promo({ guardrail_status: "REVIEW_REQUIRED_MISSING_DATA" }));
    expect(`${missing.what} ${missing.next}`).not.toContain("الربح محسوب");
    expect(missing.next).toContain("لم نحسب الربح");
    expect(decision_sentences(promo({ guardrail_status: "MARGIN_SAFE" })).next).toBeNull();
  });

  it("does not send the owner to offers when no discount is advised", () => {
    const show = promo({ rule_code: "R4_WEEKEND_PERIODIC_FEATURE", suggested_discount_pct: null });
    expect(decision_wording(show).go).toBe("افتح الأصناف");
    expect(decision_sentences(show).what).not.toContain("عرض");
    expect(decision_wording(promo({})).go).toBe("جهّز العرض");
  });
});
