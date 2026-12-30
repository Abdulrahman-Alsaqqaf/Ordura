import { render, renderHook, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { PeriodChange } from "./period_change";
import { TopDishes } from "./top_dishes";
import { use_arrivals } from "./use_arrivals";

describe("PeriodChange", () => {
  const show = (current: number, previous: number, previousOrders = 100, days = 30) =>
    render(
      <p data-testid="change">
        <PeriodChange {...{ current, previous, previousOrders, days }} previousText="8 طلبات" />
      </p>,
    );

  it.each([
    [110, 100, "أعلى 10% من الـ30 يومًا السابقة"],
    [92, 100, "أقل 8% من الـ30 يومًا السابقة"],
    [100, 100, "مثل الـ30 يومًا السابقة"],
  ])("puts %d against %d in words", (current, previous, text) => {
    show(current, previous);
    expect(screen.getByTestId("change")).toHaveTextContent(text);
  });

  it("shows the earlier number when it is too small for a percentage", () => {
    show(12, 8, 8, 1);
    expect(screen.getByTestId("change")).toHaveTextContent("8 طلبات أمس حتى هذه الساعة");
  });

  it("does not divide by zero sales when every earlier order was cancelled", () => {
    show(500, 0, 20);
    expect(screen.getByTestId("change")).not.toHaveTextContent(/Infinity|%/);
  });
});

describe("TopDishes", () => {
  const item = (name: string, recent: number, prior: number) =>
    ({ sku: name, name, recent, prior }) as never;

  it("ranks the best sellers, says how each moved and opens the dish", () => {
    render(
      <MemoryRouter>
        <TopDishes items={[item("فتة بر", 50, 50), item("زربيان لحم", 90, 60), item("عصيد", 20, 40), item("قديم", 0, 30)]} />
      </MemoryRouter>,
    );
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("زربيان لحمبيع 90زاد 50%");
    expect(rows[1]).toHaveTextContent("ثابت");
    expect(rows[2]).toHaveTextContent("نقص 50%");
    expect(within(rows[2]!).getByRole("link")).toHaveAttribute(
      "href",
      `/catalog/items?search=${encodeURIComponent("عصيد")}`,
    );
  });
});

describe("use_arrivals", () => {
  it("points out new orders only, not the first list or a changed filter", () => {
    const { result, rerender } = renderHook(
      ({ ids, scope }) => use_arrivals(ids, scope, true),
      { initialProps: { ids: ["a", "b"], scope: "all" } },
    );
    expect(result.current.size).toBe(0);
    rerender({ ids: ["c", "a"], scope: "all" });
    expect([...result.current]).toEqual(["c"]);
    rerender({ ids: ["x"], scope: "partner_b" });
    expect(result.current.size).toBe(0);
  });
});
