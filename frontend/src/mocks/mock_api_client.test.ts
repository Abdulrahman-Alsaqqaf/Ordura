import { describe, expect, it, vi } from "vitest";
import { is_abort_error, is_api_error } from "@/api/api_error";
import type { MenuItemCreateRequest, PartnerMappingCreateRequest } from "@/api/api_types";
import { MockApiClient } from "@/mocks/mock_api_client";
import { create_seed_dataset, MOCK_DEV_PASSWORD, MOCK_IDS } from "@/mocks/seed_fixtures";

describe("MockApiClient Contract Fidelity (v2.3.0)", () => {
  it("supports all 4 seeded accounts and returns generic 401 on invalid login", async () => {
    const client = new MockApiClient();

    await expect(
      client.login({ email: "unknown@ordura.example", password: MOCK_DEV_PASSWORD }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 401);

    const adminLogin = await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    expect(adminLogin.user.role).toBe("RESTAURANT_ADMIN");
    expect(adminLogin.user.tenant_name).toBe("مطعم ريدان للتراث والمندي");

    const superLogin = await client.login({
      email: "dev.superadmin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    expect(superLogin.user.role).toBe("PLATFORM_SUPER_ADMIN");
    expect(superLogin.user.tenant_id).toBeNull();
    expect(superLogin.user.tenant_name).toBeNull();
  });

  it("returns Backend-aligned health status ('healthy') and honors AbortSignal on reads (m-4, m-5)", async () => {
    const client = new MockApiClient();
    const health = await client.get_health();
    expect(health.status).toBe("healthy");
    expect(health.database.connected).toBe(true);

    const controller = new AbortController();
    controller.abort();

    let caughtError: unknown;
    try {
      await client.get_health({ signal: controller.signal });
    } catch (error) {
      caughtError = error;
    }
    expect(is_abort_error(caughtError, controller.signal)).toBe(true);
  });

  it("keeps seeded fixtures consistent with Backend items_count and options schema (m-6)", () => {
    const dataset = create_seed_dataset();
    for (const order of dataset.orders) {
      expect(order.detail.items_count).toBe(order.detail.items?.length ?? 0);
    }

    const orderNew = dataset.orders.find((o) => o.detail.id === MOCK_IDS.orderAlphaNew);
    expect(orderNew?.detail.items?.[0]?.options).toEqual([
      { name: "خبز ملوج إضافي", price_delta: "600.000", quantity: 1 },
    ]);
  });

  it("blocks PLATFORM_SUPER_ADMIN from all tenant endpoints with 403", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.superadmin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    await expect(client.list_branches()).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 403,
    );
    await expect(client.list_active_integrations()).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 403,
    );
    await expect(client.list_orders()).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 403,
    );
    await expect(client.list_catalog_items()).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 403,
    );
  });

  it("enforces RLS tenant isolation and BRANCH_SUPERVISOR scoping including zero-branch override", async () => {
    const client = new MockApiClient();

    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    await expect(client.get_order_detail(MOCK_IDS.orderBetaDelivered)).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 404,
    );
    await expect(
      client.list_orders({ branch_id: MOCK_IDS.branchBeta01 }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);

    await client.login({
      email: "dev.supervisor@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    const supBranches = await client.list_branches();
    expect(supBranches.map((b) => b.code)).toEqual(["SAN-HDA-01"]);

    await expect(
      client.get_order_detail(MOCK_IDS.orderAlphaCancelledInactiveBranch),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);

    await expect(
      client.create_catalog_item({
        internal_sku: "SUP-1",
        canonical_name_ar: "ممنوع",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);

    client.set_active_user_override_for_test({
      id: MOCK_IDS.userAlphaSupervisor,
      email: "dev.supervisor@ordura.example",
      full_name: "مشرف بلا فروع",
      role: "BRANCH_SUPERVISOR",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    });
    const emptyOrders = await client.list_orders();
    expect(emptyOrders.total).toBe(0);
    expect(emptyOrders.items).toEqual([]);
    await expect(
      client.list_orders({ branch_id: MOCK_IDS.branchAlpha01 }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);
  });

  it("enforces orders query validation and omits menu_item_id on OrderItemDTO (OAD-05)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    await expect(
      client.list_orders({ source_code: "mock_partner_a", source_id: MOCK_IDS.partnerA }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    await expect(
      client.list_orders({ placed_from: "2026-12-19T00:00:00" }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    const filtered = await client.list_orders({
      status: ["PREPARING", "READY"],
      sort_by: "total_amount",
      sort_order: "desc",
    });
    expect(filtered.items.map((o) => o.status)).toEqual(["PREPARING", "READY"]);

    const detail = await client.get_order_detail(MOCK_IDS.orderAlphaReadyConflict);
    expect(detail.items?.length).toBeGreaterThan(0);
    for (const item of detail.items ?? []) {
      expect("menu_item_id" in item).toBe(false);
    }

    const history = await client.get_order_history(MOCK_IDS.orderAlphaReadyConflict);
    expect(history.some((h) => h.transition_kind === "SKIPPED_STATES")).toBe(true);
    expect(
      history.some((h) => h.applied === false && h.ignored_reason === "BACKWARD_TRANSITION"),
    ).toBe(true);

    // F2 minimal contract-aligned 422 validations
    await expect(client.get_order_detail("not-a-uuid")).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.get_order_history("not-a-uuid")).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.list_orders({ branch_id: "not-a-uuid" })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.list_orders({ search: "A".repeat(129) })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.list_orders({ page: 0 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.list_orders({ page_size: 101 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.list_orders({ source_code: "" })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
  });

  it("matches Backend catalog validation: extra=forbid, blank optional text 422, case-sensitive SKU, OAD-01 Cf/Cc (m-2)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    // extra="forbid" -> 422
    const withExtraField = {
      internal_sku: "SKU-EXTRA-1",
      canonical_name_ar: "صنف اختباري",
      is_active: true,
      tenant_id: MOCK_IDS.tenantAlpha,
    } as unknown as MenuItemCreateRequest;
    await expect(client.create_catalog_item(withExtraField)).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );

    // Blank optional text -> 422 (must send explicit null to clear)
    await expect(
      client.update_catalog_item(MOCK_IDS.menuAlphaClassicBurger, { canonical_name_en: "   " }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    const cleared = await client.update_catalog_item(MOCK_IDS.menuAlphaClassicBurger, {
      canonical_name_en: null,
    });
    expect(cleared.canonical_name_en).toBeNull();

    // Case-sensitive SKU uniqueness matching PostgreSQL uq_menu_items_tenant_sku
    const lowerCaseSku = await client.create_catalog_item({
      internal_sku: "sku-brg-001",
      canonical_name_ar: "برجر بحروف صغيرة",
      is_active: true,
    });
    expect(lowerCaseSku.internal_sku).toBe("sku-brg-001");

    await expect(
      client.create_catalog_item({
        internal_sku: "SKU-BRG-001",
        canonical_name_ar: "مكرر",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 409);

    // OAD-01: ZWNJ allowed in NORMALIZED_NAME, forbidden in EXTERNAL_ID; ZWSP forbidden in both
    const zwnjNameMapping = await client.create_partner_mapping({
      integration_id: MOCK_IDS.integrationAlphaA,
      external_store_id: "STORE-ALP-A-01",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "NORMALIZED_NAME",
      raw_item_name: "مي\u200cن برجر",
      is_active: true,
    });
    expect(zwnjNameMapping.normalized_name_key).toBe("مي\u200cن برجر");

    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "0042\u200cBRG",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        raw_item_name: "برجر\u200bمخفي",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    // extra="forbid" on PartnerMappingCreateRequest (e.g., client supplying normalized_name_key)
    const mappingWithExtra = {
      integration_id: MOCK_IDS.integrationAlphaA,
      external_store_id: "STORE-ALP-A-01",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "NORMALIZED_NAME",
      raw_item_name: "صنف جديد",
      normalized_name_key: "صنف جديد",
      is_active: true,
    } as unknown as PartnerMappingCreateRequest;
    await expect(client.create_partner_mapping(mappingWithExtra)).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
  });

  it("enforces Option A, OAD-01, and exact Backend store/branch mapping eligibility including already-active PATCH is_active=true (m-1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    // 1. Inactive integration DOES NOT block mapping creation when store & parent branch are active
    const createdOnInactiveIntegration = await client.create_partner_mapping({
      integration_id: MOCK_IDS.integrationAlphaBInactive,
      external_store_id: "STORE-ALP-B-01",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "EXTERNAL_ID",
      external_item_id: "0007-NEW",
      is_active: true,
    });
    expect(createdOnInactiveIntegration.external_item_id).toBe("0007-NEW");

    // 2. Inactive parent branch blocks POST with 409
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-02",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "NEW-ITEM-01",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 409);

    // 3. Option A: duplicate against existing INACTIVE mapping returns 409; PATCH reactivates in place
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaMintLemonade,
        match_method: "EXTERNAL_ID",
        external_item_id: "0099-DRK",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 409);

    const reactivated = await client.update_partner_mapping(
      MOCK_IDS.mappingAlphaExtIdInactive,
      { is_active: true },
    );
    expect(reactivated.is_active).toBe(true);

    // 4. On inactive branch: explicit PATCH { is_active: true } on ALREADY-ACTIVE mapping MUST return 409 (m-1)
    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaOnInactiveBranch, {
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 409);

    // 5. On inactive branch: changing menu_item_id returns 409, while deactivation alone SUCCEEDS
    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaOnInactiveBranch, {
        menu_item_id: MOCK_IDS.menuAlphaChickenShawarma,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 409);

    const deactivated = await client.update_partner_mapping(
      MOCK_IDS.mappingAlphaOnInactiveBranch,
      { is_active: false },
    );
    expect(deactivated.is_active).toBe(false);

    // 6. Empty PATCH body rejected with 422
    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, {}),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);
  });

  it("clears mock session and invokes onSessionInvalidated during logout", async () => {
    const onSessionInvalidated = vi.fn();
    const client = new MockApiClient({ onSessionInvalidated });

    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    expect(await client.bootstrap_session()).not.toBeNull();

    const logoutRes = await client.logout();
    expect(logoutRes.status).toBe("logged_out");
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);
    expect(await client.bootstrap_session()).toBeNull();
  });

  it("sorts catalog items deterministically by (is_active DESC, canonical_name_ar ASC [code-point], id ASC) and paginates accurately (F3.1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    const allRes = await client.list_catalog_items({ page: 1, page_size: 100 });
    expect(allRes.total).toBe(9);
    expect(allRes.total_pages).toBe(1);

    // Exact expected order:
    // Active items first (7) in Unicode code-point order + id ASC tie-breaker,
    // then inactive items (2) even though `آيس كريم موسمي متوقف` starts with U+0622.
    expect(allRes.items.map((item) => item.id)).toEqual([
      MOCK_IDS.menuAlphaHamzaMadda, // آرز أبيض (active, U+0622)
      MOCK_IDS.menuAlphaHamzaAbove, // أرز بخاري (active, U+0623, null optional fields)
      MOCK_IDS.menuAlphaClassicBurger, // برجر لحم كلاسيك (active, U+0628)
      MOCK_IDS.menuAlphaTieBreakerFirst, // بطاطس مقلية (active, id ...7708 before ...7709)
      MOCK_IDS.menuAlphaTieBreakerSecond, // بطاطس مقلية (active, id ...7709)
      MOCK_IDS.menuAlphaChickenShawarma, // شاورما دجاج عربي (active, U+0634)
      MOCK_IDS.menuAlphaMintLemonade, // عصير ليمون بالنعناع (active, U+0639)
      MOCK_IDS.menuAlphaInactiveEarlyName, // آيس كريم موسمي متوقف (inactive, U+0622)
      MOCK_IDS.menuAlphaSeasonalInactive, // وجبة موسمية متوقفة (inactive, U+0648)
    ]);

    // Optional null fields preserved faithfully on seeded fixtures
    const nullFieldsItem = allRes.items.find((i) => i.id === MOCK_IDS.menuAlphaHamzaAbove);
    expect(nullFieldsItem?.canonical_name_en).toBeNull();
    expect(nullFieldsItem?.category).toBeNull();

    // Pagination across 9 items with page_size=5 -> 2 pages + empty out-of-range page 3
    const page1 = await client.list_catalog_items({ page: 1, page_size: 5 });
    expect(page1.items.length).toBe(5);
    expect(page1.total).toBe(9);
    expect(page1.total_pages).toBe(2);

    const page2 = await client.list_catalog_items({ page: 2, page_size: 5 });
    expect(page2.items.length).toBe(4);
    expect(page2.items[0]?.id).toBe(MOCK_IDS.menuAlphaChickenShawarma);
    expect(page2.items[3]?.id).toBe(MOCK_IDS.menuAlphaSeasonalInactive);

    const outOfRange = await client.list_catalog_items({ page: 3, page_size: 5 });
    expect(outOfRange.items).toEqual([]);
    expect(outOfRange.total).toBe(9);
    expect(outOfRange.total_pages).toBe(2);

    // Explicit Hamza code-point order verification (U+0622 < U+0623 < U+0625 < U+0627)
    // matching PostgreSQL LC_COLLATE='C' and Backend offline test suite.
    await client.create_catalog_item({
      internal_sku: "SKU-HMZ-ALIF",
      canonical_name_ar: "ارز سادة", // U+0627
      is_active: true,
    });
    await client.create_catalog_item({
      internal_sku: "SKU-HMZ-BELOW",
      canonical_name_ar: "إرز مصري", // U+0625
      is_active: true,
    });

    const hamzaPage = await client.list_catalog_items({ page: 1, page_size: 100 });
    const hamzaNames = hamzaPage.items
      .filter((i) => i.is_active && i.canonical_name_ar.includes("رز"))
      .map((i) => i.canonical_name_ar);
    expect(hamzaNames).toEqual(["آرز أبيض", "أرز بخاري", "إرز مصري", "ارز سادة"]);
  });

  it("enforces strict UUID 422 validation on get_catalog_item and update_catalog_item (F3.1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    await expect(client.get_catalog_item("not-a-valid-uuid")).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    await expect(client.get_catalog_item("   ")).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    // Valid foreign-tenant UUID still returns 404 (RLS isolation preserved)
    await expect(client.get_catalog_item(MOCK_IDS.menuBetaPizza)).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 404 && err.code === "NOT_FOUND",
    );

    await expect(
      client.update_catalog_item("invalid-uuid-value", { is_active: false }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    // Valid non-existent UUID on update still returns 404
    await expect(
      client.update_catalog_item("77777777-7777-4777-8777-7777777777ff", { is_active: false }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 404 && err.code === "NOT_FOUND",
    );

    // F3.1-MIN-1: Valid uppercase hex UUID succeeds on both get_catalog_item and update_catalog_item
    // (including re-submitting the item's own internal_sku without a false 409 self-conflict)
    const created = await client.create_catalog_item({
      internal_sku: "SKU-UPPER-UUID",
      canonical_name_ar: "صنف اختبار معرف كبير",
      is_active: true,
    });
    const uppercaseId = created.id.toUpperCase();
    expect(uppercaseId).not.toBe(created.id); // contains hex letters A-F (`DDDDDDDD-...`)

    const fetchedByUpper = await client.get_catalog_item(uppercaseId);
    expect(fetchedByUpper.id).toBe(created.id);
    expect(fetchedByUpper.internal_sku).toBe("SKU-UPPER-UUID");

    const updatedByUpper = await client.update_catalog_item(uppercaseId, {
      internal_sku: "SKU-UPPER-UUID",
      is_active: false,
    });
    expect(updatedByUpper.id).toBe(created.id);
    expect(updatedByUpper.is_active).toBe(false);
  });

  it("validates list_catalog_items query bounds, NFC normalization, and NUL rejection (F3.1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    // page & page_size bounds
    await expect(client.list_catalog_items({ page: 0 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    await expect(client.list_catalog_items({ page: -1 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    await expect(client.list_catalog_items({ page: 1.5 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    await expect(client.list_catalog_items({ page_size: 0 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    await expect(client.list_catalog_items({ page_size: 101 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    expect((await client.list_catalog_items({ page: 1, page_size: 1 })).items.length).toBe(1);
    expect((await client.list_catalog_items({ page: 1, page_size: 100 })).items.length).toBe(9);

    // category & search length limits
    await expect(
      client.list_catalog_items({ category: "ت".repeat(101) }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    await expect(
      client.list_catalog_items({ search: "ب".repeat(129) }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    // Max valid lengths (100 / 128) accepted without error
    expect((await client.list_catalog_items({ category: "ت".repeat(100) })).items).toEqual([]);
    expect((await client.list_catalog_items({ search: "ب".repeat(128) })).items).toEqual([]);

    // F3.1-OBS-2: Non-BMP astral characters (e.g. 🍔 U+1F354 -> 2 UTF-16 code units, 1 Unicode code point)
    // must be counted by Unicode code points matching Python `len()` in Backend.
    const astralCategory100 = "🍔".repeat(100);
    expect(astralCategory100.length).toBe(200);
    expect((await client.list_catalog_items({ category: astralCategory100 })).items).toEqual([]);
    await expect(
      client.list_catalog_items({ category: "🍔".repeat(101) }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    const astralSearch128 = "🍔".repeat(128);
    expect(astralSearch128.length).toBe(256);
    expect((await client.list_catalog_items({ search: astralSearch128 })).items).toEqual([]);
    await expect(
      client.list_catalog_items({ search: "🍔".repeat(129) }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    // NUL byte rejection in both category and search
    await expect(
      client.list_catalog_items({ category: "البرجر\x00" }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    await expect(
      client.list_catalog_items({ search: "برجر\x00" }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    // NFC normalization: decomposed NFD Hamza (`ا` + `\u0654`) matches composed NFC `أ`
    const nfdSearchRes = await client.list_catalog_items({ search: "  ا\u0654رز  " });
    expect(nfdSearchRes.items.map((i) => i.id)).toEqual([MOCK_IDS.menuAlphaHamzaAbove]);

    const nfdCategoryRes = await client.list_catalog_items({
      category: "  الا\u0654طباق الجانبية  ",
    });
    expect(nfdCategoryRes.items.map((i) => i.id)).toEqual([
      MOCK_IDS.menuAlphaHamzaMadda,
      MOCK_IDS.menuAlphaTieBreakerSecond,
    ]);

    // Blank/whitespace-only category & search ignored cleanly (matches MenuItemListFilterParams)
    expect((await client.list_catalog_items({ category: "   ", search: "   " })).total).toBe(9);
  });

  it("synchronizes partner mapping projections when update_catalog_item is called with an uppercase UUID (F3.1-REM-MIN-1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    const createdItem = await client.create_catalog_item({
      internal_sku: "SKU-UPPER-SYNC-OLD",
      canonical_name_ar: "صنف مرتبط قديم",
      is_active: true,
    });
    const uppercaseId = createdItem.id.toUpperCase();
    expect(uppercaseId).not.toBe(createdItem.id);

    const createdMapping = await client.create_partner_mapping({
      integration_id: MOCK_IDS.integrationAlphaA,
      external_store_id: "STORE-ALP-A-01",
      menu_item_id: createdItem.id,
      match_method: "EXTERNAL_ID",
      external_item_id: "EXT-UPPER-SYNC-01",
      is_active: true,
    });

    await client.update_catalog_item(uppercaseId, {
      internal_sku: "SKU-UPPER-SYNC-NEW",
      canonical_name_ar: "صنف مرتبط محدث",
      is_active: false,
    });

    const mappingsRes = await client.list_partner_mappings({ menu_item_id: createdItem.id });
    const syncedMapping = mappingsRes.items.find((m) => m.id === createdMapping.id);
    expect(syncedMapping).toBeDefined();
    expect(syncedMapping?.menu_item_sku).toBe("SKU-UPPER-SYNC-NEW");
    expect(syncedMapping?.menu_item_name_ar).toBe("صنف مرتبط محدث");
    expect(syncedMapping?.menu_item_is_active).toBe(false);
  });

  it("rejects raw category and search strings exceeding max length before trim (F3.1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    const paddedCategory = ` ${"ت".repeat(100)} `;
    expect(paddedCategory.trim().length).toBe(100);
    expect(paddedCategory.length).toBe(102);
    await expect(client.list_catalog_items({ category: paddedCategory })).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    const paddedSearch = ` ${"ب".repeat(128)} `;
    expect(paddedSearch.trim().length).toBe(128);
    expect(paddedSearch.length).toBe(130);
    await expect(client.list_catalog_items({ search: paddedSearch })).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
  });

  it("rejects category and search inputs that exceed max length after NFC expansion (F3.1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    // U+0958 (Devanagari QA) expands under NFC to U+0915 + U+093C (2 code points).
    // 51 raw code points (<= 100) expand to 102 code points (> 100) after NFC.
    const nfcExpandedCategory = "\u0958".repeat(51);
    expect(nfcExpandedCategory.length).toBe(51);
    expect(nfcExpandedCategory.normalize("NFC").length).toBe(102);
    await expect(
      client.list_catalog_items({ category: nfcExpandedCategory }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    // 50 raw code points expand to exactly 100 code points after NFC -> accepted
    expect((await client.list_catalog_items({ category: "\u0958".repeat(50) })).items).toEqual(
      [],
    );

    // 65 raw code points (<= 128) expand to 130 code points (> 128) after NFC -> rejected
    const nfcExpandedSearch = "\u0958".repeat(65);
    expect(nfcExpandedSearch.length).toBe(65);
    expect(nfcExpandedSearch.normalize("NFC").length).toBe(130);
    await expect(client.list_catalog_items({ search: nfcExpandedSearch })).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
  });

  it("sorts list_catalog_stores and list_partner_mappings deterministically matching Backend ORDER BY (F4.1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    // 1. Trusted stores order: (source_code ASC, branch_code ASC, external_store_id ASC, id ASC)
    const stores = await client.list_catalog_stores();
    expect(stores.map((s) => s.id)).toEqual([
      MOCK_IDS.storeAlphaA01, // mock_partner_a, ALP-RYD-01, STORE-ALP-A-01
      MOCK_IDS.storeAlphaA01InactiveStore, // mock_partner_a, ALP-RYD-01, STORE-ALP-A-OLD
      MOCK_IDS.storeAlphaA02InactiveBranch, // mock_partner_a, ALP-RYD-02, STORE-ALP-A-02
      MOCK_IDS.storeAlphaB01InactiveIntegration, // mock_partner_b, ALP-RYD-01, STORE-ALP-B-01
    ]);

    // 2. Partner mappings order: (is_active DESC, source_code ASC, external_store_id ASC, match_method ASC, id ASC)
    const mappingsPage = await client.list_partner_mappings({ page: 1, page_size: 100 });
    expect(mappingsPage.total).toBe(5);
    expect(mappingsPage.items.map((m) => m.id)).toEqual([
      MOCK_IDS.mappingAlphaExtIdActive, // active, mock_partner_a, STORE-ALP-A-01, EXTERNAL_ID
      MOCK_IDS.mappingAlphaNormNameActive, // active, mock_partner_a, STORE-ALP-A-01, NORMALIZED_NAME
      MOCK_IDS.mappingAlphaOnInactiveBranch, // active, mock_partner_a, STORE-ALP-A-02, EXTERNAL_ID
      MOCK_IDS.mappingAlphaActiveToInactiveItem, // active, mock_partner_b, STORE-ALP-B-01, EXTERNAL_ID
      MOCK_IDS.mappingAlphaExtIdInactive, // inactive, mock_partner_a, STORE-ALP-A-01, EXTERNAL_ID
    ]);

    // 3. Toggling active -> inactive moves row to the inactive tail; reactivating restores active position
    await client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, { is_active: false });
    const afterDeactivate = await client.list_partner_mappings({ page: 1, page_size: 100 });
    expect(afterDeactivate.items.slice(0, 3).every((m) => m.is_active)).toBe(true);
    expect(afterDeactivate.items.slice(3).map((m) => m.id)).toEqual([
      MOCK_IDS.mappingAlphaExtIdActive, // id ...8801 precedes ...8803 by id ASC tie-breaker
      MOCK_IDS.mappingAlphaExtIdInactive,
    ]);
  });

  it("enforces UUID validation, query bounds, anti-oracle 403, and role isolation on F4 endpoints (F4.1)", async () => {
    const client = new MockApiClient();

    // 1. PLATFORM_SUPER_ADMIN receives 403 on all 4 F4 endpoints
    await client.login({
      email: "dev.superadmin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    await expect(client.list_catalog_stores()).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 403,
    );
    await expect(client.list_partner_mappings()).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 403,
    );
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-BLOCKED",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);
    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, { is_active: false }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);

    // 2. BRANCH_SUPERVISOR scoped strictly to assigned branch, read-only on writes
    await client.login({
      email: "dev.supervisor@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    const supStores = await client.list_catalog_stores();
    expect(supStores.every((s) => s.branch_id === MOCK_IDS.branchAlpha01)).toBe(true);
    const supMappings = await client.list_partner_mappings();
    expect(supMappings.items.every((m) => m.branch_id === MOCK_IDS.branchAlpha01)).toBe(true);

    // Invalid branch_id UUID -> 422 before 403; valid unauthorized branch_id -> unified 403
    await expect(client.list_catalog_stores({ branch_id: "not-a-uuid" })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(
      client.list_catalog_stores({ branch_id: MOCK_IDS.branchAlpha02Inactive }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);
    await expect(client.list_partner_mappings({ branch_id: "not-a-uuid" })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(
      client.list_partner_mappings({ branch_id: MOCK_IDS.branchAlpha02Inactive }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);
    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, { is_active: false }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);

    // 3. RESTAURANT_ADMIN query bounds, UUID validation (including uppercase UUIDs), and anti-oracle 403
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    // Foreign-tenant valid branch_id -> unified 403 (zero branch oracle)
    await expect(
      client.list_catalog_stores({ branch_id: MOCK_IDS.branchBeta01 }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);
    await expect(
      client.list_partner_mappings({ branch_id: MOCK_IDS.branchBeta01 }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);

    // Invalid UUIDs on integration_id / menu_item_id / path mapping_id -> 422
    await expect(client.list_catalog_stores({ integration_id: "bad-uuid" })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.list_partner_mappings({ integration_id: "bad-uuid" })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.list_partner_mappings({ menu_item_id: "bad-uuid" })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(
      client.update_partner_mapping("bad-uuid", { is_active: false }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);
    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, { menu_item_id: "bad-uuid" }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    // page / page_size / match_method / external_store_id query validation -> 422
    await expect(client.list_partner_mappings({ page: 0 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(client.list_partner_mappings({ page_size: 101 })).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 422,
    );
    await expect(
      client.list_partner_mappings({ match_method: "INVALID" as "EXTERNAL_ID" }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);
    await expect(
      client.list_partner_mappings({ external_store_id: "STORE\x00" }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);
    await expect(
      client.list_partner_mappings({ external_store_id: "A".repeat(151) }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    // Valid uppercase UUID filters & PATCH work case-insensitively
    const createdItem = await client.create_catalog_item({
      internal_sku: "SKU-F4-UPPER",
      canonical_name_ar: "صنف اختبار F4",
      is_active: true,
    });
    const upperItemId = createdItem.id.toUpperCase();
    expect(upperItemId).not.toBe(createdItem.id);

    const createdMapping = await client.create_partner_mapping({
      integration_id: MOCK_IDS.integrationAlphaA.toUpperCase(),
      external_store_id: "  STORE-ALP-A-01  ",
      menu_item_id: upperItemId,
      match_method: "EXTERNAL_ID",
      external_item_id: "00042-UP",
      is_active: true,
    });
    expect(createdMapping.external_item_id).toBe("00042-UP");
    expect(createdMapping.menu_item_id).toBe(createdItem.id);

    const upperFilterRes = await client.list_partner_mappings({ menu_item_id: upperItemId });
    expect(upperFilterRes.items.map((m) => m.id)).toEqual([createdMapping.id]);

    const updatedUpper = await client.update_partner_mapping(createdMapping.id.toUpperCase(), {
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger.toUpperCase(),
      is_active: false,
    });
    expect(updatedUpper.menu_item_id).toBe(MOCK_IDS.menuAlphaClassicBurger);
    expect(updatedUpper.is_active).toBe(false);
  });

  it("enforces Unicode code-point limits and Backend eligibility-before-menu-item order on partner mapping writes (F4.1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    // 1. Non-BMP astral chars counted by Unicode code points (Python len() parity)
    const extId128 = "🍔".repeat(128);
    expect(extId128.length).toBe(256);
    const createdAstralExt = await client.create_partner_mapping({
      integration_id: MOCK_IDS.integrationAlphaA,
      external_store_id: "STORE-ALP-A-01",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "EXTERNAL_ID",
      external_item_id: extId128,
      is_active: true,
    });
    expect(createdAstralExt.external_item_id).toBe(extId128);

    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "🍔".repeat(129),
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    const name255 = "🍔".repeat(255);
    expect(name255.length).toBe(510);
    const createdAstralName = await client.create_partner_mapping({
      integration_id: MOCK_IDS.integrationAlphaA,
      external_store_id: "STORE-ALP-A-01",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "NORMALIZED_NAME",
      raw_item_name: name255,
      is_active: true,
    });
    expect(createdAstralName.normalized_name_key).toBe(name255);

    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        raw_item_name: "🍔".repeat(256),
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    // Raw input > 1024 code points rejected even if collapsed whitespace would be short
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        raw_item_name: `${" ".repeat(1020)}برجر طويل`,
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    // 2. Invalid external_store_id / integration_id / menu_item_id in body -> 422
    await expect(
      client.create_partner_mapping({
        integration_id: "not-a-uuid",
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-01",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE\u200c01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-01",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    // 3. Inactive store/branch eligibility check runs BEFORE menu_item existence (409 before 404, matching Backend)
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-OLD",
        menu_item_id: MOCK_IDS.menuBetaPizza, // foreign-tenant item
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-INACTIVE-STORE",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 409);

    // Active store + foreign-tenant menu_item -> 404
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuBetaPizza,
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-FOREIGN-ITEM",
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 404);

    // 4. Deactivation-only sending same current menu_item_id on inactive branch SUCCEEDS (Backend parity)
    const deactivatedWithSameMenu = await client.update_partner_mapping(
      MOCK_IDS.mappingAlphaOnInactiveBranch,
      {
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger.toUpperCase(),
        is_active: false,
      },
    );
    expect(deactivatedWithSameMenu.is_active).toBe(false);
  });

  it("matches LiveApiClient JSON.stringify semantics for explicit undefined fields while keeping null and extra-field 422 rejections (F4.1-MIN-1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    // 1. PATCH with only explicit undefined properties is treated as empty body -> 422
    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, {
        menu_item_id: undefined,
      }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) &&
        err.status === 422 &&
        err.code === "VALIDATION_ERROR" &&
        err.detail === "Update payload cannot be empty",
    );

    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, {
        menu_item_id: undefined,
        is_active: undefined,
      }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) &&
        err.status === 422 &&
        err.code === "VALIDATION_ERROR" &&
        err.detail === "Update payload cannot be empty",
    );

    // 2. PATCH with one valid field and one explicit undefined field SUCCEEDS (JSON.stringify parity)
    const toggledWithUndefinedMenu = await client.update_partner_mapping(
      MOCK_IDS.mappingAlphaExtIdActive,
      {
        menu_item_id: undefined,
        is_active: false,
      },
    );
    expect(toggledWithUndefinedMenu.is_active).toBe(false);
    expect(toggledWithUndefinedMenu.menu_item_id).toBe(MOCK_IDS.menuAlphaClassicBurger);

    const remappedWithUndefinedActive = await client.update_partner_mapping(
      MOCK_IDS.mappingAlphaExtIdActive,
      {
        menu_item_id: MOCK_IDS.menuAlphaChickenShawarma,
        is_active: undefined,
      },
    );
    expect(remappedWithUndefinedActive.menu_item_id).toBe(MOCK_IDS.menuAlphaChickenShawarma);
    expect(remappedWithUndefinedActive.is_active).toBe(false);

    // 3. POST with explicit is_active: undefined falls back to default true
    const createdDefaultActive = await client.create_partner_mapping({
      integration_id: MOCK_IDS.integrationAlphaA,
      external_store_id: "STORE-ALP-A-01",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "EXTERNAL_ID",
      external_item_id: "EXT-UNDEF-ACTIVE",
      is_active: undefined as unknown as boolean,
    });
    expect(createdDefaultActive.is_active).toBe(true);

    // 4. Explicit null and extra unknown fields remain strictly rejected with 422
    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, {
        menu_item_id: null as unknown as string,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, {
        is_active: null as unknown as boolean,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);

    await expect(
      client.update_partner_mapping(MOCK_IDS.mappingAlphaExtIdActive, {
        is_active: true,
        external_item_id: "FORBIDDEN-SCOPE-EDIT",
      } as unknown as Record<string, unknown>),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);
  });

  it("rejects U+FEFF (BOM) at leading, trailing, and middle positions matching Python str.strip() + Cf validation (F4.1-OBS-1)", async () => {
    const client = new MockApiClient();
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    const bomPositions = (base: string) => [
      `\ufeff${base}`, // leading
      `${base}\ufeff`, // trailing
      `${base.slice(0, 2)}\ufeff${base.slice(2)}`, // middle
      `  \ufeff${base}  `, // whitespace around leading BOM
    ];

    // 1. external_store_id in create_partner_mapping
    for (const badStore of bomPositions("STORE-ALP-A-01")) {
      await expect(
        client.create_partner_mapping({
          integration_id: MOCK_IDS.integrationAlphaA,
          external_store_id: badStore,
          menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
          match_method: "EXTERNAL_ID",
          external_item_id: "EXT-BOM-STORE",
          is_active: true,
        }),
      ).rejects.toSatisfy(
        (err: unknown) =>
          is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
      );
    }

    // 2. raw_item_name in create_partner_mapping
    for (const badName of bomPositions("برجر")) {
      await expect(
        client.create_partner_mapping({
          integration_id: MOCK_IDS.integrationAlphaA,
          external_store_id: "STORE-ALP-A-01",
          menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
          match_method: "NORMALIZED_NAME",
          raw_item_name: badName,
          is_active: true,
        }),
      ).rejects.toSatisfy(
        (err: unknown) =>
          is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
      );
    }

    // 3. external_item_id in create_partner_mapping
    for (const badExtId of bomPositions("EXT-99")) {
      await expect(
        client.create_partner_mapping({
          integration_id: MOCK_IDS.integrationAlphaA,
          external_store_id: "STORE-ALP-A-01",
          menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
          match_method: "EXTERNAL_ID",
          external_item_id: badExtId,
          is_active: true,
        }),
      ).rejects.toSatisfy(
        (err: unknown) =>
          is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
      );
    }

    // 4. internal_sku & canonical_name_ar in create_catalog_item (shared normalization rules)
    for (const badSku of bomPositions("SKU-BOM")) {
      await expect(
        client.create_catalog_item({
          internal_sku: badSku,
          canonical_name_ar: "صنف نظيف",
          is_active: true,
        }),
      ).rejects.toSatisfy(
        (err: unknown) =>
          is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
      );
    }

    for (const badAr of bomPositions("شاورما")) {
      await expect(
        client.create_catalog_item({
          internal_sku: "SKU-CLEAN-BOM",
          canonical_name_ar: badAr,
          is_active: true,
        }),
      ).rejects.toSatisfy(
        (err: unknown) =>
          is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
      );
    }
  });

  it("covers zero-branch BRANCH_SUPERVISOR on Stores/Mappings and non-ASCII/NFC external_store_id boundaries at 150/151 code points (F4.1-OBS-3)", async () => {
    const client = new MockApiClient();

    // 1. BRANCH_SUPERVISOR with empty assigned_branch_ids -> empty results & 403 on any branch filter
    await client.login({
      email: "dev.supervisor@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    client.set_active_user_override_for_test({
      id: MOCK_IDS.userAlphaSupervisor,
      email: "dev.supervisor@ordura.example",
      full_name: "مشرف بلا فروع",
      role: "BRANCH_SUPERVISOR",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    });

    expect(await client.list_catalog_stores()).toEqual([]);
    const emptySupMappings = await client.list_partner_mappings();
    expect(emptySupMappings).toEqual({
      items: [],
      total: 0,
      page: 1,
      page_size: 20,
      total_pages: 0,
    });
    await expect(
      client.list_catalog_stores({ branch_id: MOCK_IDS.branchAlpha01 }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);
    await expect(
      client.list_partner_mappings({ branch_id: MOCK_IDS.branchAlpha01 }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 403);

    // 2. Non-ASCII / non-BMP external_store_id at exact 150 vs 151 code points (Query + Body)
    await client.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    const storeAstral150 = "🍔".repeat(150);
    expect(storeAstral150.length).toBe(300); // 300 UTF-16 units, 150 Unicode code points
    const storeAstral151 = "🍔".repeat(151);

    const queryAstral150 = await client.list_partner_mappings({
      external_store_id: storeAstral150,
    });
    expect(queryAstral150.items).toEqual([]);
    expect(queryAstral150.total).toBe(0);

    await expect(
      client.list_partner_mappings({ external_store_id: storeAstral151 }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    // In POST body: 150 code points passes 422 validation and reaches store lookup -> 404; 151 -> 422
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: storeAstral150,
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-150-OK",
        is_active: true,
      }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 404 && err.code === "NOT_FOUND",
    );

    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: storeAstral151,
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-151-FAIL",
        is_active: true,
      }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    // 3. NFC expansion & trimming boundaries on external_store_id (U+0958 -> 2 code points after NFC)
    // 75 raw -> 150 NFC code points (accepted in query -> empty, passes 422 in POST -> 404)
    const nfc150 = "\u0958".repeat(75);
    expect(nfc150.normalize("NFC").length).toBe(150);
    expect((await client.list_partner_mappings({ external_store_id: nfc150 })).total).toBe(0);
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: nfc150,
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-NFC-150",
        is_active: true,
      }),
    ).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 404 && err.code === "NOT_FOUND",
    );

    // 76 raw -> 152 NFC code points (> 150) -> rejected with 422 in both Query and POST
    const nfc152 = "\u0958".repeat(76);
    expect(nfc152.normalize("NFC").length).toBe(152);
    await expect(
      client.list_partner_mappings({ external_store_id: nfc152 }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    await expect(
      client.create_partner_mapping({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: nfc152,
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "EXT-NFC-152",
        is_active: true,
      }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );

    // Query raw length > 150 before trim -> 422; whitespace-only ignored -> all 5; trimmed match works
    await expect(
      client.list_partner_mappings({ external_store_id: ` ${"S".repeat(150)} ` }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 422 && err.code === "VALIDATION_ERROR",
    );
    expect((await client.list_partner_mappings({ external_store_id: "   " })).total).toBe(5);
    const trimmedStoreFilter = await client.list_partner_mappings({
      external_store_id: "  STORE-ALP-A-01  ",
    });
    expect(trimmedStoreFilter.total).toBe(3);
    expect(trimmedStoreFilter.items.every((m) => m.external_store_id === "STORE-ALP-A-01")).toBe(
      true,
    );
  });
});
