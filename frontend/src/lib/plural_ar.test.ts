import { expect, it } from "vitest";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

it.each([
  [0, "0 طلبًا"],
  [1, "طلب واحد"],
  [2, "طلبان"],
  [3, "3 طلبات"],
  [10, "10 طلبات"],
  [11, "11 طلبًا"],
  [100, "100 طلبًا"],
  [103, "103 طلبات"],
  [1250, "1,250 طلبًا"],
])("counts %i orders the way it is said in Arabic", (count, text) => {
  expect(count_ar(count, ORDER_FORMS)).toBe(text);
});
