import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OrderTrendChart } from "./order_trend_chart";

const point = (bucket_label: string, orders_count: number) => ({
  bucket_label,
  orders_count,
  revenue_yer: "0.000",
});

const hours = (counts: Record<number, number>) =>
  Array.from({ length: 24 }, (_, h) => point(`${String(h).padStart(2, "0")}:00`, counts[h] ?? 0));

describe("OrderTrendChart", () => {
  afterEach(() => vi.useRealTimers());

  it("keeps today's unfinished day out of the daily curve and reports it separately", () => {
    render(
      <OrderTrendChart
        days={7}
        data={[point("2026-12-28", 18), point("2026-12-29", 20), point("2026-12-30", 3)]}
      />,
    );
    expect(screen.getByLabelText("29/12: 20 طلب")).toBeInTheDocument();
    expect(screen.queryByLabelText("30/12: 3 طلبات")).toBeNull();
    expect(screen.getByText("اليوم حتى الآن: 3 (لم يكتمل بعد)")).toBeVisible();
    expect(screen.getByRole("img")).toHaveAccessibleName(/بإجمالي 41 طلبًا/);
  });

  it("does not draw hours that have not happened yet in Yemen time", () => {
    vi.useFakeTimers({ now: new Date("2026-12-30T10:30:00Z") });
    render(<OrderTrendChart days={1} data={hours({ 12: 4 })} />);
    expect(screen.getByLabelText("13:00: 0 طلب")).toBeInTheDocument();
    expect(screen.queryByLabelText("14:00: 0 طلب")).toBeNull();
  });

  it("never hides an hour that already has orders", () => {
    vi.useFakeTimers({ now: new Date("2026-12-30T01:00:00Z") });
    render(<OrderTrendChart days={1} data={hours({ 20: 2 })} />);
    expect(screen.getByLabelText("20:00: 2 طلب")).toBeInTheDocument();
  });

  it("sets today against what the forecast expects", () => {
    render(
      <OrderTrendChart days={7} expectedToday={26} data={[point("2026-12-29", 20), point("2026-12-30", 3)]} />,
    );
    expect(screen.getByText("اليوم حتى الآن: 3 من نحو 26 طلبًا نتوقعها")).toBeVisible();
    expect(screen.getByTestId("today-bar").querySelectorAll("rect")).toHaveLength(2);
  });

  it("explains an empty day instead of showing a bare grid", () => {
    render(<OrderTrendChart days={1} expectedToday={26} data={hours({})} />);
    expect(screen.getByText("لم يصل طلب اليوم بعد، ونتوقع نحو 26 طلبًا.")).toBeVisible();
  });
});
