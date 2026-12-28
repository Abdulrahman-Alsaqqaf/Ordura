import { expect, it } from "vitest";
import { trainingSlug } from "./connected_history";
import { sanaa_demo_catalog } from "./sanaa_demo_catalog";

it("scopes each connected manager to the matching training restaurant", () => {
  const ids = ["1d52a8c4-babb-4448-9b08-e3809e6d7d3b","e20d1e08-f443-4736-b5f9-ffbfd49dc45b","a1987c53-c6bb-41b3-a3e3-b0fbbe577bb5","7f80690a-d626-4254-8d10-e0319b3ce5f6","31375579-1cb4-45f9-b8dd-7f66ed234691","b216eed7-467c-4446-a753-4558933f4781","4b0d91b7-d91c-4278-bf20-d77c83dba08d"];
  const slugs = ids.map(tenant_id => trainingSlug({ tenant_id, role: "RESTAURANT_ADMIN" }));
  expect(slugs.sort()).toEqual(sanaa_demo_catalog.map(r => r.slug).sort());
  expect(trainingSlug({ tenant_id: ids[4]!, role: "RESTAURANT_ADMIN" })).toBe("sanaa-castle");
  for (const role of ["CASHIER", "PLATFORM_SUPER_ADMIN", "BRANCH_SUPERVISOR"]) {
    expect(trainingSlug({ tenant_id: ids[4]!, role })).toBeUndefined();
  }
  expect(trainingSlug({ tenant_id: "unknown", role: "RESTAURANT_ADMIN" })).toBeUndefined();
});
