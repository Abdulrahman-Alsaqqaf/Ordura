import { expect, it } from "vitest";
import { restaurant_amount } from "./format_money";

it("excludes only the courier fee from restaurant sales, preserving precision", () => {
  expect(restaurant_amount({total_amount:"1750.000", delivery_fee:"550.000"})).toBe("1200.000");
  expect(restaurant_amount({total_amount:"100.001", delivery_fee:"0.002"})).toBe("99.999");
  expect(restaurant_amount({total_amount:"100.001", delivery_fee:null})).toBe("100.001");
  expect(restaurant_amount({total_amount:"50.000", delivery_fee:"60.000"})).toBeNull();
});
