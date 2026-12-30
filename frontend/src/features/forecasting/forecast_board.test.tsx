import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ItemInsights, OrdersForecast } from "@/api/api_client";
import { ForecastBoard } from "./forecast_board";

const forecast: OrdersForecast = {
  model: "YemenCalendarRidge", is_machine_learning: true, wape: 0.212, baseline_model: "SeasonalNaive(7)",
  baseline_wape: 0.264, evaluated_days: 90,
  days: [
    { date: "2026-12-30", expected: 21, low: 13, high: 28 },
    { date: "2026-12-31", expected: 26, low: 19, high: 34 },
  ],
  backtest: [{ date: "2026-12-28", actual: 18, predicted: 20 }, { date: "2026-12-29", actual: 17, predicted: 19 }],
  effects: [{ code: "THURSDAY", change: 0.23 }, { code: "SUNDAY", change: -0.154 }],
};
const item = (name: string, recent: number, prior: number, over: Partial<ItemInsights["items"][number]> = {}) => ({
  name, sku: name, category: "STAR", sold: 500, recent, prior, daily: [8.6, 11.5],
  advice: `نصيحة ${name}`, action: "NO_PROMO_NEEDED", ...over,
});

it("leads with tomorrow and compares today's orders with the expected ones", () => {
  render(<ForecastBoard forecast={forecast} items={[]} orders={4108} todayOrders={14} />);
  const board = screen.getByTestId("forecast-board");
  expect(board).toHaveTextContent("غدًا، الخميس");
  expect(board).toHaveTextContent("26 طلبًا");
  expect(board).toHaveTextContent("14 من 21 متوقعة");
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "14");
  expect(screen.getByTestId("forecast-accuracy")).toHaveTextContent("21 طلبًا من كل 100، مقابل 26");
  expect(screen.getByTestId("forecast-method")).toHaveTextContent("نموذج تعلم آلي");
});

it("does not claim an improvement or machine learning for a simple average", () => {
  render(<ForecastBoard items={[]} orders={10} forecast={{
    ...forecast, model: "MovingAverage(28)", is_machine_learning: false, wape: 0.264, effects: [],
  }} />);
  expect(screen.getByTestId("forecast-accuracy")).not.toHaveTextContent("مقابل");
  expect(screen.getByTestId("forecast-method")).not.toHaveTextContent("تعلم آلي");
  expect(screen.queryByTestId("demand-effects")).not.toBeInTheDocument();
});

it("shows the actual and predicted value of a past day, and the range of a coming day", () => {
  render(<ForecastBoard forecast={forecast} items={[]} orders={10} />);
  const chart = screen.getByRole("img", { name: /الطلبات الفعلية مقابل التوقع/ });
  fireEvent.keyDown(chart, { key: "ArrowRight" });
  expect(screen.getByRole("status")).toHaveTextContent("من 19 إلى 34");
  fireEvent.keyDown(chart, { key: "ArrowLeft" });
  fireEvent.keyDown(chart, { key: "ArrowLeft" });
  expect(screen.getByRole("status")).toHaveTextContent("الفعلي 17");
  expect(screen.getByRole("status")).toHaveTextContent("التوقع 19");
});

it("lists quantities to prepare and only the items that need attention", () => {
  render(<ForecastBoard forecast={forecast} orders={10} items={[
    item("كبير", 294, 309), item("وسط", 107, 157), item("جبن", 31, 30, { action: "VISIBILITY_CAMPAIGN" }),
    item("نادر", 0, 0, { daily: [] }),
  ]} />);
  const row = screen.getByRole("row", { name: /كبير/ });
  expect(within(row).getAllByRole("cell").slice(0, 3).map((c) => c.textContent)).toEqual(["9", "12", "20"]);
  expect(screen.getByTestId("preparation-list")).toHaveTextContent("كافية للتوقع: نادر");
  const advice = screen.getByTestId("item-advice");
  expect(advice).toHaveTextContent("نصيحة وسط");
  expect(advice).toHaveTextContent("نصيحة جبن");
  expect(advice).not.toHaveTextContent("نصيحة كبير");
});
