import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { OwnerDailyBriefDTO } from "@/api/api_types";
import { TodayBrief } from "./today_brief";

const brief = (facts: Partial<OwnerDailyBriefDTO>) =>
  ({
    lines: [{ key: "TODAY_PEAK", label_ar: "أكثر وقت زحمة", text_ar: "لا توجد بيانات كافية.", is_insufficient_data: true }],
    ...facts,
  }) as OwnerDailyBriefDTO;

describe("TodayBrief", () => {
  it("says when it gets busy, what to prepare and how yesterday went", () => {
    render(
      <TodayBrief
        brief={brief({
          peak: { label_ar: "الغداء", start_hour: 12, end_hour: 16, expected_orders: 14, dishes: ["فتة بر"] },
          yesterday: { orders: 20, usual_orders: 29 },
        })}
      />,
    );
    expect(screen.getByText("الغداء")).toBeVisible();
    expect(screen.getByText("من 12 ظهرًا إلى 4 عصرًا، نحو 14 طلبًا")).toBeVisible();
    expect(screen.getByRole("listitem")).toHaveTextContent("فتة بر");
    expect(screen.getByText("أمس: 20 طلبًا، أقل من المعتاد")).toBeVisible();
  });

  it("calls a small difference an ordinary day", () => {
    render(<TodayBrief brief={brief({ yesterday: { orders: 31, usual_orders: 30 } })} />);
    expect(screen.getByText("أمس: 31 طلبًا، كالمعتاد")).toBeVisible();
  });

  it("keeps the written lines when there is not enough data", () => {
    render(<TodayBrief brief={brief({})} />);
    expect(screen.getByText("لا توجد بيانات كافية.")).toBeVisible();
  });
});
