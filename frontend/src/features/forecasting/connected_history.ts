// Only training tenants can see the corresponding synthetic branch series.
const trainingSlugs = new Map([
  ["1d52a8c4-babb-4448-9b08-e3809e6d7d3b", "sanaa-shaibani-golden"],
  ["e20d1e08-f443-4736-b5f9-ffbfd49dc45b", "sanaa-shawaya-altazaj"],
  ["a1987c53-c6bb-41b3-a3e3-b0fbbe577bb5", "sanaa-pastry-pioneer"],
  ["7f80690a-d626-4254-8d10-e0319b3ce5f6", "sanaa-almathaq-alraqi"],
  ["31375579-1cb4-45f9-b8dd-7f66ed234691", "sanaa-castle"],
  ["b216eed7-467c-4446-a753-4558933f4781", "sanaa-hazem"],
  ["4b0d91b7-d91c-4278-bf20-d77c83dba08d", "sanaa-downtown"],
]);

export function trainingSlug(user?: { tenant_id?: string | null; role: string } | null) {
  return user?.role === "RESTAURANT_ADMIN" && user.tenant_id
    ? trainingSlugs.get(user.tenant_id)
    : undefined;
}
