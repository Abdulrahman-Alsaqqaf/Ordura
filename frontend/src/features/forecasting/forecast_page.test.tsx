import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import type { ItemInsights, OrdersForecast } from "@/api/api_client";
import { ApiError } from "@/api/api_error";
import { AppProviders } from "@/app/app_providers";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { create_sanaa_demo_dataset } from "@/mocks/sanaa_seed";
import { AccuracyView } from "./accuracy_view";
import { ForecastChart, forecast_chart_points } from "./forecast_chart";
import { day_reason_ar, split_by_weight } from "./forecast_format";
import { ForecastPage } from "./forecast_page";

const forecast: OrdersForecast = {
  model: "YemenCalendarRidge", is_machine_learning: true, wape: 0.21, baseline_model: "SeasonalNaive(7)",
  baseline_wape: 0.31, evaluated_days: 90,
  days: [
    { date: "2026-12-30", expected: 21, low: 13, high: 28 },
    { date: "2026-12-31", expected: 26, low: 19, high: 34 },
  ],
  backtest: [{ date: "2026-12-29", actual: 17, predicted: 19 }],
  effects: [{ code: "THURSDAY", change: 0.23 }, { code: "WEDNESDAY", change: 0.01 }, { code: "LATE_MONTH", change: -0.09 }],
};

const item = (name: string, recent: number, prior: number, daily: number[]): ItemInsights["items"][number] => ({
  name, sku: name, category: "STAR", sold: 500, recent, prior, daily, advice: "",
});

/** Ten orders a day of the given price, from the first of November to 30 December. */
const december = (price: number) => Array.from({ length: 60 }, (_, i) => ({
  bucket_label: new Date(Date.UTC(2026, 10, 1 + i)).toISOString().slice(0, 10), orders_count: 10, revenue_yer: `${10 * price}.000`,
}));

let client: MockApiClient;

beforeEach(() => {
  const dataset = create_sanaa_demo_dataset();
  const user = dataset.accounts.find((a) => a.user.role === "RESTAURANT_ADMIN")!.user;
  client = new MockApiClient({ dataset, initialUser: user });
  vi.spyOn(client, "get_item_insights").mockResolvedValue({
    through: "2026-12-29", orders: 4000, orders_forecast: forecast,
    items: [item("كبير", 100, 95, [9, 12]), item("وسط", 60, 100, [4, 5]), item("نادر", 3, 2, [])],
  });
  vi.spyOn(client, "get_order_summary").mockResolvedValue({ today_orders_count: 14, trend_series: december(1000) } as never);
});

const show = (path = "/forecasting") =>
  render(
    <AppProviders env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }} queryClient={create_query_client()} apiClient={client}>
      <MemoryRouter initialEntries={[path]}><ForecastPage /></MemoryRouter>
    </AppProviders>,
  );

it("opens on today and changes the orders and the dishes with the picked day", async () => {
  show();
  const week = await screen.findByTestId("forecast-week");
  expect(week).toHaveTextContent("نحو 47 طلبًا في سبعة أيام، وأكثرها ازدحامًا غدًا");
  await waitFor(() => expect(screen.getByTestId("forecast-day-orders")).toHaveTextContent("21"));
  expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "14");
  const dish = () => within(screen.getByTestId("preparation-list")).getByText("كبير").closest("li")!;
  await waitFor(() => expect(dish()).toHaveTextContent("9"));

  await userEvent.click(screen.getByRole("button", { name: /^غدًا، الخميس/ }));
  await waitFor(() => expect(screen.getByTestId("forecast-day-orders")).toHaveTextContent("26"));
  await waitFor(() => expect(dish()).toHaveTextContent("12"));
  expect(week).toHaveTextContent("يوم الخميس أعلى من اليوم المعتاد بنحو 23%، وآخر الشهر يخفض الطلبات بنحو 9%.");
  expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  expect(week).toHaveTextContent("لا يمكن توقعها بعد: نادر");
});

