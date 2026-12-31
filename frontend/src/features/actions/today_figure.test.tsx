import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ActionFeedItemDTO } from "@/api/api_types";
import { decision_wording, decline_choices, reminder_choices } from "./decision_text";
import { TodayFigure } from "./today_figure";

const evidence = {
  kind: "TODAY",
  current: 3,
  usual: 12.4,
  total: 18,
  projected: 9,
  at_hour: 16,
  apps: [{ name: "وصّلي", code: "mock_partner_a", orders: 1, expected: 6.1 }],
  hours: [
    { hour: 6, expected: 0, orders: 0 },
    { hour: 15, expected: 11.3, orders: 3 },
    { hour: 24, expected: 18, orders: null },
  ],
  dishes: [{ name: "فتة بر", quantity: 4 }],
} as NonNullable<ActionFeedItemDTO["evidence"]>;
const item = { evidence, target_route: "/integrations", allowed_actions: ["FALSE_ALARM"] } as unknown as ActionFeedItemDTO;

describe("today against the forecast", () => {
  it("draws the day and says which app the gap came from", () => {
    render(<TodayFigure evidence={evidence} />);
    expect(screen.getByRole("img", { name: "وصل 3 طلبات حتى الآن، والمتوقع نحو 12" })).toBeVisible();
    expect(screen.getByText("وصّلي: 1")).toBeVisible();
    expect(screen.getByText("المتوقع 6")).toBeVisible();
    expect(screen.getByText("فتة بر (4)")).toBeVisible();
  });

  it("offers only answers that make sense for one day", () => {
    const morning = Date.parse("2027-01-27T09:00:00+03:00");
    expect(reminder_choices(morning, true).map((choice) => choice.label)).toEqual(["بعد ساعتين", "الساعة 6 مساءً"]);
    expect(decline_choices(item).map((choice) => choice.label)).toEqual(["أعرف السبب", "التنبيه غير صحيح"]);
    expect(decision_wording(item).go).toBe("افتح إعدادات التطبيقات");
  });
});
