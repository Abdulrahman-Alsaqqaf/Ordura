import { describe, expect, it } from "vitest";
import { is_today_in_sanaa, reminder_choices, sanaa_hour } from "./decision_text";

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
