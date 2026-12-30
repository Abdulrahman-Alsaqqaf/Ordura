import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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

  const week = [point("2026-12-28", 18), point("2026-12-29", 20), point("2026-12-30", 3)];

  const chart = () => screen.getByRole("img");
  const labels = () => [...chart().querySelectorAll("text")].map((text) => text.textContent);

  it("draws finished days as the line and leaves unfinished today out of it", () => {
    render(<OrderTrendChart days={7} data={week} />);
    expect(screen.getByText("المعدل 19 طلبًا في اليوم، وأعلى يوم الثلاثاء")).toBeVisible();
    // Two finished days make one curve; a drop to today's 3 would look like a collapse.
    expect(chart().querySelector(".trend-path")!.getAttribute("d")!.match(/C/g)).toHaveLength(1);
    expect(labels()).toEqual(expect.arrayContaining(["الثلاثاء", "اليوم", "18", "20"]));
    expect(screen.getByText("اليوم حتى الآن: 3 طلبات.")).toBeVisible();
  });

  it("points to what the forecast expects today, for orders only", () => {
    const { rerender } = render(<OrderTrendChart days={7} expectedToday={26} data={week} />);
    expect(labels()).toContain("26");
    expect(screen.getByText("اليوم حتى الآن 3 من نحو 26 طلبًا نتوقعها.")).toBeVisible();
    rerender(<OrderTrendChart days={7} metric="revenue" expectedToday={26} data={week} />);
    expect(labels()).not.toContain("26");
  });

  it("names the strongest weekday of a month and marks only its best and worst day", () => {
    const month = Array.from({ length: 30 }, (_, i) => {
      const day = new Date(Date.UTC(2026, 11, 2 + i));
      return point(day.toISOString().slice(0, 10), day.getUTCDay() === 5 ? 41 : 11 + (i % 3));
    });
    render(<OrderTrendChart days={30} data={month} />);
    expect(screen.getByText(/وأقوى أيام الأسبوع الجمعة$/)).toBeVisible();
    expect([...chart().querySelectorAll(".trend-value")].map((text) => text.textContent)).toEqual(["41", "11"]);
    expect(labels()).toContain("الجمعة");
  });

  it("reads days out with the arrow keys", async () => {
    render(<OrderTrendChart days={7} data={week} />);
    chart().focus();
    await userEvent.keyboard("{ArrowLeft}");
    expect(screen.getByRole("status")).toHaveTextContent("الثلاثاء، 29 ديسمبر: 20 طلبًا، مبيعات 0 ر.ي");
  });

  it("shows hours from the first order to now in Yemen, and none that have not happened", () => {
    vi.useFakeTimers({ now: new Date("2026-12-30T10:30:00Z") });
    render(<OrderTrendChart days={1} data={hours({ 11: 2, 12: 4 })} />);
    expect(labels()).toEqual(expect.arrayContaining(["11 صباحًا", "12 ظهرًا", "1 ظهرًا"]));
    expect(labels()).not.toContain("2 ظهرًا");
  });

  it("explains an empty day instead of showing a bare grid", () => {
    render(<OrderTrendChart days={1} expectedToday={26} data={hours({})} />);
    expect(screen.getByText("لم يصل طلب اليوم بعد، ونتوقع نحو 26 طلبًا.")).toBeVisible();
  });
});