it("lets the owner pick a monthly goal, and says how far this month will fall short", async () => {
  show("/forecasting/goal");
  const picker = await screen.findByTestId("goal-picker");
  expect(picker).toHaveTextContent("بعت الشهر الماضي 300,000 ر.ي");
  await userEvent.click(within(picker).getByRole("button", { name: /أعلى بـ20%/ }));
  expect(within(picker).getByRole("textbox")).toHaveValue("360,000");
  await userEvent.click(within(picker).getByRole("button", { name: "احفظ الهدف" }));

  // 29 days at 10,000, then 21 orders today and 26 tomorrow at 1,000: 337,000 of 360,000.
  const progress = await screen.findByTestId("goal-progress");
  expect(progress).toHaveTextContent("نتوقع أن ينقصك 23,000 ر.ي عن هدف ديسمبر");
  expect(progress).toHaveTextContent("الفرق كبير على ما بقي من الشهر");

  await userEvent.click(within(progress).getByRole("button", { name: "غيّر الهدف" }));
  const input = within(screen.getByTestId("goal-picker")).getByRole("textbox");
  await userEvent.clear(input);
  expect(screen.getByRole("button", { name: "احفظ الهدف" })).toBeDisabled();
  await userEvent.type(input, "٣٤٣٠٠٠");
  expect(input).toHaveValue("343,000");
  await userEvent.click(screen.getByRole("button", { name: "احفظ الهدف" }));
  expect(await screen.findByText("تحتاج 3 طلبات فوق المتوقع كل يوم حتى نهاية الشهر.")).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "غيّر الهدف" }));
  await userEvent.clear(screen.getByRole("textbox"));
  await userEvent.type(screen.getByRole("textbox"), "330000{Enter}");
  expect(await screen.findByText("نتوقع أن تصل إلى هدفك يوم 31 ديسمبر")).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "غيّر الهدف" }));
  await userEvent.click(screen.getByRole("button", { name: "احذف الهدف" }));
  expect(await screen.findByTestId("goal-picker")).toBeInTheDocument();
});

it("compares the delivery apps and shows which dishes lost orders", async () => {
  show("/forecasting/performance");
  const dishes = await screen.findByTestId("dish-changes");
  expect(dishes).toHaveTextContent("صنف واحد نقص طلبه في آخر 30 يومًا");
  await userEvent.click(within(dishes).getByRole("button", { name: "نقص طلبها" }));
  expect(within(dishes).getByText("وسط")).toBeInTheDocument();
  expect(within(dishes).queryByText("كبير")).not.toBeInTheDocument();

  const apps = screen.getByTestId("partner-comparison");
  expect(await within(apps).findByText("المبيعات")).toBeInTheDocument();
  // No agreed commission, so no net figure is guessed.
  expect(apps).not.toHaveTextContent("بعد العمولة");
});

it("keeps the rest of the performance view when sales are not allowed", async () => {
  vi.spyOn(client, "get_partner_scorecard").mockRejectedValue(
    new ApiError({ status: 403, code: "FORBIDDEN", endpoint: "/api/v1/insights/partner-scorecard", detail: "no" }),
  );
  show("/forecasting/performance");
  expect(await screen.findByText(/صلاحية المستحقات/)).toBeInTheDocument();
  expect(await screen.findByTestId("dish-changes")).toBeInTheDocument();
});

it("says the forecast is not ready when the branch has too little history", async () => {
  vi.mocked(client.get_item_insights).mockResolvedValue({ through: "2026-12-29", orders: 0, items: [], orders_forecast: null });
  show();
  expect(await screen.findByText("لا يكفي السجل للتوقع بعد")).toBeInTheDocument();
});

it("shows the tested error, and claims no improvement for a simple average", () => {
  const { rerender } = render(<AccuracyView forecast={forecast} />);
  expect(screen.getByTestId("forecast-accuracy")).toHaveTextContent("توقع المنصة4");
  expect(screen.getByTestId("forecast-accuracy")).toHaveTextContent("توقعنا 19 ووصل 17");
  expect(screen.getByTestId("forecast-accuracy")).toHaveTextContent("لو اعتمدت على أرقام الأسبوع السابق5");
  rerender(<AccuracyView forecast={{ ...forecast, model: "MovingAverage(28)", is_machine_learning: false, wape: 0.3, effects: [] }} />);
  expect(screen.getByTestId("forecast-accuracy")).not.toHaveTextContent("الأسبوع السابق");
  expect(screen.queryByTestId("demand-effects")).not.toBeInTheDocument();
  rerender(<AccuracyView forecast={{ ...forecast, backtest: [] }} />);
  expect(screen.getByText("لم نختبر التوقع بعد")).toBeInTheDocument();
});

it("shows the actual and predicted value of a past day, and the range of a coming day", async () => {
  render(<ForecastChart points={forecast_chart_points(forecast, 35)} />);
  const chart = screen.getByRole("img");
  chart.focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(screen.getByRole("status")).toHaveTextContent("من 19 إلى 34");
  await userEvent.keyboard("{ArrowLeft}{ArrowLeft}");
  expect(screen.getByRole("status")).toHaveTextContent("وصل 17");
  expect(screen.getByRole("status")).toHaveTextContent("توقعنا 19");
});

it("splits a day so that its parts add up to the day", () => {
  expect(split_by_weight(26, [299, 1412, 606, 1790])).toEqual([2, 9, 4, 11]);
  expect(split_by_weight(5, [0, 0])).toEqual([0, 0]);
  expect(day_reason_ar("2026-12-31", [])).toBeNull();
});
