import { render, screen, within } from "@testing-library/react";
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

  it("draws a week as named days and leaves unfinished today out of the average", () => {
    render(<OrderTrendChart days={7} data={week} />);
    expect(screen.getByText("المعدل 19 طلبًا في اليوم، وأعلى يوم الثلاثاء")).toBeVisible();
    expect(screen.getByLabelText("الثلاثاء، 29 ديسمبر: 20 طلبًا")).toHaveTextContent("20الثلاثاء");
    expect(screen.getByLabelText("الأربعاء، 30 ديسمبر: 3 طلبات")).toHaveTextContent("3اليوم");
    expect(screen.getByRole("status")).toHaveTextContent("اليوم حتى الآن: 3 طلبات.");
  });

  it("sets today against what the forecast expects", () => {
    render(<OrderTrendChart days={7} expectedToday={26} data={week} />);
    expect(screen.getByRole("status")).toHaveTextContent("اليوم حتى الآن 3 من نحو 26 طلبًا نتوقعها.");
  });

  it("lays a month out by week from Saturday and shades days by how busy they were", () => {
    // 2026-12-02 is a Wednesday; Fridays sell most.
    const month = Array.from({ length: 30 }, (_, i) => {
      const day = new Date(Date.UTC(2026, 11, 2 + i));
      return point(day.toISOString().slice(0, 10), day.getUTCDay() === 5 ? 40 : 10 + (i % 3));
    });
    render(<OrderTrendChart days={30} data={month} />);
    expect(screen.getByText(/وأقوى أيام الأسبوع الجمعة$/)).toBeVisible();
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(6);
    expect(within(rows[1]!).getByRole("rowheader")).toHaveTextContent("28 نوفمبر");
    expect(within(rows[1]!).getAllByRole("cell").findIndex((cell) => cell.textContent)).toBe(4);
    expect(screen.getByLabelText("الجمعة، 4 ديسمبر: 40 طلبًا")).toHaveAttribute("data-shade", "4");
    expect(screen.getByLabelText("الأربعاء، 2 ديسمبر: 10 طلبات")).toHaveAttribute("data-shade", "0");
  });

  it("reads out the day under the pointer", async () => {
    render(<OrderTrendChart days={7} data={week} />);
    await userEvent.hover(screen.getByLabelText("الثلاثاء، 29 ديسمبر: 20 طلبًا"));
    expect(screen.getByRole("status")).toHaveTextContent("الثلاثاء، 29 ديسمبر: 20 طلبًا، مبيعات 0 ر.ي");
  });

  it("shows hours from the first order to now in Yemen, and none that have not happened", () => {
    vi.useFakeTimers({ now: new Date("2026-12-30T10:30:00Z") });
    render(<OrderTrendChart days={1} data={hours({ 12: 4 })} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByLabelText("12 ظهرًا: 4 طلبات")).toBeInTheDocument();
    expect(screen.getByLabelText("1 ظهرًا: لا طلبات")).toBeInTheDocument();
  });

  it("explains an empty day instead of showing a bare grid", () => {
    render(<OrderTrendChart days={1} expectedToday={26} data={hours({})} />);
    expect(screen.getByText("لم يصل طلب اليوم بعد، ونتوقع نحو 26 طلبًا.")).toBeVisible();
  });
});
