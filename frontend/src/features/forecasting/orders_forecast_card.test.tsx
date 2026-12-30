import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { OrdersForecastCard } from "./orders_forecast_card";

const forecast = {
  model: "YemenCalendarRidge", is_machine_learning: true, wape: 0.161, baseline_model: "SeasonalNaive(7)",
  baseline_wape: 0.294, evaluated_days: 90,
  days: [{ date: "2027-01-01", expected: 39, low: 32, high: 46 }, { date: "2027-01-02", expected: 27, low: 20, high: 34 }],
};

it("shows the expected orders, the range and the measured error of a learned model", () => {
  render(<OrdersForecastCard forecast={forecast} />);
  expect(screen.getByText("تعلم آلي")).toBeInTheDocument();
  expect(screen.getByText("من 32 إلى 46")).toBeInTheDocument();
  expect(screen.getByTestId("orders-forecast-card")).toHaveTextContent("66 طلبًا متوقعًا");
  expect(screen.getByTestId("orders-forecast-card")).toHaveTextContent("16.1٪ مقابل 29.4٪");
});

it("does not call a simple average machine learning", () => {
  render(<OrdersForecastCard forecast={{ ...forecast, model: "MovingAverage(28)", is_machine_learning: false }} />);
  expect(screen.queryByText("تعلم آلي")).not.toBeInTheDocument();
  expect(screen.getByText("طريقة إحصائية")).toBeInTheDocument();
});
